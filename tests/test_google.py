"""Google sign-in, with Google's token endpoint replaced."""
import base64
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from docassist import google
from docassist.config import settings
from docassist.db import GoogleAccount, User, session_scope
from tests.test_app import PASSWORD, person, reset_throttles, server  # noqa: F401

CLIENT = "id.apps.googleusercontent.com"


@pytest.fixture
def goog(monkeypatch):
    """Visits Google as `email` and comes back, optionally with altered token claims."""
    monkeypatch.setitem(settings.__dict__, "google_client_id", CLIENT)
    monkeypatch.setitem(settings.__dict__, "google_client_secret", "shh")

    def visit(client, email, sub=None, link=False, state=None, **changes):
        start = client.get("/api/auth/google/start", params={"link": link}, follow_redirects=False)
        sent = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
        assert sent["code_challenge_method"] == "S256" and "shh" not in start.headers["location"]

        async def exchange(form):
            digest = google.hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == sent["code_challenge"]
            claims = {"iss": "https://accounts.google.com", "aud": CLIENT, "exp": time.time() + 60, "nonce": sent["nonce"],
                      "sub": f"sub-{email}" if sub is None else sub, "email": email, "email_verified": True} | changes  # fmt: skip
            return {"id_token": "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + ".s"}

        monkeypatch.setattr(google, "_exchange", exchange)
        back = client.get("/api/auth/google/callback", params={"code": "c", "state": state or sent["state"]}, follow_redirects=False)
        return back.headers["location"]

    return visit


def test_new_and_returning_google_user(server, goog):  # noqa: F811
    client = server()
    assert goog(client, "g1@example.com") == "/"
    me = client.get("/api/me").json()
    assert (me["email"], me["has_password"], me["google"]) == ("g1@example.com", False, "g1@example.com")
    again = server()
    assert goog(again, "renamed@example.com", sub="sub-g1@example.com") == "/"  # same person, new address
    assert again.get("/api/me").json()["email"] == "g1@example.com"
    # There is no password that works, not even the stored marker.
    for guess in ("", "!", PASSWORD):
        assert server().post("/api/auth/login", json={"email": "g1@example.com", "password": guess}).status_code == 401
    assert client.delete("/api/me/google").status_code == 409
    assert client.post("/api/me/delete", json={"confirm": "wrong"}).status_code == 403
    assert client.post("/api/me/delete", json={"confirm": "g1@example.com"}).status_code == 204
    with session_scope() as db:
        assert db.scalar(select(GoogleAccount).where(GoogleAccount.subject == "sub-g1@example.com")) is None


def test_existing_password_account_is_not_taken_over(server, person, goog):  # noqa: F811
    owner = person()
    stranger = server()
    assert goog(stranger, owner.email) == "/?google=exists"
    assert stranger.get("/api/me").status_code == 401
    # The owner can connect it while signed in, and then use either way in.
    assert goog(owner, owner.email, link=True) == "/?google=connected#/account"
    assert goog(stranger, owner.email) == "/"
    assert stranger.get("/api/me").json()["email"] == owner.email
    assert goog(person(), owner.email, link=True) == "/?google=taken#/account"
    assert owner.delete("/api/me/google").status_code == 204


@pytest.mark.parametrize("changes", [
    {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": 1}, {"nonce": "old"}, {"email_verified": False}, {"sub": ""},
])  # fmt: skip
def test_bad_tokens_are_refused(server, goog, changes):  # noqa: F811
    client = server()
    assert goog(client, "bad@example.com", **changes) == "/?google=failed"
    assert client.get("/api/me").status_code == 401


def test_answers_that_did_not_start_here_are_refused(server, goog):  # noqa: F811
    client = server()
    assert goog(client, "x@example.com", state="forged") == "/?google=failed"
    no_cookie = server().get("/api/auth/google/callback?code=c&state=s", follow_redirects=False)
    assert no_cookie.headers["location"] == "/?google=failed"
    cancelled = client.get("/api/auth/google/callback?error=access_denied", follow_redirects=False)
    assert cancelled.headers["location"] == "/?google=cancelled"


def test_linking_needs_the_same_person_to_come_back(server, person, goog, monkeypatch):  # noqa: F811
    client = person()
    real = google.open_flow
    monkeypatch.setattr(google, "open_flow", lambda c, s: real(c, s) | {"link": 999999})
    assert goog(client, client.email, link=True) == "/?google=failed"


def test_closed_signups_apply_to_google(server, goog, monkeypatch):  # noqa: F811
    monkeypatch.setitem(settings.__dict__, "allow_signup", False)
    assert goog(server(), "late@example.com") == "/?google=closed"
    with session_scope() as db:
        assert db.scalar(select(User).where(User.email == "late@example.com")) is None


def test_button_is_hidden_until_set_up(server):  # noqa: F811
    client = server()
    assert client.get("/api/config").json()["google"] is False
    assert client.get("/api/auth/google/start", follow_redirects=False).headers["location"] == "/?google=off"
