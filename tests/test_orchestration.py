"""Collection orchestration guards (Phase 2.6, #16): collected-today/stale
status, stale-source job, full cycle failure isolation, GPW weekday catch-up."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.collectors import gpw_xls, orchestration
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.scheduler.runner import JobOutcome, recent_job_runs, run_job


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "orch.db")
    apply_migrations(conn)
    return conn


def _seed_today(conn, day: date) -> None:
    conn.execute(
        "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
        "VALUES ('PKO', 'GPW', ?, '55', 'PLN', 'gpw_xls')",
        (day.isoformat(),),
    )
    conn.execute(
        "INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?, 'USD', 'PLN', '4.0', 'nbp')",
        (day.isoformat(),),
    )
    conn.execute(
        "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'feed', 'https://x.test/rss', 1)"
    )
    source_id = conn.execute("SELECT id FROM sources WHERE name = 'feed'").fetchone()["id"]
    conn.execute(
        "INSERT INTO articles (url_hash, source_id, title, url, collected_at) "
        "VALUES ('h1', ?, 'T', 'https://x.test/a', ?)",
        (source_id, f"{day.isoformat()}T10:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO portfolios (source, external_id, name, base_currency, last_synced_at) "
        "VALUES ('myfund', 'W', 'W', 'PLN', ?)",
        (f"{day.isoformat()}T10:00:00+00:00",),
    )
    conn.commit()


def test_collection_status_reports_collected_today_and_stale(tmp_path):
    conn = _conn(tmp_path)
    try:
        day = date(2026, 12, 31)
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_today(conn, day)

        status = orchestration.collection_status(conn, now=now)
        assert status["stale_sources"] == []
        assert status["not_collected_today"] == []
        for name in ("gpw_xls", "nbp", "rss", "myfund"):
            assert status["sources"][name]["collected_today"] is True
            assert status["sources"][name]["stale"] is False
            assert status["sources"][name]["age_days"] == 0

        # four days later: rss (threshold 2) and myfund (threshold 3) stale;
        # gpw_xls (threshold 4) and nbp (threshold 5) still fresh.
        later = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
        status2 = orchestration.collection_status(conn, now=later)
        assert status2["stale_sources"] == ["rss", "myfund"]
        assert status2["sources"]["rss"]["age_days"] == 4
        assert status2["sources"]["gpw_xls"]["collected_today"] is False

        override = orchestration.collection_status(
            conn, now=later, stale_after_days={"rss": 10, "myfund": 1}
        )
        assert override["stale_sources"] == ["myfund"]
    finally:
        conn.close()


def test_collection_status_missing_sources_are_stale(tmp_path):
    conn = _conn(tmp_path)
    try:
        status = orchestration.collection_status(
            conn, now=datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        )
        assert status["stale_sources"] == ["gpw_xls", "nbp", "rss", "myfund"]
        assert status["not_collected_today"] == ["gpw_xls", "nbp", "rss", "myfund"]
        for detail in status["sources"].values():
            assert detail["last_date"] is None
            assert detail["age_days"] is None
    finally:
        conn.close()


def test_stale_source_check_job_logs_status(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        _seed_today(conn, date(2026, 12, 31))
        good = orchestration.stale_source_check_job(conn, now=now)
        assert good.status == "ok"
        assert good.counts["stale_sources"] == []

        stale = orchestration.stale_source_check_job(
            conn, now=now, stale_after_days={"rss": -1}
        )
        assert stale.status == "partial"
        assert stale.counts["stale_sources"] == ["rss"]
    finally:
        conn.close()


def test_collection_cycle_isolates_failures_and_logs_all_runs(tmp_path):
    conn = _conn(tmp_path)
    try:
        calls: list[str] = []

        def ok_a(_c):
            calls.append("a")
            return {"rows": 1}

        def boom(_c):
            calls.append("boom")
            raise RuntimeError("source down")

        def ok_b(_c):
            calls.append("b")
            return {"rows": 2}

        outcome = orchestration.run_collection_cycle(
            conn,
            jobs=(("source_a", ok_a), ("source_broken", boom), ("source_b", ok_b)),
            max_retries=0,
        )
        conn.commit()

        assert outcome.status == "partial"
        assert calls == ["a", "boom", "b"]
        assert outcome.counts["totals"] == {"jobs": 3, "failed": 1}
        statuses = [r["status"] for r in outcome.counts["runs"]]
        assert statuses == ["ok", "failed", "ok"]
        runs = recent_job_runs(conn, limit=10)
        assert [r["job"] for r in runs] == ["source_b", "source_broken", "source_a"]
        assert runs[1]["error"].startswith("1 attempt(s); last error: RuntimeError: source down")
    finally:
        conn.close()


def test_gpw_daily_job_catches_up_missing_weekdays_and_skips_existing(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        # 2026-12-30 already collected; 2026-12-25 is a holiday (no_data).
        conn.execute(
            "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
            "VALUES ('PKO', 'GPW', '2026-12-30', '55', 'PLN', 'gpw_xls')"
        )
        conn.commit()
        calls: list[str] = []

        def fake_archive(conn_, day, **kwargs):
            calls.append(day.isoformat())
            if day == date(2026, 12, 25):
                return JobOutcome(
                    counts={"date": day.isoformat(), "categories": {}, "totals": {"stored": 0}},
                    status="partial",
                )
            return JobOutcome(
                counts={"date": day.isoformat(), "totals": {"stored": 5}},
                status="ok",
            )

        monkeypatch.setattr(gpw_xls, "collect_gpw_archive", fake_archive)
        outcome = gpw_xls.collect_gpw_daily_job(conn, today=date(2026, 12, 31))
        conn.commit()

        assert outcome.status == "ok"
        assert calls == ["2026-12-25", "2026-12-28", "2026-12-29", "2026-12-31"]
        assert outcome.counts["dates"]["2026-12-30"] == {"skipped_existing": True}
        assert outcome.counts["totals"] == {"stored": 15, "errors": 0}
    finally:
        conn.close()


def test_gpw_daily_job_isolates_one_bad_date_and_raises_if_all_fail(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        def flaky(conn_, day, **kwargs):
            if day == date(2026, 12, 29):
                raise RuntimeError("fetch failed")
            return JobOutcome(counts={"date": day.isoformat(), "totals": {"stored": 1}}, status="ok")

        monkeypatch.setattr(gpw_xls, "collect_gpw_archive", flaky)
        outcome = gpw_xls.collect_gpw_daily_job(conn, today=date(2026, 12, 31))
        conn.commit()
        assert outcome.status == "partial"
        assert outcome.counts["totals"] == {"stored": 4, "errors": 1}
        assert outcome.counts["dates"]["2026-12-29"]["error"].startswith(
            "RuntimeError: fetch failed"
        )
    finally:
        conn.close()

    conn2 = _conn(tmp_path / "allfail")
    try:
        def all_bad(conn_, day, **kwargs):
            raise RuntimeError("down")

        monkeypatch.setattr(gpw_xls, "collect_gpw_archive", all_bad)
        with pytest.raises(RuntimeError, match="all GPW catch-up dates failed"):
            gpw_xls.collect_gpw_daily_job(conn2, today=date(2026, 12, 31))
    finally:
        conn2.close()


def test_collection_status_warsaw_midnight_rollover(tmp_path):
    conn = _conn(tmp_path)
    try:
        # 23:30 UTC on Dec 30 is 00:30 Dec 31 in Warsaw -> collected today.
        conn.execute(
            "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'f', 'https://x.test/rss', 1)"
        )
        sid = conn.execute("SELECT id FROM sources WHERE name = 'f'").fetchone()["id"]
        conn.execute(
            "INSERT INTO articles (url_hash, source_id, title, url, collected_at) "
            "VALUES ('h', ?, 'T', 'https://x.test/a', '2026-12-30T23:30:00+00:00')",
            (sid,),
        )
        conn.commit()
        status = orchestration.collection_status(
            conn, now=datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        )
        assert status["sources"]["rss"]["last_date"] == "2026-12-31"
        assert status["sources"]["rss"]["collected_today"] is True
        assert status["sources"]["rss"]["age_days"] == 0
    finally:
        conn.close()


def test_default_collection_jobs_matches_registry():
    jobs = orchestration.default_collection_jobs()
    names = [name for name, _func in jobs]
    registry = default_jobs()
    assert names == [
        name for name in registry
        if name
        not in {
            "stale_source_check",
            "prefilter",
            "triage",
            "synthesis",
            "content_cache",
            "briefing_daily",
            "briefing_delivery",
            "bond_note",
        }
    ]
    for name, func in jobs:
        assert func is registry[name].func


def test_gpw_daily_job_through_run_job_persists_and_fails_cleanly(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    try:
        def good_archive(conn_, day, **kwargs):
            conn_.execute(
                "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
                "VALUES (?, 'GPW', ?, '1', 'PLN', 'gpw_xls')",
                (f"T{day.isoformat()}", day.isoformat()),
            )
            return JobOutcome(
                counts={"date": day.isoformat(), "totals": {"stored": 1}},
                status="ok",
            )

        monkeypatch.setattr(gpw_xls, "collect_gpw_archive", good_archive)
        run_id = run_job(
            conn,
            "gpw_xls_daily",
            lambda c: gpw_xls.collect_gpw_daily_job(c, today=date(2026, 12, 31)),
            max_retries=0,
        )
        assert conn.execute("SELECT status FROM job_runs WHERE id = ?", (run_id,)).fetchone()[
            "status"
        ] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 5
    finally:
        conn.close()

    conn2 = _conn(tmp_path / "fail")
    try:
        def bad_archive(conn_, day, **kwargs):
            raise RuntimeError("down")

        monkeypatch.setattr(gpw_xls, "collect_gpw_archive", bad_archive)
        run_id = run_job(
            conn2,
            "gpw_xls_daily",
            lambda c: gpw_xls.collect_gpw_daily_job(c, today=date(2026, 12, 31)),
            max_retries=0,
        )
        row = conn2.execute("SELECT status, error FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["status"] == "failed"
        assert "all GPW catch-up dates failed" in row["error"]
        assert conn2.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 0
    finally:
        conn2.close()


def test_stale_source_check_job_registered():
    jobs = default_jobs()
    spec = jobs["stale_source_check"]
    assert spec.func is orchestration.stale_source_check_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 300
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "21"
    assert fields["minute"] == "0"
    assert str(trigger.timezone) == "Europe/Warsaw"
