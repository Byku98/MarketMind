"""In-process APScheduler service (Phase 2.5, #15)."""

from __future__ import annotations

from collections.abc import Mapping
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from app.db.connection import Database
from app.scheduler.registry import DEFAULT_TIMEZONE, JobSpec, build_trigger
from app.scheduler.runner import run_job


class SchedulerService:
    """Owns the background scheduler and wires registered JobSpecs."""

    def __init__(
        self,
        db: Database,
        registry: Mapping[str, JobSpec] | None = None,
        *,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> None:
        self._db = db
        self._registry = dict(registry or {})
        self._timezone = timezone
        self._scheduler = BackgroundScheduler(timezone=ZoneInfo(timezone))

    def start(self) -> None:
        for spec in self._registry.values():
            self._scheduler.add_job(
                self._run,
                trigger=build_trigger(spec, timezone=self._timezone),
                args=[spec],
                id=spec.name,
                name=spec.name,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )
        self._scheduler.start()

    def stop(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=True)

    def run_now(self, job_id: str) -> None:
        """Execute a registered job immediately (manual trigger / tests)."""
        if job_id not in self._registry:
            raise KeyError(f"unknown job: {job_id}")
        self._run(self._registry[job_id])

    def scheduled_job_ids(self) -> list[str]:
        return sorted(job.id for job in self._scheduler.get_jobs())

    def _run(self, spec: JobSpec) -> None:
        conn = self._db.connection()
        run_job(
            conn,
            spec.name,
            spec.func,
            max_retries=spec.max_retries,
            base_backoff_seconds=spec.base_backoff_seconds,
        )
