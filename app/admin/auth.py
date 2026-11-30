"""Admin session auth (roadmap 1.7, single admin per Q26).

The session cookie is signed with itsdangerous (TTL); the signing material
derives from the admin password. Login is rate-limited in-process — adequate
for a single-admin personal tool under one Passenger process.
"""

from __future__ import annotations

import hmac
import time

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE = "mm_admin_session"
SESSION_TTL_SECONDS = 12 * 3600
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 300


class LoginRateLimited(Exception):
    pass


class LoginRateLimiter:
    """Sliding-window per-client rate limit (in-memory, single process)."""

    def __init__(
        self, max_attempts: int = LOGIN_MAX_ATTEMPTS, window: float = LOGIN_WINDOW_SECONDS
    ) -> None:
        self.max_attempts = max_attempts
        self.window = window
        self._attempts: dict[str, list[float]] = {}

    def check(self, client_key: str) -> None:
        """Record an attempt; raise LoginRateLimited over the window budget."""
        now = time.monotonic()
        recent = [t for t in self._attempts.get(client_key, []) if now - t < self.window]
        if len(recent) >= self.max_attempts:
            raise LoginRateLimited(client_key)
        recent.append(now)
        self._attempts[client_key] = recent

    def reset(self, client_key: str) -> None:
        self._attempts.pop(client_key, None)


class AdminAuth:
    """Single-admin session handling: issue, verify, password check."""

    def __init__(self, admin_password: str) -> None:
        self._admin_password = admin_password
        self._serializer = URLSafeTimedSerializer(
            f"{admin_password}::marketmind-session", salt="admin-session"
        )
        self.limiter = LoginRateLimiter()

    def issue(self, subject: str = "admin") -> str:
        return self._serializer.dumps(subject)

    def verify(self, token: str | None, max_age: int = SESSION_TTL_SECONDS) -> bool:
        if not token:
            return False
        try:
            self._serializer.loads(token, max_age=max_age)
            return True
        except (BadSignature, SignatureExpired):
            return False

    def password_matches(self, candidate: str) -> bool:
        return hmac.compare_digest(self._admin_password, candidate)
