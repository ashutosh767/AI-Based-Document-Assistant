"""Accounts, passwords, login sessions and login throttling."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .db import LoginSession, User, get_db, now

COOKIE = "session"
MIN_PASSWORD = 10
_N, _R, _P = 2**15, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=2**26)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


NO_PASSWORD = "!"  # accounts that sign in with Google only


def verify_password(password: str, stored: str) -> bool:
    if stored == NO_PASSWORD:
        verify_password(password, _DUMMY)  # take as long as a real check
        return False
    _, n, r, p, salt, digest = stored.split("$")
    actual = hashlib.scrypt(
        password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), maxmem=2**26
    )
    return hmac.compare_digest(actual, base64.b64decode(digest))


# Checked when an email is unknown, so response time does not reveal who has an account.
_DUMMY = hash_password(secrets.token_urlsafe())


def clean_email(email: str) -> str:
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s.]+", email):
        raise HTTPException(422, "Enter a valid email address.")
    return email


def check_new_password(password: str, email: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters for your password.")
    if len(password) > 200:
        raise HTTPException(422, "Use a password under 200 characters.")
    if password.lower() == email or len(set(password)) < 4:
        raise HTTPException(422, "Choose a password that is harder to guess.")


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.email == email))
    ok = verify_password(password[:200], user.password_hash if user else _DUMMY)
    return user if user and ok else None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, user: User, response: Response) -> None:
    """Only a hash of the token is stored, so a leaked database cannot sign anyone in."""
    token = secrets.token_urlsafe(32)
    lifetime = timedelta(days=settings.session_days)
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    db.add(LoginSession(token_hash=_digest(token), user_id=user.id, expires_at=now() + lifetime))
    response.set_cookie(
        COOKIE, token, max_age=int(lifetime.total_seconds()), httponly=True,
        samesite="lax", secure=settings.cookie_secure, path="/",
    )  # fmt: skip


def end_session(db: Session, token: str | None, response: Response) -> None:
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == _digest(token)))
    response.delete_cookie(COOKIE, path="/")


def current_user(
    db: Annotated[Session, Depends(get_db)], session: Annotated[str | None, Cookie()] = None
) -> User:
    if session:
        user = db.scalar(
            select(User)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(LoginSession.token_hash == _digest(session), LoginSession.expires_at > now())
        )
        if user:
            return user
    raise HTTPException(401, "Sign in to continue.")


class Throttle:
    """Counts recent attempts in memory. Enough for one server process."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds = limit, seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _recent(self, key: str) -> deque[float]:
        hits = self._hits[key]
        while hits and hits[0] < time.monotonic() - self.seconds:
            hits.popleft()
        return hits

    def check(self, key: str) -> None:
        with self._lock:
            blocked = len(self._recent(key)) >= self.limit
            if not self._hits[key]:
                del self._hits[key]
        if blocked:
            raise HTTPException(429, "Too many attempts. Wait a few minutes, then try again.")

    def hit(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


login_by_account = Throttle(10, 15 * 60)
login_by_address = Throttle(50, 15 * 60)
signup_by_address = Throttle(10, 60 * 60)
questions_by_user = Throttle(20, 60)
keys_by_user = Throttle(10, 15 * 60)
