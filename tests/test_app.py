"""The whole app over HTTP: accounts, privacy between users, the queue, and OpenAI limits."""
import itertools
import json
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from docassist import ai, auth, main, storage
from docassist.config import settings
from docassist.db import ApiKey, Document, LoginSession, User, now, session_scope

PASSWORD = "correct horse battery"
_numbers = itertools.count()


@pytest.fixture(autouse=True)
def reset_throttles():
    for throttle in (auth.login_by_account, auth.login_by_address, auth.signup_by_address, auth.questions_by_user, auth.keys_by_user):
        throttle._hits.clear()


@pytest.fixture
def server(monkeypatch, fake):
    """The running app, with AI services replaced by the fake."""
    clients = {p: fake.llm(p) for p in ("openai", "gemini")}
    real = main.ai.for_user

    def for_user(db, user_id):
        chosen = real(db, user_id)
        clients[chosen.provider.id].own_key = chosen.own_key
        return clients[chosen.provider.id]

    monkeypatch.setattr(main.ai, "for_user", for_user)
    monkeypatch.setattr(main, "worker", main.Worker(main.ai))
    with TestClient(main.app) as running:

        def client():
            """A separate browser, on the same event loop as the server and its workers."""
            other = TestClient(main.app)
            other.portal = running.portal
            return other

        yield client


@pytest.fixture
def person(server):
    def make():
        client = server()
        client.email = f"user{next(_numbers)}@example.com"
        assert client.post("/api/auth/signup", json={"email": client.email, "password": PASSWORD}).status_code == 201
        return client

    return make


@pytest.fixture
def add(samples):
    def upload(client, name="research_paper.pdf", use_ai=False, data=None):
        content = data if data is not None else (samples / name).read_bytes()
        response = client.post("/api/documents", files={"file": (name, content)}, data={"use_ai": str(use_ai).lower()})
        assert response.status_code == 202, response.text
        return wait(client, response.json()["id"])

    return upload


def wait(client, document_id):
    for _ in range(300):
        doc = client.get(f"/api/documents/{document_id}").json()
        if doc["state"] != "working":
            return doc
        time.sleep(0.05)
    raise AssertionError("Processing did not finish")


def fields(doc):
    return {f["key"]: f for f in doc["result"]["fields"]}


# --- Accounts ---


def test_everything_private_needs_a_login(server):
    client = server()
    for path in ("/api/me", "/api/documents", "/api/export.csv", "/api/documents/abc", "/api/documents/abc/original"):
        assert client.get(path).status_code == 401
    assert client.get("/").status_code == client.get("/healthz").status_code == 200


def test_signup_login_logout(server, person):
    client = person()
    again = server()
    assert again.post("/api/auth/signup", json={"email": client.email.upper(), "password": PASSWORD}).status_code == 409
    assert again.post("/api/auth/login", json={"email": client.email, "password": "wrong password"}).status_code == 401
    response = again.post("/api/auth/login", json={"email": client.email, "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    token = again.cookies["session"]
    assert again.post("/api/auth/logout").status_code == 204
    again.cookies.set("session", token)
    assert again.get("/api/me").status_code == 401  # the old cookie is dead, not just forgotten


@pytest.mark.parametrize("email,password", [("nope", PASSWORD), ("a@b.co", "short"), ("a@b.co", "aaaaaaaaaaaa")])
def test_bad_signups(server, email, password):
    assert server().post("/api/auth/signup", json={"email": email, "password": password}).status_code == 422


def test_password_guessing_is_throttled(server, person):
    email = person().email
    client = server()
    codes = [client.post("/api/auth/login", json={"email": email, "password": f"guess {i}"}).status_code for i in range(11)]
    assert codes == [401] * 10 + [429]


def test_expired_session_is_refused(person):
    client = person()
    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == client.email))
        db.scalar(select(LoginSession).where(LoginSession.user_id == user.id)).expires_at = now() - timedelta(seconds=1)
    assert client.get("/api/me").status_code == 401


