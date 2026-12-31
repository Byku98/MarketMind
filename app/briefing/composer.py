"""Daily briefing composer (Phase 3.8, #35).

Builds per-channel Discord-ready briefing payloads from live Phase 2/3 data:
market overview + macro mood (synthesis), watchlist company/ETF analyses
(synthesis), bonds/portfolio/investors sections degraded with user-facing
stated reasons until their modules land. Empty days are never silent: every
channel gets a payload explaining what is missing, and the `briefings` row is
marked ``empty`` with ``reason_if_empty``. Idempotent per (date, channel);
rows already marked ``sent``/``failed`` by delivery (#36) are never
overwritten. Subscriber-scoped briefings (subscriber_id uniqueness/routing)
are deferred to Phase 6 (#60/#63).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.synthesis import SYNTHESIS_PROMPT_VERSION, get_latest_synthesis
from app.bonds.note import get_latest_bond_note
from app.collectors.orchestration import collection_status
from app.discord.provisioning import get_subscriber_language
from app.portfolio.format import format_pl_report
from app.portfolio.pl import compute_pl_report
from app.portfolio.suggestions import (
    RULE_CURRENCY,
    RULE_WATCHLIST,
    evaluate_and_persist_suggestions,
    format_suggestions_section,
)
from app.scheduler.runner import JobOutcome

WARSAW = ZoneInfo("Europe/Warsaw")
CHANNELS = ("daily", "stocks", "etfs", "bonds", "purchased", "investors")
COMPOSER_VERSION = "briefing-v1"
_MARKET_SOURCES = ("gpw_xls", "nbp", "rss")

LABELS: dict[str, dict[str, Any]] = {
    "pl": {
        "date": "Briefing dzienny",
        "market": "Przegląd rynku",
        "macro": "Nastrój makro",
        "companies": "Analizy spółek z watchlisty",
        "etfs": "Analizy ETF",
        "bonds": "Obligacje",
        "portfolio": "Portfel",
        "portfolio_pl": "Wyniki portfela (P/L)",
        "suggestions": "Notatki przeglądowe (do weryfikacji)",
        "investors": "Publiczne portfele",
        "points": "Najważniejsze punkty",
        "risks": "Ryzyka",
        "empty_analysis": "brak treści",
        "notes_heading": "Uwaga:",
        "missing_market": "Brak aktualnego podsumowania rynku.",
        "missing_stocks": "Brak aktualnych analiz spółek z watchlisty.",
        "missing_etfs": "Brak aktualnych analiz ETF.",
        "missing_bonds": (
            "Brak aktualnej notatki o obligacjach skarbowych; dane obligacji "
            "są niedostępne lub nieaktualne."
        ),
        "missing_portfolio": (
            "Podsumowanie portfela wraz z wynikami i rekomendacjami "
            "nie jest jeszcze dostępne w tej wersji."
        ),
        "missing_investors": (
            "Śledzenie publicznych portfeli nie jest jeszcze dostępne w tej wersji."
        ),
        "missing_stale": "Część źródeł danych nie została jeszcze zaktualizowana:",
        "source_names": {
            "gpw_xls": "notowania GPW",
            "nbp": "kursy walut NBP",
            "rss": "wiadomości",
        },
        "empty_reason": "Brak danych dla tego kanału",
    },
    "en": {
        "date": "Daily briefing",
        "market": "Market overview",
        "macro": "Macro mood",
        "companies": "Watchlist company analyses",
        "etfs": "ETF analyses",
        "bonds": "Bonds",
        "portfolio": "Portfolio",
        "portfolio_pl": "Portfolio P/L",
        "suggestions": "Screening notes (for review)",
        "investors": "Public portfolios",
        "points": "Key points",
        "risks": "Risks",
        "empty_analysis": "no content",
        "notes_heading": "Notes:",
        "missing_market": "No fresh market overview is available.",
        "missing_stocks": "No fresh watchlist company analyses are available.",
        "missing_etfs": "No fresh ETF analyses are available.",
        "missing_bonds": (
            "No current treasury bond screening note is available "
            "(offer data missing or stale)."
        ),
        "missing_portfolio": (
            "Portfolio summary with performance and suggestions is not "
            "available in this version yet."
        ),
        "missing_investors": (
            "Public portfolio tracking is not available in this version yet."
        ),
        "missing_stale": "Some data sources have not been updated yet:",
        "source_names": {
            "gpw_xls": "GPW quotes",
            "nbp": "NBP FX rates",
            "rss": "news feeds",
        },
        "empty_reason": "No data for this channel",
    },
}


def _resolve_labels(language: str) -> tuple[str, dict[str, Any]]:
    resolved = language if language in LABELS else "pl"
    return resolved, LABELS[resolved]


def _channel_payload(
    *,
    date_str: str,
    channel: str,
    language: str,
    sections: list[dict[str, str]],
    missing: list[str],
    labels: dict[str, Any],
    generated_at: str,
) -> dict[str, Any]:
    title = f"{labels['date']} — {date_str}"
    lines = [f"**{title}**"]
    for section in sections:
        lines.append(f"\n**{section['title']}**\n{section['body']}")
    if missing:
        lines.append(f"\n_{labels['notes_heading']}_")
        for reason in missing:
            lines.append(f"- {reason}")
    text = "\n".join(lines).strip()
    if not sections:
        reason = "; ".join(missing) if missing else labels["empty_reason"]
        text = f"**{title}**\n{reason}"
    return {
        "date": date_str,
        "channel": channel,
        "language": language,
        "generated_at": generated_at,
        "composer_version": COMPOSER_VERSION,
        "text": text,
        "sections": sections,
        "missing": missing,
        "model_versions": {"synthesis": SYNTHESIS_PROMPT_VERSION},
    }


def _fresh_company_analyses(
    conn: sqlite3.Connection, now: datetime
) -> list[tuple[str, str, dict[str, Any]]]:
    subjects = [
        str(row["subject"])
        for row in conn.execute(
            "SELECT DISTINCT subject FROM synthesis_outputs "
            "WHERE kind = 'company' AND prompt_version = ? ORDER BY subject",
            (SYNTHESIS_PROMPT_VERSION,),
        ).fetchall()
    ]
    result: list[tuple[str, str, dict[str, Any]]] = []
    for subject in subjects:
        stored = get_latest_synthesis(conn, "company", subject, now=now)
        if stored is None:
            continue
        row = conn.execute(
            "SELECT asset_class FROM symbols WHERE ticker = ? AND active = 1 "
            "ORDER BY CASE WHEN exchange = 'GPW' THEN 0 ELSE 1 END, exchange LIMIT 1",
            (subject,),
        ).fetchone()
        asset_class = str(row["asset_class"]) if row is not None else "stock"
        result.append((subject, asset_class, stored["output"]))
    return result


def _format_analysis(subject: str, output: dict[str, Any], labels: dict[str, Any]) -> str:
    parts = [str(output.get("text", "")).strip()]
    points = [str(p) for p in output.get("key_points", []) if str(p).strip()]
    risks = [str(p) for p in output.get("risks", []) if str(p).strip()]
    if points:
        parts.append(f"{labels['points']}: " + "; ".join(points[:5]))
    if risks:
        parts.append(f"{labels['risks']}: " + "; ".join(risks[:5]))
    body = "\n".join(part for part in parts if part).strip()
    if not body:
        body = str(labels["empty_analysis"])
    return f"**{subject}**: {body}"


def _store_briefing(
    conn: sqlite3.Connection,
    *,
    date_str: str,
    channel: str,
    payload: dict[str, Any],
    status: str,
    reason_if_empty: str | None,
) -> None:
    """Upsert a briefing row; never overwrite delivery-final rows (sent/failed)."""
    conn.execute(
        """
        INSERT INTO briefings (date, channel, payload_json, status, reason_if_empty)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (date, channel) DO UPDATE SET
            payload_json = excluded.payload_json,
            status = excluded.status,
            reason_if_empty = excluded.reason_if_empty
        WHERE briefings.status IN ('composed', 'empty')
        """,
        (
            date_str,
            channel,
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            status,
            reason_if_empty,
        ),
    )


def compose_briefing(
    conn: sqlite3.Connection,
    *,
    day: date | datetime | None = None,
    now: datetime | None = None,
    language: str | None = None,
) -> JobOutcome:
    """Compose & store briefing payloads for all fixed channels."""
    now = now or datetime.now(UTC)
    if language is None:
        language = get_subscriber_language(conn, None, default="pl")
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    if isinstance(day, datetime):
        dt = day if day.tzinfo is not None else day.replace(tzinfo=UTC)
        target_day = dt.astimezone(WARSAW).date()
    elif day is not None:
        target_day = day
    else:
        target_day = now.astimezone(WARSAW).date()
    date_str = target_day.isoformat()
    generated_at = now.astimezone(UTC).isoformat(timespec="seconds")
    resolved_language, labels = _resolve_labels(language)

    market_store = get_latest_synthesis(conn, "market", "market", now=now)
    companies = _fresh_company_analyses(conn, now)
    stock_analyses = [item for item in companies if item[1] != "etf"]
    etf_analyses = [item for item in companies if item[1] == "etf"]
    pl_report = compute_pl_report(conn, now=now)
    has_portfolio = bool(pl_report["positions"])
    placement_queries: list[dict[str, Any]] = []
    placement_seen: set[tuple[str, str, str]] = set()
    for position in pl_report["positions"]:
        tier = position.get("tier_bucket")
        kind = position.get("instrument_kind")
        currency = str(position.get("currency") or "PLN")
        if tier not in {"long", "savings"} or not kind:
            continue
        wallet_reason = (
            "snapshot_stale"
            if "snapshot_stale" in (position.get("issues") or [])
            else "negative_units"
            if "negative_units" in (position.get("issues") or [])
            else None
        )
        if wallet_reason is not None:
            continue
        key = (str(tier), str(kind), currency)
        if key in placement_seen:
            continue
        placement_seen.add(key)
        placement_queries.append(
            {
                "tier": str(tier),
                "instrument_kind": str(kind),
                "currency": currency,
            }
        )
    suggestion_payload, suggestion_state = evaluate_and_persist_suggestions(
        conn,
        now=now,
        placement_queries=placement_queries,
        report=pl_report,
    )
    suggestion_meta = suggestion_payload["meta"]
    active_suggestions = list(suggestion_state.get("today_active") or [])
    resolved_suggestions = list(suggestion_state.get("resolved_today") or [])

    def _is_daily_item(rule_id: str) -> bool:
        return rule_id in {RULE_WATCHLIST, RULE_CURRENCY}

    purchased_suggestion_items = [
        item
        for item in active_suggestions
        if not _is_daily_item(str(item.get("rule_id")))
    ]
    purchased_resolved = [
        item
        for item in resolved_suggestions
        if not _is_daily_item(str(item.get("rule_id")))
    ]
    daily_suggestion_items = [
        item for item in active_suggestions if _is_daily_item(str(item.get("rule_id")))
    ]
    daily_resolved = [
        item for item in resolved_suggestions if _is_daily_item(str(item.get("rule_id")))
    ]
    stale = [
        name
        for name in collection_status(conn, now=now)["stale_sources"]
        if name in _MARKET_SOURCES
    ]

    market_sections: list[dict[str, str]] = []
    market_missing: list[str] = []
    if market_store is not None:
        output = market_store["output"]
        market_sections.append(
            {"title": labels["market"], "body": str(output.get("text", "")).strip()}
        )
        points = [str(p) for p in output.get("key_points", []) if str(p).strip()]
        risks = [str(p) for p in output.get("risks", []) if str(p).strip()]
        macro_parts = []
        if points:
            macro_parts.append(f"{labels['points']}: " + "; ".join(points[:5]))
        if risks:
            macro_parts.append(f"{labels['risks']}: " + "; ".join(risks[:5]))
        if macro_parts:
            market_sections.append(
                {"title": labels["macro"], "body": "\n".join(macro_parts)}
            )
    else:
        market_missing.append(str(labels["missing_market"]))
    if stale:
        names = [str(labels["source_names"].get(name, name)) for name in stale]
        market_missing.append(f"{labels['missing_stale']} {', '.join(names)}")

    daily_sections = list(market_sections)
    if has_portfolio:
        daily_sections.append(
            {
                "title": labels["portfolio_pl"],
                "body": format_pl_report(
                    pl_report, language=resolved_language, detail=False
                ),
            }
        )
    if daily_suggestion_items or daily_resolved:
        daily_sections.append(
            {
                "title": labels["suggestions"],
                "body": format_suggestions_section(
                    daily_suggestion_items,
                    language=resolved_language,
                    meta=suggestion_meta,
                    resolved=daily_resolved,
                ),
            }
        )
    bond_note = get_latest_bond_note(conn)
    current_offer_month = now.astimezone(WARSAW).strftime("%Y-%m")
    bonds_sections: list[dict[str, str]] = []
    if (
        bond_note is not None
        and not bond_note.get("suppressed")
        and str(bond_note.get("offer_month") or "") == current_offer_month
    ):
        rendered_bonds = (bond_note.get("rendered") or {}).get(resolved_language)
        if rendered_bonds:
            body_lines = str(rendered_bonds).splitlines()
            if body_lines and body_lines[0].startswith("**") and body_lines[0].endswith("**"):
                body_lines = body_lines[1:]
            offer_line = (
                f"Offer month: {current_offer_month}."
                if resolved_language == "en"
                else f"Miesiąc oferty: {current_offer_month}."
            )
            body = "\n".join([offer_line, *body_lines]).strip()
            bonds_sections.append({"title": labels["bonds"], "body": body})
    purchased_sections: list[dict[str, str]] = []
    if has_portfolio:
        purchased_sections.append(
            {
                "title": labels["portfolio"],
                "body": format_pl_report(
                    pl_report, language=resolved_language, detail=True
                ),
            }
        )
    if purchased_suggestion_items or purchased_resolved:
        purchased_sections.append(
            {
                "title": labels["suggestions"],
                "body": format_suggestions_section(
                    purchased_suggestion_items,
                    language=resolved_language,
                    meta=suggestion_meta,
                    resolved=purchased_resolved,
                ),
            }
        )
    channel_sections: dict[str, list[dict[str, str]]] = {
        "daily": daily_sections,
        "stocks": [
            {
                "title": labels["companies"],
                "body": _format_analysis(subject, output, labels),
            }
            for subject, _klass, output in stock_analyses
        ],
        "etfs": [
            {
                "title": labels["etfs"],
                "body": _format_analysis(subject, output, labels),
            }
            for subject, _klass, output in etf_analyses
        ],
        "bonds": bonds_sections,
        "purchased": purchased_sections,
        "investors": [],
    }
    channel_missing: dict[str, list[str]] = {
        "daily": market_missing,
        "stocks": [] if stock_analyses else [str(labels["missing_stocks"])],
        "etfs": [] if etf_analyses else [str(labels["missing_etfs"])],
        "bonds": [] if bonds_sections else [str(labels["missing_bonds"])],
        "purchased": (
            [] if has_portfolio else [str(labels["missing_portfolio"])]
        ),
        "investors": [str(labels["missing_investors"])],
    }

    counts: dict[str, Any] = {
        "date": date_str,
        "language": resolved_language,
        "composed": 0,
        "empty_channels": 0,
        "channels": {},
    }
    for channel in CHANNELS:
        sections = channel_sections[channel]
        missing = channel_missing[channel]
        payload = _channel_payload(
            date_str=date_str,
            channel=channel,
            language=resolved_language,
            sections=sections,
            missing=missing,
            labels=labels,
            generated_at=generated_at,
        )
        if sections:
            status = "composed"
            counts["composed"] += 1
            reason = None
        else:
            status = "empty"
            counts["empty_channels"] += 1
            reason = "; ".join(missing) if missing else labels["empty_reason"]
        _store_briefing(
            conn,
            date_str=date_str,
            channel=channel,
            payload=payload,
            status=status,
            reason_if_empty=reason,
        )
        counts["channels"][channel] = {
            "status": status,
            "missing": missing,
            "chars": len(payload["text"]),
        }
    conn.commit()
    outcome_status = "partial" if counts["composed"] == 0 else "ok"
    return JobOutcome(counts=counts, status=outcome_status)


def compose_briefing_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: compose the daily briefing (evening Warsaw)."""
    return compose_briefing(conn)
