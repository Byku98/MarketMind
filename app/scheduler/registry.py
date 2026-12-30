"""Declarative scheduler job registry (Phase 2.5, #15)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

DEFAULT_TIMEZONE = "Europe/Warsaw"


@dataclass(frozen=True)
class JobSpec:
    """One scheduled job entry.

    ``func`` receives a sqlite3 connection (thread-local to the scheduler
    worker) and returns a counts dict, ``None``, or a :class:`JobOutcome`.
    """

    name: str
    func: Callable[[Any], Any]
    trigger: str = "interval"
    trigger_kwargs: dict[str, Any] = field(default_factory=dict)
    jitter_seconds: int = 0
    max_retries: int = 2
    base_backoff_seconds: float = 1.0


def build_trigger(spec: JobSpec, *, timezone: str = DEFAULT_TIMEZONE) -> CronTrigger | IntervalTrigger:
    """Build an APScheduler trigger with the job's jitter applied."""
    if spec.jitter_seconds < 0:
        raise ValueError("jitter_seconds must be >= 0")
    kwargs = dict(spec.trigger_kwargs)
    kwargs.setdefault("timezone", ZoneInfo(timezone))
    if spec.jitter_seconds:
        kwargs["jitter"] = spec.jitter_seconds
    if spec.trigger == "cron":
        return CronTrigger(**kwargs)
    if spec.trigger == "interval":
        return IntervalTrigger(**kwargs)
    raise ValueError(f"unknown trigger type: {spec.trigger!r}")


# Populated by collector/orchestration issues (2.1-2.6). Empty until a
# collector registers its JobSpec.
JOB_REGISTRY: dict[str, JobSpec] = {}