def test_secrets_are_stored_hashed(person):
    client = person()
    with session_scope() as db:
        assert PASSWORD not in db.scalar(select(User.password_hash).where(User.email == client.email))
        assert client.cookies["session"] not in list(db.scalars(select(LoginSession.token_hash)))


def test_changing_password_signs_out_other_devices(server, person):
    client = person()
    other = server()
    other.post("/api/auth/login", json={"email": client.email, "password": PASSWORD})
    assert client.post("/api/me/password", json={"current": "wrong", "new": "another long one"}).status_code == 403
    assert client.post("/api/me/password", json={"current": PASSWORD, "new": "another long one"}).status_code == 204
    assert client.get("/api/me").status_code == 200 and other.get("/api/me").status_code == 401


def test_requests_from_other_sites_are_refused(person):
    client = person()
    assert client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/me", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/me").status_code == 200


# --- Documents ---


def test_people_cannot_reach_each_others_documents(person, add):
    owner, other = person(), person()
    doc = add(owner)
    base = f"/api/documents/{doc['id']}"
    attempts = [
        other.get(base), other.get(base + "/original"), other.get(base + "/pages/1"), other.delete(base),
        other.patch(base, json={"reviewed": True}), other.post(base + "/reprocess", json={}),
        other.post(base + "/questions", json={"question": "Who?"}),
    ]  # fmt: skip
    assert [r.status_code for r in attempts] == [404] * len(attempts)
    assert other.get("/api/documents").json()["everything"] == 0
    assert "Lindqvist" not in other.get("/api/export.csv").text
    assert owner.get(base).status_code == 200


def test_upload_search_and_files(person, add, samples):
    client = person()
    doc = add(client)
    assert doc["state"] == "check" and doc["doc_type"] == "academic_paper"
    assert client.get(f"/api/documents/{doc['id']}/pages/1").content[:2] == b"\xff\xd8"
    original = client.get(f"/api/documents/{doc['id']}/original")
    assert original.content == (samples / "research_paper.pdf").read_bytes()
    assert "attachment" in original.headers["content-disposition"]
    count = lambda **q: client.get("/api/documents", params=q).json()["total"]  # noqa: E731
    assert count(q="lindqvist hybrid") == 1 and count(q="100%") == 0 and count(q="_") == 1
    assert count(doc_type="invoice") == 0 and count(state="check") == 1


def test_same_file_is_not_added_twice(person, samples):
    client = person()
    files = {"file": ("a.pdf", (samples / "research_paper.pdf").read_bytes())}
    first, second = (client.post("/api/documents", files=files).json() for _ in range(2))
    assert first["id"] == second["id"] and second["duplicate"]


def test_corrections(person, add):
    client = person()
    doc = add(client)
    url = f"/api/documents/{doc['id']}"
    bad = client.patch(url, json={"fields": {"publication_date": "soon"}})
    assert bad.status_code == 422 and "date such as" in bad.json()["detail"]
    fixed = client.patch(url, json={"fields": {"publication_date": "4 March 2025", "doi": ""}}).json()
    assert fields(fixed)["publication_date"]["value"] == "2025-03-04"
    assert fields(fixed)["publication_date"]["source"] == "user"
    assert fields(fixed)["doi"]["raw"] is None
    assert client.get("/api/documents", params={"q": "4 march 2025"}).json()["total"] == 1
    undone = client.patch(url, json={"fields": {"doi": None}}).json()
    assert fields(undone)["doi"]["raw"] == "10.5555/jads.2025.0147"
    assert client.patch(url, json={"reviewed": True}).json()["state"] == "reviewed"
    # Reading it again as the same type keeps the person's corrections.
    client.post(url + "/reprocess", json={"use_ai": False})
    assert fields(wait(client, doc["id"]))["publication_date"]["raw"] == "4 March 2025"


def test_changing_type_drops_corrections_for_the_old_type(person, add):
    client = person()
    doc = add(client)
    url = f"/api/documents/{doc['id']}"
    client.patch(url, json={"fields": {"institution": "Typed by hand"}})
    client.post(url + "/reprocess", json={"doc_type": "academic_record", "use_ai": False})
    again = wait(client, doc["id"])
    assert again["doc_type"] == "academic_record"
    assert fields(again)["institution"]["raw"] != "Typed by hand"


