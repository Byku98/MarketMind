"""MarketMind FastAPI app (roadmap 1.3).

Factory-based so tests can build the app with explicit Settings. The module
level `app` is what Passenger/uvicorn loads; it fails fast at import when
required configuration is missing (one error, all keys listed).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.admin.auth import SESSION_COOKIE, AdminAuth
from app.admin.routes import router as admin_router
from app.config.settings import Settings, load_settings
from app.db.connection import Database
from app.db.migrate import apply_migrations
from app.discord.interactions import router as discord_router
from app.scheduler.jobs import default_jobs
from app.scheduler.service import SchedulerService
from app.secrets.service import SecretsService


def build_version() -> str:
    """Return the deployed release version from build_info.json (or 'dev')."""
    info_path = Path(__file__).resolve().parent.parent / "build_info.json"
    try:
        return str(json.loads(info_path.read_text(encoding="utf-8"))["version"])
    except (OSError, KeyError, ValueError):
        return "dev"


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.db_path)
        apply_migrations(db.connection())
        app.state.db = db
        app.state.secrets = SecretsService(db, settings.master_key)
        app.state.admin_auth = AdminAuth(settings.admin_password)
        scheduler = SchedulerService(db, default_jobs())
        app.state.scheduler = scheduler
        try:
            scheduler.start()
            yield
        finally:
            scheduler.stop()
            db.close()

    app = FastAPI(title="MarketMind", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(admin_router)
    app.include_router(discord_router)

    @app.middleware("http")
    async def admin_guard_middleware(request: Request, call_next):
        if request.url.path.startswith("/admin") and request.url.path != "/admin/login":
            auth: AdminAuth = request.app.state.admin_auth
            if not auth.verify(request.cookies.get(SESSION_COOKIE)):
                return JSONResponse({"detail": "not authenticated"}, status_code=401)
        return await call_next(request)

    @app.get("/health")
    def health() -> JSONResponse:
        db_ok = bool(app.state.db.ping()) if hasattr(app.state, "db") else False
        secrets_ok = (
            bool(app.state.secrets.self_test()) if hasattr(app.state, "secrets") else False
        )
        ok = db_ok and secrets_ok
        return JSONResponse(
            status_code=200 if ok else 503,
            content={
                "status": "ok" if ok else "degraded",
                "db": "ok" if db_ok else "fail",
                "secrets": "ok" if secrets_ok else "fail",
                "env": settings.env,
                "version": build_version(),
            },
        )

    return app


# Deployment entrypoint (uvicorn / Passenger shim). Built lazily on first
# attribute access so importing this module (e.g. from tests) never boots;
# when uvicorn loads "app.main:app", missing required keys abort boot with
# one error listing every missing key.

_DEFERRED: dict[str, FastAPI] = {}


def __getattr__(name: str) -> FastAPI:
    if name == "app":
        if "app" not in _DEFERRED:
            _DEFERRED["app"] = create_app(load_settings())
        return _DEFERRED["app"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
