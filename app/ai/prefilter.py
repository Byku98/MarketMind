"""Zero-token pre-filter rules engine (Phase 3.1, #28).

Every pending article gets a persisted verdict row (kept/skipped + deciding
rule + score + reasons) so the token economy is auditable. Rules are
config-driven: recency, dedupe (oldest copy wins), source weight + macro
keyword weights + negative noise penalties, and case-sensitive stock symbol
token matching (no substring matching on short tickers). No LLM/SDK/HTTP
client is imported or called here.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
from collections.abc import Mapping, Sequence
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

# Whole-word/phrase keywords (diacritic-insensitive matching; never mid-word).
DEFAULT_KEYWORD_WEIGHTS: dict[str, float] = {
    "inflacja": 0.35,
    "inflacji": 0.35,
    "stopy": 0.35,
    "stopa": 0.25,
    "stopach": 0.25,
    "rpp": 0.35,
    "nbp": 0.25,
    "pkb": 0.3,
    "bezrobocie": 0.25,
    "bezrobocia": 0.25,
    "wig": 0.3,
    "wig20": 0.3,
    "gpw": 0.25,
    "giełda": 0.2,
    "giełdzie": 0.2,
    "giełdy": 0.2,
    "akcje": 0.15,
    "akcji": 0.15,
    "etf": 0.2,
    "obligacje": 0.2,
    "obligacji": 0.2,
    "dywidenda": 0.3,
    "dywidendy": 0.3,
    "wyniki": 0.25,
    "zysk": 0.2,
    "zyski": 0.2,
    "strata": 0.2,
    "straty": 0.2,
    "przejęcie": 0.3,
    "fuzja": 0.3,
    "kurs": 0.15,
    "cena": 0.1,
    "ceny": 0.1,
    "fed": 0.35,
    "cpi": 0.3,
    "ropa": 0.25,
    "ropy": 0.25,
    "złoto": 0.2,
    "złota": 0.2,
    "dolar": 0.25,
    "dolara": 0.25,
    "euro": 0.2,
    "wojna": 0.2,
    "wojny": 0.2,
    "sankcje": 0.25,
    "sankcji": 0.25,
}

DEFAULT_NEGATIVE_KEYWORDS: dict[str, float] = {
    "bitcoin": 0.3,
    "ethereum": 0.3,
    "kryptowaluta": 0.3,
    "kryptowaluty": 0.3,
    "kryptowalut": 0.3,
    "krypto": 0.3,
    "kasyno": 0.5,
    "horoskop": 0.6,
}

_POLISH_MAP = str.maketrans(
    "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ",
    "acelnoszzACELNOSZZ",
)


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


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PrefilterConfigError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise PrefilterConfigError(f"{name} must be finite")
    return number


def _validate(config: PrefilterConfig) -> PrefilterConfig:
    if not isinstance(config.version, str) or not config.version.strip():
        raise PrefilterConfigError("rule set version is required")
    if config.max_age_hours <= 0:
        raise PrefilterConfigError("max_age_hours must be > 0")
    if not 0 <= config.min_score <= 1:
        raise PrefilterConfigError("min_score must be between 0 and 1")
    if config.batch_limit <= 0 or config.dedupe_window_hours <= 0:
        raise PrefilterConfigError("batch_limit and dedupe_window_hours must be > 0")
    if config.symbol_min_length < 2:
        raise PrefilterConfigError("symbol_min_length must be >= 2")
    for name, value in (
        ("default_source_weight", config.default_source_weight),
        ("symbol_bonus", config.symbol_bonus),
    ):
        if not math.isfinite(float(value)) or float(value) < 0:
            raise PrefilterConfigError(f"{name} must be finite and >= 0")
    for mapping_name, mapping in (
        ("source_weights", config.source_weights),
        ("keyword_weights", config.keyword_weights),
        ("negative_keywords", config.negative_keywords),
    ):
        if not isinstance(mapping, Mapping):
            raise PrefilterConfigError(f"{mapping_name} must be an object")
        for key, value in mapping.items():
            if not isinstance(key, str) or not key.strip():
                raise PrefilterConfigError(f"{mapping_name} keys must be non-empty strings")
            number = _finite_number(value, f"{mapping_name}[{key!r}]")
            if number < 0:
                raise PrefilterConfigError(f"{mapping_name}[{key!r}] must be >= 0")
    return config


def _merged_map(data: Mapping[str, Any], key: str, defaults: Mapping[str, float]) -> dict[str, float]:
    raw = data.get(key, None)
    if raw is None:
        return dict(defaults)
    if not isinstance(raw, Mapping):
        raise PrefilterConfigError(f"{key} must be an object")
    merged = dict(defaults)
    for name, value in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise PrefilterConfigError(f"{key} keys must be non-empty strings")
        merged[name] = value
    return merged


def prefilter_config_from_dict(data: Mapping[str, Any]) -> PrefilterConfig:
    """Build a validated config from JSON-like overrides (maps merge defaults)."""
    if not isinstance(data, Mapping):
        raise PrefilterConfigError("prefilter config must be a JSON object")
    base = DEFAULT_PREFILTER_CONFIG
    if "version" in data and not isinstance(data["version"], str):
        raise PrefilterConfigError("version must be a non-empty string")
    version = data.get("version", base.version)
    def num(name: str, default: float) -> float:
        return _finite_number(data[name], name) if name in data else default
    def integer(name: str, default: int) -> int:
        value = num(name, float(default))
        if value != int(value):
            raise PrefilterConfigError(f"{name} must be an integer")
        return int(value)
    try:
        config = PrefilterConfig(
            version=str(version).strip(),
            max_age_hours=integer("max_age_hours", base.max_age_hours),
            min_score=num("min_score", base.min_score),
            default_source_weight=num(
                "default_source_weight", base.default_source_weight
            ),
            source_weights=_merged_map(data, "source_weights", base.source_weights),
            keyword_weights=_merged_map(data, "keyword_weights", base.keyword_weights),
            negative_keywords=_merged_map(
                data, "negative_keywords", base.negative_keywords
            ),
            symbol_bonus=num("symbol_bonus", base.symbol_bonus),
            symbol_min_length=integer(
                "symbol_min_length", base.symbol_min_length
            ),
            batch_limit=integer("batch_limit", base.batch_limit),
            dedupe_window_hours=integer(
                "dedupe_window_hours", base.dedupe_window_hours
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


def _normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKD", text.translate(_POLISH_MAP))
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _active_stock_symbols(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT ticker FROM symbols WHERE active = 1 AND asset_class = 'stock'"
    ).fetchall()
    return {
        str(row["ticker"]).strip().upper()
        for row in rows
        if str(row["ticker"]).strip()
    }


def _raw_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", text or "")


def _symbol_matches(
    title: str,
    content: str,
    symbols: set[str],
    min_length: int,
) -> list[str]:
    """Case-sensitive token/bigram match for stock tickers (no substrings)."""
    if not symbols:
        return []
    hits: set[str] = set()
    for text in (title, content):
        tokens = _raw_tokens(text)
        for token in tokens:
            if len(token) >= min_length and token.isupper() and token in symbols:
                hits.add(token)
        for first, second in zip(tokens, tokens[1:], strict=False):
            if not (first.isupper() or second.isupper()):
                continue
            joined = (first + second).upper()
            if len(joined) >= min_length and joined in symbols:
                hits.add(joined)
    return sorted(hits)


def _score_article(
    *,
    title: str,
    content: str,
    source_name: str,
    config: PrefilterConfig,
    symbols: set[str],
) -> tuple[float, dict[str, Any]]:
    text_norm = f" {_normalize_text(f'{title} {content}')} "
    source_weight = float(
        config.source_weights.get(source_name, config.default_source_weight)
    )
    matched_keywords: list[str] = []
    keyword_score = 0.0
    for keyword, weight in config.keyword_weights.items():
        key_norm = _normalize_text(keyword)
        if not key_norm:
            continue
        if f" {key_norm} " in text_norm:
            matched_keywords.append(keyword)
            keyword_score += float(weight)
    matched_negative: list[str] = []
    negative_score = 0.0
    for keyword, weight in config.negative_keywords.items():
        key_norm = _normalize_text(keyword)
        if not key_norm:
            continue
        if f" {key_norm} " in text_norm:
            matched_negative.append(keyword)
            negative_score += float(weight)
    matched_symbols = _symbol_matches(
        title, content, symbols, config.symbol_min_length
    )
    symbol_score = config.symbol_bonus if matched_symbols else 0.0
    score = source_weight + keyword_score + symbol_score - negative_score
    score = max(0.0, min(1.0, score))
    reasons = {
        "source": source_name,
        "source_weight": source_weight,
        "keywords": sorted(matched_keywords),
        "negative_keywords": sorted(matched_negative),
        "symbols": matched_symbols[:5],
    }
    return score, reasons


def _pending_hashes(
    conn: sqlite3.Connection, version: str, limit: int
) -> list[str]:
    rows = conn.execute(
        """
        SELECT a.url_hash
        FROM articles AS a
        LEFT JOIN prefilter_verdicts AS v
            ON v.url_hash = a.url_hash AND v.rule_set_version = ?
        WHERE v.url_hash IS NULL
        ORDER BY a.collected_at ASC, a.url_hash ASC
        LIMIT ?
        """,
        (version, limit),
    ).fetchall()
    return [str(row["url_hash"]) for row in rows]


def _context_rows(
    conn: sqlite3.Connection,
    pending: Sequence[str],
    dedupe_cutoff_iso: str,
) -> list[sqlite3.Row]:
    base_sql = """
        SELECT a.url_hash, a.source_id, a.title, a.url, a.published_at,
               a.collected_at, a.summary, a.content, s.name AS source_name
        FROM articles AS a
        JOIN sources AS s ON s.id = a.source_id
    """
    window = conn.execute(
        base_sql + " WHERE a.collected_at >= ? ORDER BY a.collected_at ASC, a.url_hash ASC",
        (dedupe_cutoff_iso,),
    ).fetchall()
    by_hash = {str(row["url_hash"]): row for row in window}
    missing = [url_hash for url_hash in pending if url_hash not in by_hash]
    if missing:
        placeholders = ",".join("?" for _ in missing)
        extra = conn.execute(
            base_sql + f" WHERE a.url_hash IN ({placeholders})", missing
        ).fetchall()
        for row in extra:
            by_hash[str(row["url_hash"])] = row
    return sorted(
        by_hash.values(),
        key=lambda row: (str(row["collected_at"]), str(row["url_hash"])),
    )


def _evaluate(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    config: PrefilterConfig,
    limit: int,
) -> list[dict[str, Any]]:
    pending = _pending_hashes(conn, config.version, limit)
    if not pending:
        return []
    pending_set = set(pending)
    dedupe_cutoff = now - timedelta(hours=config.dedupe_window_hours)
    age_cutoff = now - timedelta(hours=config.max_age_hours)
    rows = _context_rows(
        conn, pending, dedupe_cutoff.isoformat(timespec="seconds")
    )
    symbols = _active_stock_symbols(conn)

    seen_titles: list[str] = []
    verdicts: dict[str, dict[str, Any]] = {}
    now_iso = now.isoformat(timespec="seconds")

    for row in rows:
        url_hash = str(row["url_hash"])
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

        norm_title = _normalize_text(title)
        if article_dt is not None and article_dt < age_cutoff:
            decision, rule = "skipped", "recency"
        else:
            duplicates = False
            for prior in seen_titles:
                if norm_title == prior:
                    duplicates = True
                    break
                if len(norm_title) < 15 or len(prior) < 15:
                    continue
                # Headline updates differing only by numbers are distinct;
                # a missing number vs a year suffix still dedupes.
                digits = re.findall(r"\d+", norm_title)
                prior_digits = re.findall(r"\d+", prior)
                if digits and prior_digits and digits != prior_digits:
                    continue
                if SequenceMatcher(None, norm_title, prior).ratio() >= 0.92:
                    duplicates = True
                    break
            duplicate = duplicates
            if duplicate:
                decision, rule = "skipped", "dedupe"
            else:
                if norm_title:
                    seen_titles.append(norm_title)
                if reasons["symbols"] and score >= config.min_score:
                    decision, rule = "kept", "symbol"
                elif score >= config.min_score:
                    decision, rule = "kept", "score"
                else:
                    decision, rule = "skipped", "score"

        if url_hash in pending_set:
            verdicts[url_hash] = {
                "url_hash": url_hash,
                "decision": decision,
                "rule": rule,
                "score": f"{score:.4f}",
                "reasons_json": json.dumps(reasons, sort_keys=True, ensure_ascii=False),
                "decided_at": now_iso,
            }
    return [verdicts[url_hash] for url_hash in pending if url_hash in verdicts]


def run_prefilter(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    config: PrefilterConfig | None = None,
    limit: int | None = None,
) -> JobOutcome:
    """Evaluate pending articles (missing/old version verdict) oldest-first."""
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
                decided_at = excluded.decided_at,
                triaged_at = CASE
                    WHEN prefilter_verdicts.rule_set_version != excluded.rule_set_version
                      OR prefilter_verdicts.decision != excluded.decision
                      OR prefilter_verdicts.rule != excluded.rule
                    THEN NULL
                    ELSE prefilter_verdicts.triaged_at
                END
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


def mark_triaged(
    conn: sqlite3.Connection,
    url_hashes: Sequence[str],
    *,
    now: datetime | None = None,
) -> int:
    """Mark kept verdicts consumed by the triage tier (#29 cursor)."""
    if not url_hashes:
        return 0
    now_iso = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    placeholders = ",".join("?" for _ in url_hashes)
    cur = conn.execute(
        f"UPDATE prefilter_verdicts SET triaged_at = ? "
        f"WHERE url_hash IN ({placeholders}) AND triaged_at IS NULL",
        [now_iso, *url_hashes],
    )
    return int(cur.rowcount)


def articles_for_triage(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    config: PrefilterConfig | None = None,
    limit: int = 200,
    include_triaged: bool = False,
) -> list[dict[str, Any]]:
    """The ONLY read model later AI tiers use — fresh kept, untriaged articles."""
    now = now or datetime.now(UTC)
    config = config or load_prefilter_config(conn)
    cutoff = now - timedelta(hours=config.max_age_hours)
    triaged_clause = "" if include_triaged else " AND v.triaged_at IS NULL"
    rows = conn.execute(
        f"""
        SELECT a.url_hash, a.source_id, a.title, a.url, a.published_at,
               a.collected_at, a.summary, a.content,
               v.rule AS verdict_rule, v.score AS verdict_score,
               v.rule_set_version, v.decided_at, v.triaged_at
        FROM prefilter_verdicts AS v
        JOIN articles AS a ON a.url_hash = v.url_hash
        WHERE v.decision = 'kept'
          AND v.rule_set_version = ?
          {triaged_clause}
        ORDER BY a.collected_at ASC, a.url_hash ASC
        """,
        (config.version,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        article_dt = _parse_dt(row["published_at"]) or _parse_dt(row["collected_at"])
        if article_dt is not None and article_dt < cutoff:
            continue
        result.append(dict(row))
        if len(result) >= limit:
            break
    return result


def collect_prefilter_job(conn: sqlite3.Connection) -> JobOutcome:
    """Scheduled job entry: run the zero-token pre-filter."""
    return run_prefilter(conn)
