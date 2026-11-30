"""Boot + /health guard (app boots, DB reachable, secrets self-test passes)."""

from __future__ import annotations


def test_health_green(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["secrets"] == "ok"
