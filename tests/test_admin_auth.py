"""Admin auth guards (roadmap 1.7): cookie flow, expired session, wrong
password, middleware on /admin/*."""

from __future__ import annotations

from app.admin.auth import AdminAuth
from tests.conftest import ADMIN_PASSWORD


def _login(client, password):
    return client.post("/admin/login", json={"password": password})


def test_wrong_password_401(client):
    assert _login(client, "nope").status_code == 401


def test_login_sets_cookie_and_secrets_list_works(client):
    resp = _login(client, ADMIN_PASSWORD)
    assert resp.status_code == 200
    assert "mm_admin_session" in resp.cookies
    assert client.get("/admin/secrets").status_code == 200


def test_admin_requires_auth(client):
    assert client.get("/admin/secrets").status_code == 401


def test_expired_session_rejected(env):
    auth = AdminAuth(ADMIN_PASSWORD)
    token = auth.issue()
    assert auth.verify(token) is True
    assert auth.verify(token, max_age=-1) is False  # TTL enforcement


def test_logout_clears_access(authed_client):
    assert authed_client.get("/admin/secrets").status_code == 200
    authed_client.post("/admin/logout")
    assert authed_client.get("/admin/secrets").status_code == 401
