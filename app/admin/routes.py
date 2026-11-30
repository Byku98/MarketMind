"""Admin routes: login/logout + secrets listing (name + hint only, ADR 0004)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from app.admin.auth import SESSION_COOKIE, AdminAuth, LoginRateLimited
from app.secrets.service import SecretsService

router = APIRouter(prefix="/admin")


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _auth(request: Request) -> AdminAuth:
    return request.app.state.admin_auth


def _secrets(request: Request) -> SecretsService:
    return request.app.state.secrets


@router.post("/login")
def login(request: Request, response: Response, body: dict) -> dict:
    auth = _auth(request)
    try:
        auth.limiter.check(_client_key(request))
    except LoginRateLimited:
        raise HTTPException(status_code=429, detail="too many login attempts") from None
    if not auth.password_matches(str(body.get("password", ""))):
        raise HTTPException(status_code=401, detail="invalid credentials")
    auth.limiter.reset(_client_key(request))
    response.set_cookie(
        SESSION_COOKIE,
        auth.issue(),
        max_age=12 * 3600,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/secrets")
def list_secrets(request: Request) -> list[dict[str, str]]:
    """Name + masked hint only — values never leave the server (ADR 0004)."""
    return _secrets(request).list_hints()
