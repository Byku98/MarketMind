"""Secrets layer guards (roadmap 1.5): round-trip, masking, wrong-key failure."""

from __future__ import annotations

import pytest
from cryptography.fernet import InvalidToken

from app.secrets.crypto import mask
from app.secrets.service import SecretNotFoundError, SecretsService


def test_round_trip(env, client):  # client boots the app (migrations ran)
    svc = SecretsService(client.app.state.db, "test-master-key-0123456789abcdef")
    hint = svc.set("MYFUND_API_KEY", "abc12345")
    assert hint == "••••2345"
    assert svc.get("MYFUND_API_KEY") == "abc12345"
    # ciphertext must not be the plaintext
    row = client.app.state.db.connection().execute(
        "SELECT ciphertext FROM secrets WHERE name = 'MYFUND_API_KEY'"
    ).fetchone()
    assert "abc12345" not in row["ciphertext"]


def test_list_hints_never_leaks_values(env, client):
    svc = SecretsService(client.app.state.db, "test-master-key-0123456789abcdef")
    svc.set("DISCORD_DAILY_BRIEFING_WEBHOOK", "https://discord.com/api/webhooks/1/secret9z")
    hints = svc.list_hints()
    entry = next(e for e in hints if e["name"] == "DISCORD_DAILY_BRIEFING_WEBHOOK")
    assert entry["hint"] == "••••ebNz" or entry["hint"].startswith("••••")
    assert "secret9z" not in str(hints)
    assert "https://" not in str(hints)


def test_env_overrides_db(env, client, monkeypatch):
    svc = SecretsService(client.app.state.db, "test-master-key-0123456789abcdef")
    svc.set("MYFUND_API_KEY", "db-value")
    monkeypatch.setenv("MYFUND_API_KEY", "env-value")
    assert svc.get("MYFUND_API_KEY") == "env-value"
    monkeypatch.delenv("MYFUND_API_KEY")
    assert svc.get("MYFUND_API_KEY") == "db-value"


def test_wrong_master_key_fails(env, client):
    db = client.app.state.db
    right = SecretsService(db, "test-master-key-0123456789abcdef")
    assert right.self_test() is True  # correct boot persists the probe
    right.set("K", "value1")
    wrong = SecretsService(db, "a-completely-different-key")
    with pytest.raises(InvalidToken):
        wrong.get("K")
    assert wrong.self_test() is False  # wrong key cannot decrypt the probe
    assert not wrong.try_get("K")  # try_get swallows into None


def test_missing_secret_raises(env, client):
    svc = SecretsService(client.app.state.db, "test-master-key-0123456789abcdef")
    with pytest.raises(SecretNotFoundError):
        svc.get("NO_SUCH_SECRET")


def test_mask_last_four_only():
    assert mask("abcdefgh") == "••••efgh"
    assert mask("") == "••••"
