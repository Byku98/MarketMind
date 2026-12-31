"""Collection orchestration + stale-source detection (Phase 2.6, #16).

Provides per-source "collected today"/stale status, a scheduled stale check,
and a full collection cycle helper with independent failure isolation.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.scheduler.runner import JobOutcome, run_job

WARSAW = ZoneInfo("Europe/Warsaw")
DEFAULT_STALE_AFTER_DAYS: dict[str, int] = {
    "gpw_xls": 4,
    "nbp": 5,
    "rss": 2,
    "myfund": 3,
}


def _parse_timestamp_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(WARSAW).date()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def collection_status(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    stale_after_days: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compute per-source last data date, collected-today flag, and stale flag."""
    now = now or datetime.now(UTC)
    today = now.astimezone(WARSAW).date()
    thresholds = {**DEFAULT_STALE_AFTER_DAYS, **(stale_after_days or {})}
    checks: dict[str, date | None] = {}

    row = conn.execute(
        "SELECT MAX(date) FROM prices WHERE source = 'gpw_xls'"
    ).fetchone()
    checks["gpw_xls"] = _parse_date(row[0] if row else None)

    row = conn.execute("SELECT MAX(date) FROM fx_rates WHERE source = 'nbp'").fetchone()
    checks["nbp"] = _parse_date(row[0] if row else None)

    row = conn.execute("SELECT MAX(collected_at) FROM articles").fetchone()
    checks["rss"] = _parse_timestamp_date(row[0] if row else None)

    row = conn.execute(
        "SELECT MAX(last_synced_at) FROM portfolios WHERE source = 'myfund'"
    ).fetchone()
    checks["myfund"] = _parse_timestamp_date(row[0] if row else None)

    sources: dict[str, dict[str, Any]] = {}
    stale_sources: list[str] = []
    not_collected_today: list[str] = []
    for name, last_date in checks.items():
        age_days = (today - last_date).days if last_date else None
        threshold = thresholds[name]
        stale = age_days is None or age_days > threshold
        collected_today = last_date == today
        sources[name] = {
            "last_date": last_date.isoformat() if last_date else None,
            "age_days": age_days,
            "collected_today": collected_today,
            "stale": stale,
            "stale_after_days": threshold,
        }
        if stale:
            stale_sources.append(name)
        if not collected_today:
            not_collected_today.append(name)
    return {
        "as_of": now.isoformat(timespec="seconds"),
        "sources": sources,
        "stale_sources": stale_sources,
        "not_collected_today": not_collected_today,
    }


def stale_source_check_job(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    stale_after_days: dict[str, int] | None = None,
) -> JobOutcome:
    """Scheduled job entry: log stale/missing collector sources."""
    status = collection_status(conn, now=now, stale_after_days=stale_after_days)
    outcome_status = "partial" if status["stale_sources"] else "ok"
    return JobOutcome(counts=status, status=outcome_status)


def default_collection_jobs() -> tuple[tuple[str, Callable[[sqlite3.Connection], Any]], ...]:
    """Derive the full-cycle collector list from the scheduler job registry."""
    from app.scheduler.jobs import default_jobs

    return tuple(
        (name, spec.func)
        for name, spec in default_jobs().items()
        if name not in {
            "stale_source_check",
            "prefilter",
            "triage",
            "synthesis",
            "content_cache",
            "briefing_daily",
            "briefing_delivery",
            "bond_note",
        }
    )


def run_collection_cycle(
    conn: sqlite3.Connection,
    jobs: Sequence[tuple[str, Callable[[sqlite3.Connection], Any]]] | None = None,
    *,
    max_retries: int = 1,
    base_backoff_seconds: float = 0.0,
) -> JobOutcome:
    """Replay all collectors in sequence as an operational helper (not scheduled).

    Each collector gets its own ``job_runs`` row and failure isolation; the
    default list is derived from the scheduler registry to avoid drift.
    """
    jobs = default_collection_jobs() if jobs is None else jobs
    runs: list[dict[str, Any]] = []
    failed = 0
    for name, func in jobs:
        run_id = run_job(
            conn,
            name,
            func,
            max_retries=max_retries,
            base_backoff_seconds=base_backoff_seconds,
        )
        row = conn.execute(
            "SELECT status, error FROM job_runs WHERE id = ?", (run_id,)
        ).fetchone()
        runs.append(
            {
                "job": name,
                "run_id": run_id,
                "status": row["status"],
                "error": row["error"],
            }
        )
        if row["status"] == "failed":
            failed += 1
    return JobOutcome(
        counts={"runs": runs, "totals": {"jobs": len(runs), "failed": failed}},
        status="partial" if failed else "ok",
    )
