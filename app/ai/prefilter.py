"""Zero-token pre-filter rules engine (Phase 3.1, #28).

Every article gets a persisted verdict row (kept/skipped + deciding rule +
score + reasons) so the token economy is auditable. Rules are config-driven:
recency, dedupe, symbol relevance, source weight + keyword/macro weights,
negative noise keywords. No LLM/SDK client is imported or called here.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from app.scheduler.runner import JobOutcome

DEFAULT_RULE_SET_VERSION = "prefilter-v1"
DEFAULT_MAX_AGE_HOURS = 72
DEFAULT_MIN_SCORE = 0.55
DEFAULT_DEFAULT_SOURCE_WEIGHT = 0.2
DEFAULT_SYMBOL_BONUS = 0.6
DEFAULT_SYMBOL_MIN_LENGTH = 3
DEFAULT_BATCH_LIMIT = 500
DEFAULT_DEDUPE_WINDOW_HOURS = 72

DEFAULT_SOURCE_WEIGHTS: dict[str, float] = {
    "gpw_press": 0.8,
    "gpw_calendar": 0.6,
    "bankier": 0.45,
    "parkiet": 0.45,
    "money": 0.4,
    "strefa": 0.45,
    "comparic": 0.35,
    "cnbc_top": 0.45,
}

DEFAULT_KEYWORD_WEIGHTS: dict[str, float] = {
    "inflacj": 0.35,
    "stop": 0.35,
    "rpp": 0.35,
    "nbp": 0.25,
    "pkb": 0.3,
    "bezroboc": 0.25,
    "wig": 0.3,
    "gpw": 0.25,
    "giełd": 0.2,
    "akcj": 0.15,
    "etf": 0.2,
    "obligacj": 0.2,
    "dywidend": 0.3,
    "wynik": 0.25,
    "zysk": 0.2,
    "strat": 0.2,
    "przejęc": 0.3,
    "fuzj": 0.3,
    "kurs": 0.15,
    "cen": 0.1,
    "fed": 0.35,
    "cpi": 0.3,
    "rop": 0.25,
    "złot": 0.2,
    "dolar": 0.25,
    "euro": 0.2,
    "wojn": 0.2,
    "sankcj": 0.25,
}

DEFAULT_NEGATIVE_KEYWORDS: dict[str, float] = {
    "bitcoin": 0.3,
    "ethereum": 0.3,
    "kryptowalut": 0.3,
    "krypto": 0.3,
    "kasyn": 0.5,
    "horoskop": 0.6,
}


class PrefilterConfigError(Exception):
    """Invalid pre-filter configuration."""


@dataclass(frozen=True)
class PrefilterConfig:
    version: str = DEFAULT_RULE_SET_VERSION
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS
    min_score: float = DEFAULT_MIN_SCORE
    default_source_weight: float = DEFAULT_DEFAULT_SOURCE_WEIGHT
    source_weights: Mapping[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SOURCE_WEIGHTS)
    )
    keyword_weights: Mapping[str, float] = field(
        default_factory=lambda: dict(DEFAULT_KEYWORD_WEIGHTS)
    )
    negative_keywords: Mapping[str, float] = field(
        default_factory=lambda: dict(DEFAULT_NEGATIVE_KEYWORDS)
    )
    symbol_bonus: float = DEFAULT_SYMBOL_BONUS
    symbol_min_length: int = DEFAULT_SYMBOL_MIN_LENGTH
    batch_limit: int = DEFAULT_BATCH_LIMIT
    dedupe_window_hours: int = DEFAULT_DEDUPE_WINDOW_HOURS


DEFAULT_PREFILTER_CONFIG = PrefilterConfig()


def _validate(config: PrefilterConfig) -> PrefilterConfig:
    if not config.version:
        raise PrefilterConfigError("rule set version is required")
    if config.max_age_hours <= 0:
        raise PrefilterConfigError("max_age_hours must be > 0")
    if not 0 <= config.min_score <= 1:
        raise PrefilterConfigError("min_score must be between 0 and 1")
    if config.batch_limit <= 0 or config.dedupe_window_hours <= 0:
        raise PrefilterConfigError("batch_limit and dedupe_window_hours must be > 0")
    if config.symbol_min_length < 2:
        raise PrefilterConfigError("symbol_min_length must be >= 2")
    for mapping_name, mapping in (
        ("source_weights", config.source_weights),
        ("keyword_weights", config.keyword_weights),
        ("negative_keywords", config.negative_keywords),
    ):
        for key, value in mapping.items():
            if not isinstance(key, str) or not key:
                raise PrefilterConfigError(f"{mapping_name} keys must be non-empty strings")
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise PrefilterConfigError(f"{mapping_name}[{key!r}] must be a number")
    return config


def prefilter_config_from_dict(data: Mapping[str, Any]) -> PrefilterConfig:
    """Build a validated config from a JSON-like mapping (overrides defaults)."""
    if not isinstance(data, Mapping):
        raise PrefilterConfigError("prefilter config must be a JSON object")
    base = DEFAULT_PREFILTER_CONFIG
    try:
        config = PrefilterConfig(
            version=str(data.get("version", base.version)),
            max_age_hours=int(data.get("max_age_hours", base.max_age_hours)),
            min_score=float(data.get("min_score", base.min_score)),
            default_source_weight=float(
                data.get("default_source_weight", base.default_source_weight)
            ),
            source_weights=dict(data.get("source_weights", base.source_weights)),
            keyword_weights=dict(data.get("keyword_weights", base.keyword_weights)),
            negative_keywords=dict(
                data.get("negative_keywords", base.negative_keywords)
            ),
            symbol_bonus=float(data.get("symbol_bonus", base.symbol_bonus)),
            symbol_min_length=int(
                data.get("symbol_min_length", base.symbol_min_length)
            ),
            batch_limit=int(data.get("batch_limit", base.batch_limit)),
            dedupe_window_hours=int(
                data.get("dedupe_window_hours", base.dedupe_window_hours)
            ),
        )
    except (TypeError, ValueError) as exc:
        raise PrefilterConfigError(f"invalid prefilter config: {exc}") from None
    return _validate(config)


def load_prefilter_config(conn: sqlite3.Connection) -> PrefilterConfig:
    """Load owner override from settings table (key: prefilter_config)."""
    row = conn.execute(
        "SELECT value_json FROM settings WHERE key = 'prefilter_config'"
    ).fetchone()
    if row is None:
        return DEFAULT_PREFILTER_CONFIG
    try:
        data = json.loads(row["value_json"])
    except ValueError as exc:
        raise PrefilterConfigError(f"prefilter_config is not valid JSON: {exc}") from None
    return prefilter_config_from_dict(data)


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _normalize_title(title: str) -> str:
    text = re.sub(r"[^a-z0-9ąćęłńóśźż ]+", " ", title.lower())
    return re.sub(r"\s+", " ", text).strip()


def _compact(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _active_symbols(conn: sqlite3.Connection) -> set[str]:
    symbols: set[str] = set()
    for row in conn.execute("SELECT ticker FROM symbols WHERE active = 1").fetchall():
        symbols.add(_compact(str(row["ticker"])))
    for row in conn.execute(
        "SELECT source_symbol FROM symbol_mappings WHERE active = 1"
    ).fetchall():
        symbol = _compact(str(row["source_symbol"]))
        # Yahoo spellings like PKO.WA -> PKOWA; also keep the base before suffix
        # stripped only by punctuation already; exact source spelling stays.
        symbols.add(symbol)
    return {s for s in symbols if s}


def _score_article(
    *,
    title: str,
    content: str,
    source_name: str,
    config: PrefilterConfig,
    symbols: set[str],
) -> tuple[float, dict[str, Any]]:
    haystack = f"{title} {content}".lower()
    source_weight = float(
        config.source_weights.get(source_name, config.default_source_weight)
    )
    matched_keywords: list[str] = []
    keyword_score = 0.0
    for keyword, weight in config.keyword_weights.items():
        if keyword.lower() in haystack:
            matched_keywords.append(keyword)
            keyword_score += float(weight)
    matched_negative: list[str] = []
    negative_score = 0.0
    for keyword, weight in config.negative_keywords.items():
        if keyword.lower() in haystack:
            matched_negative.append(keyword)
            negative_score += float(weight)
    compact = _compact(f"{title} {content}")
    matched_symbols: list[str] = []
    for symbol in symbols:
        if len(symbol) < config.symbol_min_length:
            continue
        if symbol in compact:
            matched_symbols.append(symbol)
    symbol_score = config.symbol_bonus if matched_symbols else 0.0
    score = source_weight + keyword_score + symbol_score - negative_score
    score = max(0.0, min(1.0, score))
    reasons = {
        "source": source_name,
        "source_weight": source_weight,
        "keywords": sorted(matched_keywords),
        "negative_keywords": sorted(matched_negative),
        "symbols": sorted(matched_symbols)[:5],
    }
    return score, reasons


def _evaluate(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    config: PrefilterConfig,
    limit: int,
) -> list[dict[str, Any]]:
    cutoff = now - timedelta(hours=config.max_age_hours)
    dedupe_cutoff = now - timedelta(hours=config.dedupe_window_hours)
    symbols = _active_symbols(conn)
    rows = conn.execute(
        """
        SELECT a.url_hash, a.source_id, a.title, a.url, a.published_at,
               a.collected_at, a.content_hash, a.summary, a.content,
               s.name AS source_name
        FROM articles AS a
        JOIN sources AS s ON s.id = a.source_id
        WHERE a.collected_at >= ?
        ORDER BY a.collected_at DESC, a.url_hash
        LIMIT ?
        """,
        (dedupe_cutoff.isoformat(timespec="seconds"), limit),
    ).fetchall()

    seen_titles: list[str] = []
    seen_hashes: set[str] = set()
    verdicts: list[dict[str, Any]] = []
    now_iso = now.isoformat(timespec="seconds")

    for row in rows:
        title = str(row["title"] or "")
        content = str(row["content"] or row["summary"] or "")
        article_dt = _parse_dt(row["published_at"]) or _parse_dt(row["collected_at"])
        score, reasons = _score_article(
            title=title,
            content=content,
            source_name=str(row["source_name"] or ""),
            config=config,
            symbols=symbols,
        )
        reasons["published_at"] = row["published_at"]
        reasons["collected_at"] = row["collected_at"]

        decision = "kept"
        rule = "score"
        if article_dt is not None and article_dt < cutoff:
            decision, rule = "skipped", "recency"
        else:
            norm_title = _normalize_title(title)
            content_hash = row["content_hash"]
            duplicate = (content_hash is not None and content_hash in seen_hashes) or any(
                norm_title == prior
                or (
                    len(norm_title) >= 15
                    and len(prior) >= 15
                    and SequenceMatcher(None, norm_title, prior).ratio() >= 0.92
                )
                for prior in seen_titles
            )
            if duplicate:
                decision, rule = "skipped", "dedupe"
            else:
                if norm_title:
                    seen_titles.append(norm_title)
                if content_hash is not None:
                    seen_hashes.add(str(content_hash))
                if reasons["symbols"]:
                    decision, rule = "kept", "symbol"
                elif score >= config.min_score:
                    decision, rule = "kept", "score"
                else:
                    decision, rule = "skipped", "score"

        verdicts.append(
            {
                "url_hash": row["url_hash"],
                "decision": decision,
                "rule": rule,
                "score": f"{score:.4f}",
                "reasons_json": json.dumps(reasons, sort_keys=True, ensure_ascii=False),
                "decided_at": now_iso,
            }
        )
    return verdicts


def run_prefilter(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    config: PrefilterConfig | None = None,
    limit: int | None = None,
) -> JobOutcome:
    """Evaluate recent articles and persist one verdict row per article.

    Pure rules; no LLM call is made here (and kept articles are exposed to
    later tiers only through :func:`articles_for_triage`).
    """
    now = now or datetime.now(UTC)
    config = config or load_prefilter_config(conn)
    _validate(config)
    verdicts = _evaluate(
        conn,
        now=now,
        config=config,
        limit=limit or config.batch_limit,
    )
    counts: dict[str, Any] = {
        "rule_set_version": config.version,
        "evaluated": len(verdicts),
        "kept": 0,
        "skipped": 0,
        "by_rule": {},
    }
    for verdict in verdicts:
        conn.execute(
            """
            INSERT INTO prefilter_verdicts
                (url_hash, rule_set_version, decision, rule, score, reasons_json, decided_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (url_hash) DO UPDATE SET
                rule_set_version = excluded.rule_set_version,
                decision = excluded.decision,
                rule = excluded.rule,
                score = excluded.score,
                reasons_json = excluded.reasons_json,
                decided_at = excluded.decided_at
            """,
            (
                verdict["url_hash"],
                config.version,
                verdict["decision"],
                verdict["rule"],
                verdict["score"],
                verdict["reasons_json"],
                verdict["decided_at"],
            ),
        )
        counts[verdict["decision"]] += 1
        rule_key = f"{verdict['decision']}:{verdict['rule']}"
        counts["by_rule"][rule_key] = counts["by_rule"].get(rule_key, 0) + 1
    return JobOutcome(counts=counts, status="ok")


def get_verdict(conn: sqlite3.Connection, url_hash: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM prefilter_verdicts WHERE url_hash = ?", (url_hash,)
    ).fetchone()
    return dict(row) if row is not None else None


def articles_for_triage(
    conn: sqlite3.Connection, *, limit: int = 200
) -> list[dict[str, Any]]:
    """The ONLY read model later AI tiers use — kept articles only."""
    rows = conn.execute(
        """
        SELECT a.url_hash, a.source_id, a.title, a.url, a.published_at,
               a.collected_at, a.summary, a.content,
               v.rule AS verdict_rule, v.score AS verdict_score
        FROM prefilter_verdicts AS v
        JOIN articles AS a ON a.url_hash = v.url_hash
        WHERE v.decision = 'kept'
        ORDER BY a.collected_at DESC, a.url_hash
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def collect_prefilter_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: run the zero-token pre-filter."""
    return run_prefilter(conn)
