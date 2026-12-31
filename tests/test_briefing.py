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
        assert outcome.counts["empty_channels"] == 3
        assert outcome.counts["channels"]["daily"]["status"] == "composed"
        assert outcome.counts["channels"]["stocks"]["status"] == "composed"
        assert outcome.counts["channels"]["etfs"]["status"] == "composed"
        assert outcome.counts["channels"]["bonds"]["status"] == "empty"
        assert outcome.counts["channels"]["purchased"]["status"] == "empty"
        assert outcome.counts["channels"]["investors"]["status"] == "empty"

        rows = {
            r["channel"]: r
            for r in conn.execute("SELECT * FROM briefings WHERE date = '2026-12-31'").fetchall()
        }
        assert set(rows) == {"daily", "stocks", "etfs", "bonds", "purchased", "investors"}

        daily = json.loads(rows["daily"]["payload_json"])
        assert rows["daily"]["status"] == "composed"
        assert daily["channel"] == "daily"
        assert daily["generated_at"] == "2026-12-31T12:00:00+00:00"
        assert daily["composer_version"] == "briefing-v1"
        assert "Rynek w spokojnym nastroju" in daily["text"]
        assert "WIG20 stabilnie" in daily["text"]
        assert any("Część źródeł danych" in m for m in daily["missing"])
        assert "gpw_xls" not in daily["text"] and "myfund" not in daily["text"]
        assert any(section["title"] == "Przegląd rynku" for section in daily["sections"])

        stocks = json.loads(rows["stocks"]["payload_json"])
        assert "PKOBP" in stocks["text"] and "Analiza PKO BP" in stocks["text"]
        assert "Wyniki rosną" in stocks["text"]
        etfs = json.loads(rows["etfs"]["payload_json"])
        assert "ETFBW20TR" in etfs["text"]
        assert "ETFBW20TR" not in stocks["text"]

        bonds = rows["bonds"]
        assert bonds["status"] == "empty"
        assert "Brak aktualnej notatki o obligacjach" in bonds["reason_if_empty"]
        assert "#34" not in bonds["reason_if_empty"] and "Phase" not in bonds["reason_if_empty"]
        bonds_payload = json.loads(bonds["payload_json"])
        assert bonds_payload["sections"] == []
        assert "Obligacje" in bonds["reason_if_empty"] or "obligacji" in bonds["reason_if_empty"]

        purchased = rows["purchased"]
        assert purchased["status"] == "empty"
        assert "nie jest jeszcze dostępne" in purchased["reason_if_empty"]
        assert "#32" not in purchased["reason_if_empty"]
        assert purchased["reason_if_empty"] in json.loads(purchased["payload_json"])["text"]
        assert rows["investors"]["status"] == "empty"
        assert "publicznych portfeli" in rows["investors"]["reason_if_empty"]

        # Re-run same day is idempotent; delivery-final rows are not overwritten.
        conn.execute(
            "UPDATE briefings SET status = 'sent' WHERE date = '2026-12-31' AND channel = 'daily'"
        )
        conn.commit()
        before = conn.execute(
            "SELECT payload_json, status FROM briefings WHERE date='2026-12-31' AND channel='daily'"
        ).fetchone()
        again = composer.compose_briefing(
            conn, day=date(2026, 12, 31), now=now, language="pl"
        )
        conn.commit()
        after = conn.execute(
            "SELECT payload_json, status FROM briefings WHERE date='2026-12-31' AND channel='daily'"
        ).fetchone()
        assert again.counts["composed"] == 3
        assert conn.execute("SELECT COUNT(*) FROM briefings").fetchone()[0] == 6
        assert (after["status"], after["payload_json"]) == (before["status"], before["payload_json"])
        assert after["status"] == "sent"
    finally:
        conn.close()


