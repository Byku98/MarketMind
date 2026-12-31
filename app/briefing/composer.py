"""Daily briefing composer (Phase 3.8, #35).

Builds per-channel Discord-ready briefing payloads from live Phase 2/3 data:
market overview + macro mood (synthesis), watchlist company analyses
(synthesis), bonds note and portfolio section (degraded with stated reason
until #32/#33/#34 land). Empty days are never silent: every channel gets a
payload that states what is missing, and the `briefings` row is marked
``empty`` with ``reason_if_empty``. Idempotent per (date, channel).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.synthesis import SYNTHESIS_PROMPT_VERSION, get_latest_synthesis
from app.collectors.orchestration import collection_status
from app.scheduler.runner import JobOutcome

WARSAW = ZoneInfo("Europe/Warsaw")
CHANNELS = ("daily", "stocks", "etfs", "bonds", "purchased")
PROMPT_VERSION = "briefing-v1"

LABELS: dict[str, dict[str, str]] = {
    "pl": {
        "date": "Briefing dzienny",
        "market": "Przegląd rynku",
        "macro": "Nastrój makro",
        "companies": "Analizy spółek z watchlisty",
        "etfs": "Analizy ETF",
        "bonds": "Obligacje",
        "portfolio": "Portfel",
        "missing_market": "Brak świeżej syntezy rynku (synthesis niedostępna lub wygasła).",
        "missing_stocks": "Brak świeżych analiz spółek z watchlisty.",
        "missing_etfs": "Brak świeżych analiz ETF.",
        "missing_bonds": "Sekcja obligacji nie jest jeszcze dostępna (Phase 3.7 / #34).",
        "missing_portfolio": (
            "Sekcja portfela (P/L i sugestie) nie jest jeszcze dostępna "
            "(wymaga #32/#33 i bramki inwestora)."
        ),
        "missing_stale": "Źródła nieaktualne lub bez danych:",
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
        "missing_market": "No fresh market synthesis (unavailable or expired).",
        "missing_stocks": "No fresh watchlist company analyses.",
        "missing_etfs": "No fresh ETF analyses.",
        "missing_bonds": "Bonds section is not available yet (Phase 3.7 / #34).",
        "missing_portfolio": (
            "Portfolio section (P/L and suggestions) is not available yet "
            "(requires #32/#33 and investor gate)."
        ),
        "missing_stale": "Stale or missing sources:",
        "empty_reason": "No data for this channel",
    },
}


def _labels(language: str) -> dict[str, str]:
    return LABELS.get(language, LABELS["pl"])


def _channel_payload(
    *,
    date_str: str,
    channel: str,
    language: str,
    sections: list[dict[str, str]],
    missing: list[str],
    labels: dict[str, str],
) -> dict[str, Any]:
    title = f"{labels['date']} — {date_str}"
    lines = [f"**{title}**"]
    for section in sections:
        lines.append(f"\n**{section['title']}**\n{section['body']}")
    if missing:
        lines.append("\n_Uwaga / Note:_")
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
        "text": text,
        "sections": sections,
        "missing": missing,
        "model_versions": {"synthesis": SYNTHESIS_PROMPT_VERSION, "briefing": PROMPT_VERSION},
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


def _format_analysis(subject: str, output: dict[str, Any]) -> str:
    parts = [str(output.get("text", "")).strip()]
    points = [str(p) for p in output.get("key_points", []) if str(p).strip()]
    risks = [str(p) for p in output.get("risks", []) if str(p).strip()]
    if points:
        parts.append("Points: " + "; ".join(points[:5]))
    if risks:
        parts.append("Risks: " + "; ".join(risks[:5]))
    body = "\n".join(part for part in parts if part).strip()
    return f"**{subject}**: {body}" if body else f"**{subject}**: (empty)"


def _store_briefing(
    conn: sqlite3.Connection,
    *,
    date_str: str,
    channel: str,
    payload: dict[str, Any],
    status: str,
    reason_if_empty: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO briefings (date, channel, payload_json, status, reason_if_empty)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (date, channel) DO UPDATE SET
            payload_json = excluded.payload_json,
            status = excluded.status,
            reason_if_empty = excluded.reason_if_empty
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
    language: str = "pl",
) -> JobOutcome:
    """Compose & store briefing payloads for all fixed channels."""
    now = now or datetime.now(UTC)
    target_day = day.date() if isinstance(day, datetime) else (day or now.astimezone(WARSAW).date())
    date_str = target_day.isoformat()
    labels = _labels(language)

    market_store = get_latest_synthesis(conn, "market", "market", now=now)
    companies = _fresh_company_analyses(conn, now)
    stock_analyses = [item for item in companies if item[1] != "etf"]
    etf_analyses = [item for item in companies if item[1] == "etf"]
    stale = collection_status(conn, now=now)["stale_sources"]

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
            macro_parts.append("Points: " + "; ".join(points[:5]))
        if risks:
            macro_parts.append("Risks: " + "; ".join(risks[:5]))
        if macro_parts:
            market_sections.append(
                {"title": labels["macro"], "body": "\n".join(macro_parts)}
            )
    else:
        market_missing.append(labels["missing_market"])
    if stale:
        market_missing.append(f"{labels['missing_stale']} {', '.join(stale)}")

    channel_sections: dict[str, list[dict[str, str]]] = {
        "daily": market_sections,
        "stocks": [
            {"title": labels["companies"], "body": _format_analysis(subject, output)}
            for subject, _klass, output in stock_analyses
        ],
        "etfs": [
            {"title": labels["etfs"], "body": _format_analysis(subject, output)}
            for subject, _klass, output in etf_analyses
        ],
        "bonds": [],
        "purchased": [],
    }
    channel_missing: dict[str, list[str]] = {
        "daily": market_missing,
        "stocks": [] if stock_analyses else [labels["missing_stocks"]],
        "etfs": [] if etf_analyses else [labels["missing_etfs"]],
        "bonds": [labels["missing_bonds"]],
        "purchased": [labels["missing_portfolio"]],
    }

    counts: dict[str, Any] = {
        "date": date_str,
        "language": language,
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
            language=language,
            sections=sections,
            missing=missing,
            labels=labels,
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
    return JobOutcome(counts=counts, status="ok")


def compose_briefing_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: compose the daily briefing (evening Warsaw)."""
    return compose_briefing(conn)
