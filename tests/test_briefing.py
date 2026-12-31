"""Briefing composer guards (Phase 3.8, #35): section composition from fresh
synthesis outputs, per-channel formatting, graceful empty-day degradation
with stated reasons, bilingual labels, idempotent storage, job registration."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.ai.synthesis import SYNTHESIS_PROMPT_VERSION
from app.briefing import composer
from app.db.connection import connect
from app.db.migrate import apply_migrations
from app.scheduler.jobs import default_jobs
from app.scheduler.registry import build_trigger
from app.symbols.registry import upsert_symbol


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "briefing.db")
    apply_migrations(conn)
    return conn


def _store_synthesis(conn, kind: str, subject: str, output: dict, now: datetime) -> None:
    conn.execute(
        """
        INSERT INTO synthesis_outputs
            (kind, subject, prompt_version, input_hash, model, output_json,
             created_at, expires_at)
        VALUES (?, ?, ?, ?, 'strong-model', ?, ?, ?)
        """,
        (
            kind,
            subject,
            SYNTHESIS_PROMPT_VERSION,
            f"hash-{kind}-{subject}",
            json.dumps(output),
            (now - timedelta(minutes=5)).isoformat(timespec="seconds"),
            (now + timedelta(hours=6)).isoformat(timespec="seconds"),
        ),
    )
    conn.commit()


def test_compose_briefing_channels_sections_and_degraded_sections(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        upsert_symbol(conn, "PKOBP", "GPW", asset_class="stock", currency="PLN")
        upsert_symbol(conn, "ETFBW20TR", "GPW", asset_class="etf", currency="PLN")
        _store_synthesis(
            conn,
            "market",
            "market",
            {"text": "Rynek w spokojnym nastroju", "key_points": ["WIG20 stabilnie"], "risks": ["Ryzyko zewnętrzne"]},
            now,
        )
        _store_synthesis(
            conn,
            "company",
            "PKOBP",
            {"text": "Analiza PKO BP", "key_points": ["Wyniki rosną"], "risks": ["Ryzyko regulacyjne"]},
            now,
        )
        _store_synthesis(
            conn,
            "company",
            "ETFBW20TR",
            {"text": "Analiza ETF WIG20", "key_points": [], "risks": []},
            now,
        )
        conn.commit()

        outcome = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=now, language="pl"
        )
        conn.commit()

        assert outcome.status == "ok"
        assert outcome.counts["date"] == "2026-12-31"
        assert outcome.counts["composed"] == 3
        assert outcome.counts["empty_channels"] == 2
        assert outcome.counts["channels"]["daily"]["status"] == "composed"
        assert outcome.counts["channels"]["stocks"]["status"] == "composed"
        assert outcome.counts["channels"]["etfs"]["status"] == "composed"
        assert outcome.counts["channels"]["bonds"]["status"] == "empty"
        assert outcome.counts["channels"]["purchased"]["status"] == "empty"

        rows = {
            r["channel"]: r
            for r in conn.execute("SELECT * FROM briefings WHERE date = '2026-12-31'").fetchall()
        }
        assert set(rows) == {"daily", "stocks", "etfs", "bonds", "purchased"}

        daily = json.loads(rows["daily"]["payload_json"])
        assert rows["daily"]["status"] == "composed"
        assert "Rynek w spokojnym nastroju" in daily["text"]
        assert "WIG20 stabilnie" in daily["text"]
        assert any("Źródła nieaktualne" in m for m in daily["missing"])
        assert any(section["title"] == "Przegląd rynku" for section in daily["sections"])

        stocks = json.loads(rows["stocks"]["payload_json"])
        assert "PKOBP" in stocks["text"] and "Analiza PKO BP" in stocks["text"]
        assert "Wyniki rosną" in stocks["text"]
        etfs = json.loads(rows["etfs"]["payload_json"])
        assert "ETFBW20TR" in etfs["text"]
        assert "ETFBW20TR" not in stocks["text"]

        bonds = rows["bonds"]
        assert bonds["status"] == "empty"
        assert "#34" in bonds["reason_if_empty"]
        bonds_payload = json.loads(bonds["payload_json"])
        assert bonds_payload["sections"] == []
        assert "#34" in bonds_payload["text"]  # never silent

        purchased = rows["purchased"]
        assert purchased["status"] == "empty"
        assert "#32/#33" in purchased["reason_if_empty"]
        assert "#32/#33" in json.loads(purchased["payload_json"])["text"]

        # Re-run same day is idempotent (same rows, no duplicates).
        again = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=now, language="pl"
        )
        conn.commit()
        assert again.counts["composed"] == 3
        assert conn.execute("SELECT COUNT(*) FROM briefings").fetchone()[0] == 5
    finally:
        conn.close()


def test_empty_day_degrades_with_stated_reason_in_both_languages(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        outcome = composer.compose_briefing(conn, day=date(2026, 12, 31), now=now, language="pl")
        conn.commit()
        assert outcome.status == "ok"
        assert outcome.counts["composed"] == 0
        assert outcome.counts["empty_channels"] == 5
        rows = conn.execute("SELECT * FROM briefings ORDER BY channel").fetchall()
        assert len(rows) == 5
        for row in rows:
            assert row["status"] == "empty"
            assert row["reason_if_empty"]
            payload = json.loads(row["payload_json"])
            assert payload["text"]
            assert row["channel"] in payload["text"] or "Briefing" in payload["text"]
        daily = conn.execute(
            "SELECT * FROM briefings WHERE channel = 'daily'"
        ).fetchone()
        assert "Brak świeżej syntezy rynku" in daily["reason_if_empty"]
        assert "Brak świeżej syntezy rynku" in json.loads(daily["payload_json"])["text"]

        en = composer.compose_briefing(
            conn, day=date(2026, 12, 30), now=now, language="en"
        )
        conn.commit()
        en_daily = conn.execute(
            "SELECT * FROM briefings WHERE date = '2026-12-30' AND channel = 'daily'"
        ).fetchone()
        assert "No fresh market synthesis" in en_daily["reason_if_empty"]
        assert "Daily briefing" in json.loads(en_daily["payload_json"])["text"]
        assert en.counts["empty_channels"] == 5
    finally:
        conn.close()


def test_briefing_daily_job_registered():
    jobs = default_jobs()
    spec = jobs["briefing_daily"]
    assert spec.func is composer.compose_briefing_job
    trigger = build_trigger(spec)
    assert trigger.jitter == 300
    fields = {field.name: str(field) for field in trigger.fields}
    assert fields["hour"] == "19"
    assert fields["minute"] == "0"
    assert str(trigger.timezone) == "Europe/Warsaw"
