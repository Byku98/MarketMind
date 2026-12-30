"""Scheduler + job_runs guards (Phase 2.5, #15): success/partial logging,
retry with exponential backoff, persistent failure isolation, trigger jitter."""

from __future__ import annotations

import datetime
import json
import threading
import time
from pathlib import Path

import pytest

from app.db.connection import Database, connect
from app.db.migrate import apply_migrations
from app.scheduler.registry import JobSpec, build_trigger
from app.scheduler.runner import JobOutcome, recent_job_runs, run_job
from app.scheduler.service import SchedulerService


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "jobs.db")
    apply_migrations(conn)
    return conn


def test_successful_job_records_counts_and_connection(tmp_path):
    conn = _conn(tmp_path)
    try:
        seen: list[int] = []

        def job(c):
            seen.append(c.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0])
            return {"prices": 42}

        run_id = run_job(conn, "gpw_xls_daily", job)

        row = conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["job"] == "gpw_xls_daily"
        assert row["status"] == "ok"
        assert json.loads(row["counts_json"]) == {"prices": 42}
        assert row["finished_at"] is not None
        assert row["error"] is None
        assert seen == [1]  # running row already visible to the job
    finally:
        conn.close()


def test_partial_job_status_is_preserved(tmp_path):
    conn = _conn(tmp_path)
    try:
        run_id = run_job(
            conn,
            "rss_fetch",
            lambda _: JobOutcome(status="partial", counts={"ok": 3, "failed": 1}),
        )
        row = conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["status"] == "partial"
        assert json.loads(row["counts_json"]) == {"failed": 1, "ok": 3}
    finally:
        conn.close()


def test_retry_uses_exponential_backoff_then_succeeds(tmp_path):
    conn = _conn(tmp_path)
    try:
        attempts = {"n": 0}
        delays: list[float] = []

        def flaky(_):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise RuntimeError("transient")
            return {"ok": attempts["n"]}

        run_id = run_job(
            conn,
            "flaky_job",
            flaky,
            max_retries=2,
            base_backoff_seconds=0.5,
            sleep=delays.append,
        )

        assert delays == [0.5, 1.0]
        row = conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["status"] == "ok"
        assert json.loads(row["counts_json"]) == {"ok": 3}
        assert row["error"] is None
    finally:
        conn.close()


def test_persistent_failure_is_logged_not_raised_and_other_jobs_run(tmp_path):
    conn = _conn(tmp_path)
    try:
        delays: list[float] = []

        def broken(_):
            raise ValueError("boom")

        failed_id = run_job(
            conn,
            "broken_job",
            broken,
            max_retries=2,
            base_backoff_seconds=1.0,
            sleep=delays.append,
        )
        ok_id = run_job(conn, "healthy_job", lambda _: {"ok": 1})

        failed = conn.execute("SELECT * FROM job_runs WHERE id = ?", (failed_id,)).fetchone()
        assert failed["status"] == "failed"
        assert "3 attempt(s)" in failed["error"]
        assert "ValueError: boom" in failed["error"]
        assert failed["finished_at"] is not None
        assert delays == [1.0, 2.0]

        healthy = conn.execute("SELECT * FROM job_runs WHERE id = ?", (ok_id,)).fetchone()
        assert healthy["status"] == "ok"

        runs = recent_job_runs(conn, limit=5)
        assert [r["id"] for r in runs] == [ok_id, failed_id]
        assert recent_job_runs(conn, job="healthy_job")[0]["id"] == ok_id
    finally:
        conn.close()


def test_failed_job_rolls_back_partial_writes(tmp_path):
    conn = _conn(tmp_path)
    try:
        def writes_then_fails(c):
            c.execute(
                "INSERT INTO sources (kind, name) VALUES ('rss', 'partial-source')"
            )
            raise RuntimeError("crash mid-job")

        run_job(conn, "writes_then_fails", writes_then_fails, max_retries=0, sleep=lambda _: None)

        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
        row = conn.execute("SELECT status FROM job_runs").fetchone()
        assert row["status"] == "failed"
    finally:
        conn.close()


