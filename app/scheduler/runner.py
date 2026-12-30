"""Job runner + ``job_runs`` log (Phase 2.5, #15).

Every execution appends one ``job_runs`` row: insert ``running`` up front,
then finalize as ``ok`` / ``partial`` / ``failed`` with counts, error and
finished_at. A failing job never raises into the scheduler: exceptions are
caught, retried with exponential backoff, and recorded. Only the job function
itself is retried — bookkeeping/serialization errors never re-run a job whose
side effects may already have landed.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

_FINAL_STATUSES = frozenset({"ok", "partial"})
_SECRET_QUERY_RE = re.compile(
    r"(?i)\b(api[_-]?key|apikey|token|secret|password|signature|sig)=([^&\s'\"<>]+)"
)


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def redact_error_text(text: str) -> str:
    """Scrub credential-looking query params before persisting error text."""
    return _SECRET_QUERY_RE.sub(lambda m: f"{m.group(1)}=***", text)


@dataclass(frozen=True)
class JobOutcome:
    """Optional richer return value from a job function."""

    counts: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"


def _normalize_outcome(result: Any) -> tuple[str, dict[str, Any]]:
    if result is None:
        return "ok", {}
    if isinstance(result, JobOutcome):
        if result.status not in _FINAL_STATUSES:
            raise ValueError(f"invalid job status: {result.status!r}")
        return result.status, dict(result.counts)
    if isinstance(result, dict):
        return "ok", dict(result)
    raise TypeError(f"unsupported job return type: {type(result).__name__}")


def run_job(
    conn: sqlite3.Connection,
    job_name: str,
    func: Callable[[sqlite3.Connection], Any],
    *,
    max_retries: int = 2,
    base_backoff_seconds: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    redact_error: Callable[[str], str] = redact_error_text,
) -> int:
    """Run one job, log it in ``job_runs``, and return the run row id.

    Retries only the job function, ``max_retries`` times with exponential
    backoff (``base * 2**(attempt-1)``). A final failure is recorded, not
    raised. Counts are serialized with ``default=str`` (dates/Decimals/Paths
    are safe); serialization happens before the job's writes are committed.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    if base_backoff_seconds < 0:
        raise ValueError("base_backoff_seconds must be >= 0")

    started_at = _utcnow()
    cur = conn.execute(
        """
        INSERT INTO job_runs (job, started_at, status)
        VALUES (?, ?, 'running')
        """,
        (job_name, started_at),
    )
    run_id = int(cur.lastrowid)
    conn.commit()

    attempts = 0
    last_error = ""
    for attempt in range(1, max_retries + 2):
        attempts = attempt
        try:
            result = func(conn)
        except Exception as exc:  # noqa: BLE001 - failure isolation by design
            conn.rollback()
            last_error = redact_error(f"{type(exc).__name__}: {exc}")
            if attempt <= max_retries:
                sleep(base_backoff_seconds * (2 ** (attempt - 1)))
                continue
            break

        # Job function completed: never retry it past this point.
        try:
            status, counts = _normalize_outcome(result)
            counts_json = redact_error(json.dumps(counts, sort_keys=True, default=str))
        except Exception as exc:  # noqa: BLE001 - invalid result is a job failure
            conn.rollback()
            last_error = redact_error(f"{type(exc).__name__}: {exc}")
            break

        try:
            conn.commit()
            conn.execute(
                """
                UPDATE job_runs
                SET finished_at = ?, status = ?, counts_json = ?, error = NULL
                WHERE id = ?
                """,
                (_utcnow(), status, counts_json, run_id),
            )
            conn.commit()
        except Exception as exc:  # noqa: BLE001 - bookkeeping failure, no job retry
            conn.rollback()
            last_error = redact_error(f"{type(exc).__name__}: {exc}")
            break
        return run_id

    error = f"{attempts} attempt(s); last error: {last_error}"[:2000]
    conn.execute(
        """
        UPDATE job_runs
        SET finished_at = ?, status = 'failed', error = ?
        WHERE id = ?
        """,
        (_utcnow(), error, run_id),
    )
    conn.commit()
    return run_id


def recent_job_runs(
    conn: sqlite3.Connection,
    *,
    job: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return newest-first run rows for owner inspection (/status later)."""
    bounded = max(1, min(limit, 100))
    if job is None:
        rows = conn.execute(
            "SELECT * FROM job_runs ORDER BY id DESC LIMIT ?", (bounded,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM job_runs WHERE job = ? ORDER BY id DESC LIMIT ?",
            (job, bounded),
        ).fetchall()
    return [dict(row) for row in rows]
