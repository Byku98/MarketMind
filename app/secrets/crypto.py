"""Fernet encryption for the secrets table (ADR 0004).

The master key arrives via the SECRET_MASTER_KEY env var and is never stored
in the DB. Any passphrase is accepted and deterministically stretched to a
Fernet key (SHA-256 → urlsafe-base64), so rotation = change the env var and
re-enter the secrets via the admin UI.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def fernet_from_master_key(master_key: str) -> Fernet:
    digest = hashlib.sha256(master_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def mask(value: str) -> str:
    """Masked hint: last 4 chars only — the most a UI ever shows."""
    return f"••••{value[-4:]}" if value else "••••"


__all__ = ["fernet_from_master_key", "mask", "InvalidToken"]
