"""Secrets service (ADR 0004): set/get/mask/delete; env overrides DB.

get() is for server internals only — FastAPI responses must expose
name + hint, never the value (enforced by review + sanitization tests).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken

from app.db.connection import Database
from app.secrets.crypto import fernet_from_master_key, mask


class SecretNotFoundError(KeyError):
    pass


class SecretsService:
    def __init__(self, db: Database, master_key: str) -> None:
        self._db = db
        self._fernet: Fernet = fernet_from_master_key(master_key)

    # --- write path (admin UI / bootstrap) ---------------------------------

    def set(self, name: str, value: str) -> str:
        """Encrypt and store; returns the masked hint (never the value)."""
        if not name or not value:
            raise ValueError("secret name and value must be non-empty")
        now = datetime.now(UTC).isoformat(timespec="seconds")
        self._db.connection().execute(
            """
            INSERT INTO secrets (name, ciphertext, hint, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                ciphertext=excluded.ciphertext,
                hint=excluded.hint,
                updated_at=excluded.updated_at
            """,
            (name, self._fernet.encrypt(value.encode()).decode(), mask(value), now),
        )
        self._db.connection().commit()
        return mask(value)

    def delete(self, name: str) -> bool:
        cur = self._db.connection().execute("DELETE FROM secrets WHERE name = ?", (name,))
        self._db.connection().commit()
        return cur.rowcount > 0

    # --- read path (server internals only) ---------------------------------

    def get(self, name: str) -> str:
        """Resolve with precedence: env var > DB secret. Raises if neither."""
        env = os.environ.get(name)
        if env:
            return env
        row = self._db.connection().execute(
            "SELECT ciphertext FROM secrets WHERE name = ?", (name,)
        ).fetchone()
        if row is None:
            raise SecretNotFoundError(name)
        return self._fernet.decrypt(row["ciphertext"].encode()).decode()

    def try_get(self, name: str) -> str | None:
        try:
            return self.get(name)
        except (SecretNotFoundError, InvalidToken):
            return None

    # --- display path (safe for API responses) ------------------------------

    def list_hints(self) -> list[dict[str, str]]:
        """Name + masked hint only. This is what admin APIs may return."""
        rows = self._db.connection().execute(
            "SELECT name, hint, updated_at FROM secrets ORDER BY name"
        ).fetchall()
        return [
            {"name": r["name"], "hint": r["hint"], "updated_at": r["updated_at"]}
            for r in rows
        ]

    # --- health --------------------------------------------------------------

    def self_test(self) -> bool:
        """Decrypt a persisted probe with the current key.

        A pure encrypt/decrypt round-trip would pass even with a WRONG master
        key (it just fails against data encrypted by the real one). Storing a
        probe row makes a wrong key fail here — and /health degrade — loudly.
        """
        probe = "marketmind-self-test-0123456789"
        name = "_self_test_probe"
        row = self._db.connection().execute(
            "SELECT ciphertext FROM secrets WHERE name = ?", (name,)
        ).fetchone()
        try:
            if row is None:
                self.set(name, probe)
                return True
            return self._fernet.decrypt(row["ciphertext"].encode()).decode() == probe
        except (InvalidToken, ValueError):
            return False
