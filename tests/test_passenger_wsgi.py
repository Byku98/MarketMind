"""Passenger WSGI shim smoke: boots embedded uvicorn and serves /health."""

from __future__ import annotations

import io
import json

import passenger_wsgi


def test_passenger_wsgi_serves_health_via_mount_prefix(env):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = headers

    environ = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": "/backend/health",
        "QUERY_STRING": "",
        "SCRIPT_NAME": "/backend",
        "SERVER_NAME": "marketmind.tomaszbyczek.pl",
        "SERVER_PORT": "443",
        "wsgi.url_scheme": "https",
        "wsgi.input": io.BytesIO(b""),
        "CONTENT_LENGTH": "",
        "HTTP_HOST": "marketmind.tomaszbyczek.pl",
    }
    body = b"".join(passenger_wsgi.application(environ, start_response))
    assert captured["status"].startswith("200")
    payload = json.loads(body.decode())
    assert payload["status"] == "ok"
    assert payload["db"] == "ok"
    assert payload["secrets"] == "ok"