def test_empty_day_degrades_with_stated_reason_in_both_languages(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        outcome = composer.compose_briefing(conn, day=date(2026, 12, 31), now=now, language="pl")
        conn.commit()
        assert outcome.status == "partial"
        assert outcome.counts["composed"] == 0
        assert outcome.counts["empty_channels"] == 6
        rows = conn.execute("SELECT * FROM briefings ORDER BY channel").fetchall()
        assert len(rows) == 6
        for row in rows:
            assert row["status"] == "empty"
            assert row["reason_if_empty"]
            payload = json.loads(row["payload_json"])
            assert payload["text"]
            assert payload["channel"] == row["channel"]
            assert row["reason_if_empty"] in payload["text"]
            assert "#" not in payload["text"]
        daily = conn.execute(
            "SELECT * FROM briefings WHERE channel = 'daily'"
        ).fetchone()
        assert "Brak aktualnego podsumowania rynku." in daily["reason_if_empty"]
        assert "Brak aktualnego podsumowania rynku." in json.loads(daily["payload_json"])["text"]

        en = composer.compose_briefing(
            conn, day=date(2026, 12, 30), now=now, language="en"
        )
        conn.commit()
        en_daily = conn.execute(
            "SELECT * FROM briefings WHERE date = '2026-12-30' AND channel = 'daily'"
        ).fetchone()
        assert "No fresh market overview is available." in en_daily["reason_if_empty"]
        assert "Daily briefing" in json.loads(en_daily["payload_json"])["text"]
        assert en.status == "partial"
        assert en.counts["empty_channels"] == 6

        # Unknown language falls back to pl consistently.
        fallback = composer.compose_briefing(
            conn, day=date(2026, 12, 29), now=now, language="de"
        )
        conn.commit()
        assert fallback.counts["language"] == "pl"
        fb = conn.execute(
            "SELECT payload_json FROM briefings WHERE date='2026-12-29' AND channel='daily'"
        ).fetchone()
        assert json.loads(fb["payload_json"])["language"] == "pl"
    finally:
        conn.close()


def test_fresh_sources_omit_stale_note_and_expired_synthesis_is_not_used(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        source_id = int(
            conn.execute(
                "INSERT INTO sources (kind, name, url, active) VALUES ('rss', 'bankier', 'https://x.test/rss', 1)"
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO articles (url_hash, source_id, title, url, collected_at) "
            "VALUES ('a', ?, 'T', 'https://x.test/a', '2026-12-31T10:00:00+00:00')",
            (source_id,),
        )
        conn.execute(
            "INSERT INTO prices (ticker, exchange, date, close, currency, source) "
            "VALUES ('WIG20', 'GPW', '2026-12-31', '2500', 'PLN', 'gpw_xls')"
        )
        conn.execute(
            "INSERT INTO fx_rates (date, base, quote, rate, source) "
            "VALUES ('2026-12-31', 'USD', 'PLN', '4.0', 'nbp')"
        )
        conn.execute(
            "INSERT INTO portfolios (source, external_id, name, base_currency, last_synced_at) "
            "VALUES ('myfund', 'W', 'W', 'PLN', '2026-12-31T10:00:00+00:00')"
        )
        _store_synthesis(
            conn,
            "market",
            "market",
            {"text": "Świeża synteza", "key_points": [], "risks": []},
            now,
        )
        outcome = composer.compose_briefing(conn, day=date(2026, 12, 31), now=now)
        conn.commit()
        assert outcome.status == "ok"
        daily = conn.execute(
            "SELECT * FROM briefings WHERE channel='daily'"
        ).fetchone()
        payload = json.loads(daily["payload_json"])
        assert payload["missing"] == []
        assert "Świeża synteza" in payload["text"]
        assert "Źródeł" not in payload["text"] and "not been updated" not in payload["text"]

        # Expired synthesis (prior day) must not be used.
        conn.execute(
            "UPDATE synthesis_outputs SET expires_at = '2026-12-30T00:00:00+00:00'"
        )
        conn.commit()
        expired = composer.compose_briefing(conn, day=date(2026, 12, 30), now=now)
        conn.commit()
        old_daily = conn.execute(
            "SELECT * FROM briefings WHERE date='2026-12-30' AND channel='daily'"
        ).fetchone()
        payload = json.loads(old_daily["payload_json"])
        assert "Świeża synteza" not in payload["text"]
        assert "Brak aktualnego podsumowania rynku." in old_daily["reason_if_empty"]
        assert expired.status == "partial"
    finally:
        conn.close()


def test_day_datetime_is_converted_to_warsaw_date(tmp_path):
    conn = _conn(tmp_path)
    try:
        now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)  # Jan 1 00:30 Warsaw
        outcome = composer.compose_briefing(conn, day=now, now=now)
        conn.commit()
        assert outcome.counts["date"] == "2027-01-01"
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
