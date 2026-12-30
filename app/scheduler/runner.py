"""Job runner + ``job_runs`` log (Phase 2.5, #15).

Every execution appends one ``job_runs`` row: insert ``running`` up front,
then finalize as ``ok`` / ``partial`` / ``failed`` with counts, error and
finished_at. A failing job never raises into the scheduler: exceptions are
caught, retried with exponential backoff, and recorded.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

_FINAL_STATUSES = frozenset({"ok", "partial"})


@dataclass(frozen=True)
class JobOutcome:
    """Optional richer return value from a job function."""

    counts: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"


def _utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
) -> int:
    """Run one job, log it in ``job_runs``, and return the run row id.

    Retries ``max_retries`` times with exponential backoff
    (``base * 2**(attempt-1)``). A final failure is recorded, not raised.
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
            status, counts = _normalize_outcome(result)
            counts_json = json.dumps(counts, sort_keys=True)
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
            return run_id
        except Exception as exc:  # noqa: BLE001 - failure isolation by design
            conn.rollback()
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt <= max_retries:
                sleep(base_backoff_seconds * (2 ** (attempt - 1)))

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
    if job is None:
        rows = conn.execute(
            "SELECT * FROM job_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM job_runs WHERE job = ? ORDER BY id DESC LIMIT ?",
            (job, limit),
        ).fetchall()
    return [dict(row) for row in rows]
