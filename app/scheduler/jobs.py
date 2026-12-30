"""Default scheduler job registry (Phase 2)."""

from __future__ import annotations

from app.collectors.gpw_xls import collect_gpw_daily_job
from app.scheduler.registry import JobSpec


def default_jobs() -> dict[str, JobSpec]:
    """Return the declarative registry of scheduled jobs."""
    return {
        "gpw_xls_daily": JobSpec(
            name="gpw_xls_daily",
            func=collect_gpw_daily_job,
            trigger="cron",
            trigger_kwargs={"hour": 18, "minute": 15, "day_of_week": "mon-fri"},
            jitter_seconds=900,
            max_retries=3,
            base_backoff_seconds=60.0,
        ),
    }
