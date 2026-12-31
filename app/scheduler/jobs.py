"""Default scheduler job registry (Phase 2)."""

from __future__ import annotations

from app.ai.content_cache import collect_content_cache_job
from app.ai.prefilter import collect_prefilter_job
from app.ai.synthesis import collect_synthesis_job
from app.ai.triage import collect_triage_job
from app.briefing.composer import compose_briefing_job
from app.collectors.bonds import bond_note_job
from app.collectors.gpw_xls import collect_gpw_daily_job
from app.collectors.myfund import collect_myfund_job
from app.collectors.nbp import collect_nbp_job
from app.collectors.orchestration import stale_source_check_job
from app.collectors.rss import collect_rss_job
from app.discord.delivery import deliver_briefings_job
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
        "rss_fetch": JobSpec(
            name="rss_fetch",
            func=collect_rss_job,
            trigger="interval",
            trigger_kwargs={"minutes": 60},
            jitter_seconds=300,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "myfund_sync": JobSpec(
            name="myfund_sync",
            func=collect_myfund_job,
            trigger="cron",
            trigger_kwargs={"hour": 18, "minute": 30},
            jitter_seconds=300,
            max_retries=3,
            base_backoff_seconds=60.0,
        ),
        "nbp_fx_daily": JobSpec(
            name="nbp_fx_daily",
            func=collect_nbp_job,
            trigger="cron",
            trigger_kwargs={"hour": 13, "minute": 0, "day_of_week": "mon-fri"},
            jitter_seconds=600,
            max_retries=3,
            base_backoff_seconds=60.0,
        ),
        "stale_source_check": JobSpec(
            name="stale_source_check",
            func=stale_source_check_job,
            trigger="cron",
            trigger_kwargs={"hour": 21, "minute": 0},
            jitter_seconds=300,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "prefilter": JobSpec(
            name="prefilter",
            func=collect_prefilter_job,
            trigger="interval",
            trigger_kwargs={"minutes": 60},
            jitter_seconds=120,
            max_retries=2,
            base_backoff_seconds=30.0,
        ),
        "triage": JobSpec(
            name="triage",
            func=collect_triage_job,
            trigger="interval",
            trigger_kwargs={"minutes": 60},
            jitter_seconds=180,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "synthesis": JobSpec(
            name="synthesis",
            func=collect_synthesis_job,
            trigger="interval",
            trigger_kwargs={"minutes": 60},
            jitter_seconds=300,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "content_cache": JobSpec(
            name="content_cache",
            func=collect_content_cache_job,
            trigger="interval",
            trigger_kwargs={"minutes": 60},
            jitter_seconds=240,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "briefing_daily": JobSpec(
            name="briefing_daily",
            func=compose_briefing_job,
            trigger="cron",
            trigger_kwargs={"hour": 19, "minute": 0},
            jitter_seconds=300,
            max_retries=2,
            base_backoff_seconds=60.0,
        ),
        "briefing_delivery": JobSpec(
            name="briefing_delivery",
            func=deliver_briefings_job,
            trigger="cron",
            trigger_kwargs={"hour": 19, "minute": 10},
            jitter_seconds=120,
            max_retries=0,
            base_backoff_seconds=0.0,
        ),
        "bond_note": JobSpec(
            name="bond_note",
            func=bond_note_job,
            trigger="cron",
            trigger_kwargs={"hour": 7, "minute": 0},
            jitter_seconds=300,
            max_retries=1,
            base_backoff_seconds=60.0,
        ),
    }
