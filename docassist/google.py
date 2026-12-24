"""Sign in with Google (OpenID Connect, authorization code flow with PKCE)."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx2

from .config import settings
from .vault import lock, unlock

AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
COOKIE = "google_flow"
MAX_AGE = 600


class GoogleError(RuntimeError):
    pass


@dataclass(frozen=True)
class Identity:
    subject: str  # Google's permanent id for the account; emails can change
    email: str


def enabled() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def begin(redirect_uri: str, link_user: int | None) -> tuple[str, str]:
    """The Google address to visit, and a sealed cookie to check the answer against."""
    flow = {
        "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24), "verifier": secrets.token_urlsafe(48),
        "redirect": redirect_uri, "link": link_user, "at": int(time.time()),
    }  # fmt: skip
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "client_id": settings.google_client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "openid email", "state": flow["state"], "nonce": flow["nonce"],
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    })  # fmt: skip
    return f"{AUTHORIZE}?{query}", lock(json.dumps(flow))


def open_flow(cookie: str | None, state: str) -> dict:
    sealed = unlock(cookie) if cookie else None
    flow = json.loads(sealed) if sealed else None
    if not flow or time.time() - flow["at"] > MAX_AGE or not secrets.compare_digest(flow["state"].encode(), state.encode()):
        raise GoogleError("The sign-in expired or did not start here")
    return flow


async def _exchange(form: dict) -> dict:
    async with httpx2.AsyncClient(timeout=15) as client:
        response = await client.post(TOKEN, data=form)
    if response.status_code != 200:
        raise GoogleError(f"Token exchange failed with HTTP {response.status_code}")
    return response.json()


async def finish(code: str, flow: dict) -> Identity:
    try:
        reply = await _exchange({
            "grant_type": "authorization_code", "code": code, "redirect_uri": flow["redirect"],
            "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
            "code_verifier": flow["verifier"],
        })  # fmt: skip
        # The token arrives straight from Google over HTTPS, so per Google's guidance and
        # OpenID Connect Core 3.1.3.7 its signature need not be checked. The claims must be.
        payload = reply["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (httpx2.HTTPError, KeyError, IndexError, AttributeError, ValueError) as exc:
        raise GoogleError(f"Unexpected answer from Google: {type(exc).__name__}") from exc
    valid = (
        claims.get("iss") in ISSUERS
        and claims.get("aud") == settings.google_client_id
        and claims.get("exp", 0) > time.time()
        and secrets.compare_digest(str(claims.get("nonce", "")).encode(), flow["nonce"].encode())
        and claims.get("sub")
        and claims.get("email")
    )
    if not valid:
        raise GoogleError("The identity token did not pass its checks")
    if claims.get("email_verified") is not True:
        raise GoogleError("The Google email address is not verified")
    return Identity(str(claims["sub"]), claims["email"].strip().lower())
