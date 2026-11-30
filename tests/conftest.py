"""Shared fixtures: isolated DB + env per test; TestClient with explicit Settings."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.main import create_app

MASTER_KEY = "test-master-key-0123456789abcdef"
ADMIN_PASSWORD = "test-admin-password"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the app at a temp DB with known admin credentials."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("APP_ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("SECRET_MASTER_KEY", MASTER_KEY)
    return tmp_path


def make_settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def client(env: Path) -> Iterator[TestClient]:
    app = create_app(make_settings())
    with TestClient(app) as c:
        yield c


@pytest.fixture
def authed_client(client: TestClient) -> TestClient:
    resp = client.post("/admin/login", json={"password": ADMIN_PASSWORD})
    assert resp.status_code == 200
    return client