def test_failed_file_and_delete(person, add):
    client = person()
    doc = add(client, "broken.pdf", data=b"%PDF-1.4 broken")
    assert doc["state"] == "failed" and "could not be opened" in doc["error"]
    assert client.delete(f"/api/documents/{doc['id']}").status_code == 204
    assert client.get(f"/api/documents/{doc['id']}").status_code == 404
    assert not storage.original_path(doc["id"]).exists()
    assert client.post("/api/documents", files={"file": ("a.pdf", b"")}).status_code == 400


def test_csv_is_safe_to_open(person, add):
    client = person()
    doc = add(client)
    client.patch(f"/api/documents/{doc['id']}", json={"fields": {"authors": "=HYPERLINK(1)"}})
    text = client.get("/api/export.csv").text
    assert "'=HYPERLINK(1)" in text and "DOI" in text.splitlines()[0]


def test_interrupted_work_resumes_after_restart(monkeypatch, samples):
    data = (samples / "research_paper.pdf").read_bytes()
    main.create_tables()
    with session_scope() as db:
        user = User(email="restart@example.com", password_hash="x")
        db.add(user)
        db.flush()
        doc = Document(user_id=user.id, filename="a.pdf", sha256="r" * 64, size=1, status="processing", use_ai=False, corrections={})
        db.add(doc)
        db.flush()
        storage.save_original(doc.id, data)
    monkeypatch.setattr(main, "worker", main.Worker(main.ai))
    with TestClient(main.app):
        for _ in range(100):
            with session_scope() as db:
                if db.get(Document, doc.id).status == "done":
                    return
            time.sleep(0.05)
    raise AssertionError("The interrupted document was not picked up")


def test_deleting_an_account_removes_everything(server, person, add):
    client = person()
    doc = add(client)
    assert client.post("/api/me/delete", json={"confirm": "wrong"}).status_code == 403
    assert client.post("/api/me/delete", json={"confirm": PASSWORD}).status_code == 204
    assert not storage.original_path(doc["id"]).exists()
    with session_scope() as db:
        assert db.get(Document, doc["id"]) is None
    assert client.post("/api/auth/login", json={"email": client.email, "password": PASSWORD}).status_code == 401


# --- OpenAI ---


def test_questions_keep_only_real_quotes_and_are_saved(person, add, fake):
    client = person()
    doc = add(client, use_ai=True)
    fake.quotes = ["a hybrid pipeline that runs rules first", "this was never written"]
    url = f"/api/documents/{doc['id']}"
    answer = client.post(url + "/questions", json={"question": "What is proposed?"}).json()
    assert answer["quotes"] == ["a hybrid pipeline that runs rules first"]
    assert client.get(url).json()["result"]["questions"][0]["answer"] == "It is there."
    client.post(url + "/questions", json={"question": "And then?"})
    assert [m["role"] for m in fake.requests[-1]["input"]] == ["user", "user", "assistant", "user"]
    usage = client.get("/api/me").json()
    assert usage["calls_today"] == len(fake.requests) and usage["tokens_total"] == 120 * len(fake.requests)


def test_document_kept_off_openai_stays_off(person, add, fake):
    client = person()
    doc = add(client, use_ai=False)
    assert client.post(f"/api/documents/{doc['id']}/questions", json={"question": "Who?"}).status_code == 409
    assert fake.requests == []


def test_daily_limit_stops_calls_but_not_reading(person, add, fake, monkeypatch):
    client = person()
    monkeypatch.setitem(settings.__dict__, "ai_daily_calls", 0)
    doc = add(client, use_ai=True)
    assert fields(doc)["doi"]["raw"] and fake.requests == []
    assert any("limit is used up" in c["message"] for c in doc["result"]["checks"])


