"""Config guard (roadmap 1.4): missing required keys → ONE error listing all."""

from __future__ import annotations

import pytest

from app.config.settings import load_settings


def test_missing_keys_fail_fast_listed_together(monkeypatch):
    for key in ("APP_ADMIN_PASSWORD", "SECRET_MASTER_KEY"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError) as exc:
        load_settings(env_file=None)
    msg = str(exc.value)
    assert "APP_ADMIN_PASSWORD" in msg
    assert "SECRET_MASTER_KEY" in msg