def test_trigger_builds_cron_with_jitter_and_rejects_unknown_trigger():
    spec = JobSpec(
        name="gpw_xls_daily",
        func=lambda _c: None,
        trigger="cron",
        trigger_kwargs={"hour": 17, "minute": 40, "day_of_week": "mon-fri"},
        jitter_seconds=30,
    )
    trigger = build_trigger(spec, timezone="Europe/Warsaw")
    assert trigger.jitter == 30
    assert str(trigger.timezone) == "Europe/Warsaw"

    with pytest.raises(ValueError, match="jitter_seconds"):
        build_trigger(
            JobSpec(name="x", func=lambda _c: None, jitter_seconds=-1)
        )
    with pytest.raises(ValueError, match="unknown trigger"):
        build_trigger(JobSpec(name="x", func=lambda _c: None, trigger="weird"))


def test_counts_are_serialized_with_str_fallback_and_not_retried(tmp_path):
    conn = _conn(tmp_path)
    try:
        calls = {"n": 0}
        delays: list[float] = []

        def dated(_):
            calls["n"] += 1
            return {"date": datetime.date(2026, 12, 30), "count": 1}

        run_id = run_job(
            conn,
            "dated_job",
            dated,
            max_retries=2,
            base_backoff_seconds=1.0,
            sleep=delays.append,
        )

        row = conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["status"] == "ok"
        assert calls["n"] == 1
        assert delays == []
        assert json.loads(row["counts_json"]) == {"count": 1, "date": "2026-12-30"}
    finally:
        conn.close()


def test_invalid_job_result_fails_without_retrying(tmp_path):
    conn = _conn(tmp_path)
    try:
        calls = {"n": 0}
        delays: list[float] = []

        def bad(_):
            calls["n"] += 1
            return object()

        run_id = run_job(
            conn,
            "bad_result",
            bad,
            max_retries=2,
            base_backoff_seconds=1.0,
            sleep=delays.append,
        )

        row = conn.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        assert row["status"] == "failed"
        assert calls["n"] == 1
        assert delays == []
        assert "unsupported job return type" in row["error"]
    finally:
        conn.close()


def test_error_text_redacts_credentials(tmp_path):
    conn = _conn(tmp_path)
    try:
        def broken(_):
            raise RuntimeError("GET https://host/x/api?apiKey=SECRET123&ok=1 failed")

        run_id = run_job(conn, "secret_job", broken, max_retries=0, sleep=lambda _: None)

        error = conn.execute(
            "SELECT error FROM job_runs WHERE id = ?", (run_id,)
        ).fetchone()["error"]
        assert "SECRET123" not in error
        assert "apiKey=***" in error
    finally:
        conn.close()


def test_scheduler_service_fires_registered_jobs_and_survives_failure(tmp_path):
    db = Database(tmp_path / "svc.db")
    apply_migrations(db.connection())
    fired = threading.Event()

    def failing(_c):
        return (_ for _ in ()).throw(RuntimeError("nope"))

    def healthy(_c):
        fired.set()
        return {"ok": 1}

    jobs = {
        "failing": JobSpec(
            name="failing",
            func=failing,
            trigger="interval",
            trigger_kwargs={"seconds": 1},
            max_retries=0,
        ),
        "healthy": JobSpec(
            name="healthy",
            func=healthy,
            trigger="interval",
            trigger_kwargs={"seconds": 1},
        ),
    }
    service = SchedulerService(db, jobs)
    service.start()
    try:
        assert service.scheduled_job_ids() == ["failing", "healthy"]
        assert fired.wait(timeout=5)
        deadline = time.monotonic() + 5
        rows = []
        while time.monotonic() < deadline:
            rows = recent_job_runs(db.connection(), limit=20)
            done = [
                r for r in rows if r["status"] in {"ok", "partial", "failed"}
            ]
            if {r["job"] for r in done} >= {"failing", "healthy"}:
                break
            time.sleep(0.05)
        by_job = {
            r["job"]: r["status"]
            for r in rows
            if r["status"] in {"ok", "partial", "failed"}
        }
        assert by_job["healthy"] == "ok"
        assert by_job["failing"] == "failed"
    finally:
        service.stop()
        service.stop()  # idempotent
        db.close()