@pytest.mark.skipif(not settings.tesseract_cmd, reason="Tesseract is not installed")
def test_id_number_stays_out_of_questions(person, add, fake):
    client = person()
    doc = add(client, "id_card.png", use_ai=True)
    url = f"/api/documents/{doc['id']}"
    client.patch(url, json={"fields": {"id_number": "ZX 99 88 77"}})
    for question in ("Is ARD-7741-0926 valid?", "Is ZX 99 88 77 valid?", "When does it expire?"):
        assert client.post(url + "/questions", json={"question": question}).status_code == 201
    sent = json.dumps(fake.requests)
    assert "7741" not in sent and "99 88" not in sent and "01 JUN 2033" in sent


def test_openai_failure_on_a_question_is_reported(person, add, fake):
    client = person()
    doc = add(client, use_ai=True)
    fake.fail_status = 401
    response = client.post(f"/api/documents/{doc['id']}/questions", json={"question": "Who?"})
    assert response.status_code == 502 and "rejected the API key" in response.json()["detail"]


# --- Choosing an AI service ---

KEY = "test-gemini-key-WXYZ"


@pytest.fixture
def key_check(monkeypatch):
    """Stands in for asking the real service whether a key works."""
    async def check(self, provider, key):
        if key != KEY:
            raise ai.BadKey("Not accepted.")

    monkeypatch.setattr(ai.AI, "check_key", check)


def test_choosing_gemini_with_a_key(person, add, fake, key_check):
    client, other = person(), person()
    assert client.put("/api/me/ai", json={"provider": "gemini", "key": "wrong"}).status_code == 422
    saved = client.put("/api/me/ai", json={"provider": "gemini", "model": "gemini-helium", "key": KEY})
    assert saved.status_code == 200 and saved.json()["provider"] == "gemini" and saved.json()["own_key"]
    assert KEY not in saved.text and KEY not in client.get("/api/me").text  # only the ending is shown
    assert other.get("/api/me").json()["ai"]["provider"] == "openai"
    with session_scope() as db:
        assert KEY not in db.scalar(select(ApiKey.secret))
    fake.fields = {"institution": "Halden University"}
    doc = add(client, use_ai=True)
    assert doc["result"]["summary_source"] == "gemini" and fields(doc)["institution"]["source"] == "gemini"
    assert all("messages" in r and "store" not in r for r in fake.requests)
    removed = client.delete("/api/me/ai/gemini/key").json()
    assert not removed["own_key"]
    with session_scope() as db:
        assert db.scalar(select(ApiKey)) is None


def test_saved_key_is_used_for_that_account_only(server, person, key_check):
    client = person()
    client.put("/api/me/ai", json={"provider": "gemini", "key": KEY})
    with session_scope() as db:
        mine = db.scalar(select(User.id).where(User.email == client.email))
        assert ai.AI().for_user(db, mine)._api_key == KEY
        assert ai.AI().for_user(db, mine + 1000)._api_key == ""


def test_model_must_be_listed(person, key_check):
    assert person().put("/api/me/ai", json={"provider": "gemini", "model": "made-up", "key": KEY}).status_code == 422


@pytest.mark.skipif(not settings.tesseract_cmd, reason="Tesseract is not installed")
def test_id_cards_are_never_sent_to_gemini(person, add, fake, key_check):
    client = person()
    client.put("/api/me/ai", json={"provider": "gemini", "key": KEY})
    doc = add(client, "id_card.png", use_ai=True)
    assert fields(doc)["full_name"]["raw"] == "ELENA MARIS VALEHART" and doc["state"] == "ready"
    assert client.post(f"/api/documents/{doc['id']}/questions", json={"question": "Who?"}).status_code == 409
    assert fake.requests == []


def test_own_key_is_not_held_to_the_shared_limit(person, add, fake, key_check, monkeypatch):
    client = person()
    client.put("/api/me/ai", json={"provider": "gemini", "key": KEY})
    monkeypatch.setitem(settings.__dict__, "ai_daily_calls", 0)
    assert add(client, use_ai=True)["result"]["summary_source"] == "gemini"
