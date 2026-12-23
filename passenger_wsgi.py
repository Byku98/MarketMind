"""Passenger WSGI entry point — shared-hosting deployment (ADR 0006).

Passenger speaks WSGI; MarketMind is ASGI (FastAPI). The shim boots uvicorn
in a daemon thread on a free localhost port and proxies each WSGI request to
it over HTTP. One process, one background thread — same pattern as the
NetVisor precedent on SEOHost.

Passenger / DirectAdmin config:
    Startup file:  passenger_wsgi.py
    Entry point:   application

If Passenger delivers a mount prefix in PATH_INFO without SCRIPT_NAME, set
MARKETMIND_BASE_PATH=/backend in the server .env.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterable
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import quote

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
os.chdir(APP_ROOT)

_HOST = "127.0.0.1"
_STARTUP_TIMEOUT_S = 30.0
_REQUEST_TIMEOUT_S = 120.0

_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}

_lock = threading.Lock()
_port: int | None = None
_server: Any = None
_thread: threading.Thread | None = None


def _pick_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((_HOST, 0))
        return int(sock.getsockname()[1])


def _reset_server_state() -> None:
    global _port, _server, _thread
    _port, _server, _thread = None, None, None


def _start_uvicorn() -> int:
    """Start uvicorn once per Passenger worker and return its local port."""
    global _port, _server, _thread
    if _port is not None and _thread is not None and _thread.is_alive():
        return _port

    with _lock:
        if _port is not None and _thread is not None and _thread.is_alive():
            return _port

        from uvicorn import Config, Server

        port = _pick_port()
        config = Config(
            "app.main:app",
            host=_HOST,
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = Server(config)
        thread = threading.Thread(target=server.run, name="marketmind-uvicorn", daemon=True)
        _port, _server, _thread = port, server, thread
        thread.start()

        deadline = time.monotonic() + _STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if not thread.is_alive():
                _reset_server_state()
                raise RuntimeError(
                    "MarketMind app failed to start (check server .env and application logs)"
                )
            try:
                with socket.create_connection((_HOST, port), timeout=0.25):
                    return port
            except OSError:
                time.sleep(0.05)

        server.should_exit = True
        thread.join(timeout=2.0)
        _reset_server_state()
        raise RuntimeError("MarketMind uvicorn did not start within 30 seconds")


def _request_path(environ: dict[str, Any]) -> str:
    path = environ.get("PATH_INFO") or "/"
    prefixes = [
        value.rstrip("/")
        for value in (
            environ.get("SCRIPT_NAME") or "",
            os.environ.get("MARKETMIND_BASE_PATH", ""),
        )
        if value and value.strip("/")
    ]
    # Some Passenger setups leave the mount prefix in PATH_INFO; strip it so
    # the ASGI app sees its native routes (/health, /admin, /api, ...).
    for prefix in prefixes:
        if path == prefix or path.startswith(prefix + "/"):
            path = path[len(prefix):] or "/"
            break
    if not path.startswith("/"):
        path = "/" + path
    # PATH_INFO is percent-decoded per WSGI; re-encode before the HTTP request.
    path = quote(path, safe="/:@!$&'()*+,;=~-._")
    query = environ.get("QUERY_STRING") or ""
    return f"{path}?{query}" if query else path


def _request_headers(environ: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in environ.items():
        if not key.startswith("HTTP_"):
            continue
        name = key[5:].replace("_", "-").title()
        if name.lower() in _HOP_BY_HOP:
            continue
        headers[name] = str(value)
    content_type = environ.get("CONTENT_TYPE")
    if content_type:
        headers["Content-Type"] = str(content_type)
    return headers


def _read_body(environ: dict[str, Any]) -> bytes:
    raw_len = environ.get("CONTENT_LENGTH") or ""
    if not raw_len:
        return b""
    try:
        length = int(raw_len)
    except ValueError:
        return b""
    if length <= 0:
        return b""
    stream = environ.get("wsgi.input")
    if stream is None:
        return b""
    return stream.read(length)


def application(
    environ: dict[str, Any],
    start_response: Callable[[str, list[tuple[str, str]]], Any],
) -> Iterable[bytes]:
    """WSGI entry point: proxy one request to the in-process uvicorn server."""
    try:
        port = _start_uvicorn()
    except Exception as exc:  # pragma: no cover - defensive boot path
        print(f"MarketMind WSGI boot error: {exc}", file=sys.stderr)
        start_response(
            "503 Service Unavailable",
            [("Content-Type", "text/plain; charset=utf-8")],
        )
        return [b"MarketMind unavailable (check server .env and logs)\n"]

    method = environ.get("REQUEST_METHOD", "GET").upper()
    has_chunked_body = (
        method in {"POST", "PUT", "PATCH", "DELETE"}
        and not (environ.get("CONTENT_LENGTH") or "")
        and bool(environ.get("HTTP_TRANSFER_ENCODING"))
    )
    if has_chunked_body:
        start_response(
            "411 Length Required",
            [("Content-Type", "text/plain; charset=utf-8")],
        )
        return [b"Length Required\n"]

    body = _read_body(environ)
    headers = _request_headers(environ)
    headers.setdefault("Host", environ.get("HTTP_HOST") or f"{_HOST}:{port}")

    conn = HTTPConnection(_HOST, port, timeout=_REQUEST_TIMEOUT_S)
    try:
        conn.request(method, _request_path(environ), body=body or None, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        response_headers = [
            (name, value)
            for name, value in response.getheaders()
            if name.lower() not in _HOP_BY_HOP
        ]
        start_response(f"{response.status} {response.reason}", response_headers)
        return [payload]
    except Exception as exc:
        print(f"MarketMind WSGI proxy error: {exc!r}", file=sys.stderr)
        start_response(
            "502 Bad Gateway",
            [("Content-Type", "text/plain; charset=utf-8")],
        )
        return [b"MarketMind upstream error\n"]
    finally:
        conn.close()
