"""Encrypts API keys before they are stored.

The encryption key comes from SECRET_KEY, or from a file made on first use. A
stolen database alone does not reveal anyone's API key; back up the file with it.
"""
from __future__ import annotations

import base64
import hashlib
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    if settings.secret_key:
        digest = hashlib.sha256(settings.secret_key.encode()).digest()
        return Fernet(base64.urlsafe_b64encode(digest))
    path = settings.data_dir / "secret.key"
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "wb") as file:
            file.write(Fernet.generate_key())
    except FileExistsError:
        pass
    return Fernet(path.read_bytes())


def lock(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def unlock(value: str) -> str | None:
    """None when the encryption key has changed, so the person is asked for their API key again."""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        return None
