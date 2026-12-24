from __future__ import annotations

import csv
import hashlib
import io
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import pytesseract
from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, google, library, storage
from .ai import AI, BadKey, models_for
from .auth import current_user
from .config import ROOT, settings
from .db import Document, GoogleAccount, LoginSession, Question, SessionLocal, Usage, User, create_tables, get_db, session_scope
from .llm import PROVIDERS, LLMError, Meter, meter, redact_ids
from .pipeline import safe_for_ai
from .schemas import FIELDS, TYPE_LABELS, FieldResult
from .worker import Worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx2").setLevel(logging.WARNING)
STATIC = Path(__file__).parent / "static"
SAMPLES = ROOT / "samples"
PAGE_SIZE = 25
RequestedType = Literal["auto", "invoice", "id_card", "academic_record", "academic_paper", "other"]
Db = Annotated[Session, Depends(get_db)]
Me = Annotated[User, Depends(current_user)]

ai = AI()
worker = Worker(ai)


def _tesseract_version() -> str | None:
    try:
        return str(pytesseract.get_tesseract_version()) if settings.tesseract_cmd else None
    except (pytesseract.TesseractNotFoundError, SystemExit):
        return None


@asynccontextmanager
async def lifespan(_: FastAPI):
    create_tables()
    if not _tesseract_version():
        logging.error("Tesseract was not found, so scans cannot be read.")
    await worker.start()
    yield
    await worker.stop()
    await ai.close()


app = FastAPI(title="Document Assistant", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # The cookie is SameSite=Lax; this also refuses writes sent from other origins.
        origin, site = request.headers.get("origin"), request.headers.get("sec-fetch-site")
        foreign = site not in (None, "same-origin", "none")
        if foreign or (origin and urlsplit(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "This request came from another site."}, 403)
        length = request.headers.get("content-length")
        if length is None and "transfer-encoding" in request.headers:
            return JSONResponse({"detail": "The upload size is missing."}, 411)
        if length and int(length) > (settings.max_file_mb + 1) * 1024 * 1024:
            return JSONResponse({"detail": f"This file is over the {settings.max_file_mb} MB limit."}, 413)
    response = await call_next(request)
    headers = response.headers
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "same-origin"
    headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    )
    if settings.cookie_secure:
        headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/healthz")
def healthz(db: Db) -> dict:
    db.execute(text("SELECT 1"))
    return {"ok": True}


# --- Accounts ------------------------------------------------------------------


class Credentials(BaseModel):
    email: str
    password: str


class PasswordChange(BaseModel):
    current: str
    new: str


class Confirmation(BaseModel):
    confirm: str  # the password, or the email for accounts without one


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@app.get("/api/config")
def config() -> dict:
    """What the sign-in page needs before anyone has signed in."""
    return {"allow_signup": settings.allow_signup, "min_password": auth.MIN_PASSWORD, "google": google.enabled()}


@app.post("/api/auth/signup", status_code=201)
def signup(body: Credentials, request: Request, response: Response, db: Db) -> dict:
    if not settings.allow_signup:
        raise HTTPException(403, "New accounts are turned off on this server.")
    auth.signup_by_address.check(_address(request))
    email = auth.clean_email(body.email)
    auth.check_new_password(body.password, email)
    auth.signup_by_address.hit(_address(request))
    user = User(email=email, password_hash=auth.hash_password(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "An account with this email already exists. Sign in instead.") from exc
    auth.start_session(db, user, response)
    db.commit()
    return {"email": user.email}


@app.post("/api/auth/login")
def login(body: Credentials, request: Request, response: Response, db: Db) -> dict:
    email, address = body.email.strip().lower()[:254], _address(request)
    auth.login_by_account.check(email)
    auth.login_by_address.check(address)
    user = auth.authenticate(db, email, body.password)
    if not user:
        auth.login_by_account.hit(email)
        auth.login_by_address.hit(address)
        raise HTTPException(401, "That email and password don't match.")
    auth.login_by_account.clear(email)
    auth.start_session(db, user, response)
    db.commit()
    return {"email": user.email}


@app.post("/api/auth/logout", status_code=204)
def logout(response: Response, db: Db, session: Annotated[str | None, Cookie()] = None) -> None:
    auth.end_session(db, session, response)
    db.commit()


def _google_redirect_uri(request: Request) -> str:
    scheme = "https" if settings.cookie_secure else request.url.scheme
    base = settings.public_url or f"{scheme}://{request.headers['host']}"
    return f"{base}/api/auth/google/callback"


@app.get("/api/auth/google/start")
def google_start(request: Request, db: Db, link: bool = False, session: Annotated[str | None, Cookie()] = None) -> Response:
    if not google.enabled():
        return RedirectResponse("/?google=off", 303)
    user_id = current_user(db, session).id if link else None
    address, cookie = google.begin(_google_redirect_uri(request), user_id)
    response = RedirectResponse(address, 303)
    response.set_cookie(
        google.COOKIE, cookie, max_age=google.MAX_AGE, httponly=True,
        samesite="lax", secure=settings.cookie_secure, path="/api/auth/google",
    )  # fmt: skip
    return response


@app.get("/api/auth/google/callback")
async def google_callback(
    request: Request, code: str = "", state: str = "", error: str = "",
    google_flow: Annotated[str | None, Cookie()] = None, session: Annotated[str | None, Cookie()] = None,
) -> Response:  # fmt: skip
    def back(result: str = "", page: str = "") -> Response:
        response = RedirectResponse(f"/?google={result}{page}" if result else f"/{page}", 303)
        response.delete_cookie(google.COOKIE, path="/api/auth/google")
        return response

    if error or not code:
        return back("cancelled")
    try:
        flow = google.open_flow(google_flow, state)
        person = await google.finish(code, flow)
    except google.GoogleError as exc:
        logging.warning("Google sign-in failed: %s", exc)
        return back("failed")

    def sign_in() -> Response:
        with SessionLocal() as db:
            known = db.get(GoogleAccount, person.subject)
            if flow["link"] is not None:
                try:
                    user = current_user(db, session)
                except HTTPException:
                    return back("failed")
                if user.id != flow["link"]:
                    return back("failed")
                if known and known.user_id != user.id:
                    return back("taken", "#/account")
                db.execute(delete(GoogleAccount).where(GoogleAccount.user_id == user.id))
                db.add(GoogleAccount(subject=person.subject, user_id=user.id, email=person.email))
                db.commit()
                return back("connected", "#/account")
            if known:
                user = db.get(User, known.user_id)
            else:
                # Never join an existing password account by email alone: its email was not
                # verified, so somebody else could have made it to wait for this person.
                if db.scalar(select(User).where(User.email == person.email)):
                    return back("exists")
                if not settings.allow_signup:
                    return back("closed")
                user = User(email=person.email, password_hash=auth.NO_PASSWORD)
                db.add(user)
                db.flush()
                db.add(GoogleAccount(subject=person.subject, user_id=user.id, email=person.email))
            response = back()
            auth.start_session(db, user, response)
            db.commit()
            return response

    try:
        return await run_in_threadpool(sign_in)
    except IntegrityError:  # two sign-ins for one new account at the same moment
        return back("failed")


@app.delete("/api/me/google", status_code=204)
def disconnect_google(user: Me, db: Db) -> None:
    if user.password_hash == auth.NO_PASSWORD:
        raise HTTPException(409, "Google is the only way into this account, so it can't be disconnected.")
    db.execute(delete(GoogleAccount).where(GoogleAccount.user_id == user.id))
    db.commit()


@app.get("/api/me")
def me(user: Me, db: Db) -> dict:
    totals = db.execute(
        select(func.sum(Usage.calls), func.sum(Usage.input_tokens), func.sum(Usage.output_tokens)).where(
            Usage.user_id == user.id
        )
    ).one()
    return {
        "email": user.email,
        "has_password": user.password_hash != auth.NO_PASSWORD,
        "google": db.scalar(select(GoogleAccount.email).where(GoogleAccount.user_id == user.id)),
        "google_enabled": google.enabled(),
        "documents": db.scalar(select(func.count()).where(Document.user_id == user.id)),
        "ai": ai.describe(db, user.id),
        "max_file_mb": settings.max_file_mb,
        "retention_days": settings.retention_days,
        "calls_today": library.calls_today(db, user.id),
        "calls_limit": settings.ai_daily_calls,
        "calls_total": totals[0] or 0,
        "tokens_total": (totals[1] or 0) + (totals[2] or 0),
        "types": TYPE_LABELS,
        "samples": sorted(p.name for p in SAMPLES.glob("*.*")) if SAMPLES.is_dir() else [],
    }


@app.post("/api/me/password", status_code=204)
def change_password(body: PasswordChange, user: Me, response: Response, db: Db) -> None:
    key = f"password:{user.id}"
    auth.login_by_account.check(key)
    if not auth.verify_password(body.current[:200], user.password_hash):
        auth.login_by_account.hit(key)
        raise HTTPException(403, "Your current password is not right.")
    auth.check_new_password(body.new, user.email)
    user.password_hash = auth.hash_password(body.new)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))  # sign out everywhere else
    auth.start_session(db, user, response)
    db.commit()


class AiSettings(BaseModel):
    provider: Literal["openai", "gemini"]
    model: str | None = None
    key: str | None = None


@app.put("/api/me/ai")
async def set_ai(body: AiSettings, user: Me) -> dict:
    provider, key = PROVIDERS[body.provider], (body.key or "").strip()
    if body.model and body.model not in models_for(provider):
        raise HTTPException(422, "Choose one of the listed models.")
    if key:
        if len(key) > 400 or not key.isascii() or any(c.isspace() for c in key):
            raise HTTPException(422, "That doesn't look like an API key. Copy it again, without spaces.")
        auth.keys_by_user.check(str(user.id))
        auth.keys_by_user.hit(str(user.id))
        try:
            await ai.check_key(provider, key)
        except BadKey as exc:
            raise HTTPException(422, str(exc)) from exc

    def save() -> dict:
        with session_scope() as db:
            ai.save(db, user.id, provider, body.model, key)
            db.flush()
            return ai.describe(db, user.id)

    return await run_in_threadpool(save)


@app.delete("/api/me/ai/{provider}/key")
def forget_key(provider: Literal["openai", "gemini"], user: Me, db: Db) -> dict:
    ai.forget_key(db, user.id, PROVIDERS[provider])
    db.commit()
    return ai.describe(db, user.id)


@app.post("/api/me/delete", status_code=204)
def delete_account(body: Confirmation, user: Me, response: Response, db: Db) -> None:
    key = f"password:{user.id}"
    auth.login_by_account.check(key)
    if user.password_hash == auth.NO_PASSWORD:
        if body.confirm.strip().lower() != user.email:
            raise HTTPException(403, "That is not this account's email address.")
    elif not auth.verify_password(body.confirm[:200], user.password_hash):
        auth.login_by_account.hit(key)
        raise HTTPException(403, "That password is not right.")
    ids = list(db.scalars(select(Document.id).where(Document.user_id == user.id)))
    db.delete(user)
    db.commit()
    for document_id in ids:
        storage.delete(document_id)
    response.delete_cookie(auth.COOKIE, path="/")


# --- Documents -------------------------------------------------------------------


class DocumentUpdate(BaseModel):
    fields: dict[str, str | None] = {}
    reviewed: bool | None = None


class Reprocess(BaseModel):
    doc_type: RequestedType = "auto"
    use_ai: bool = True


class QuestionBody(BaseModel):
    question: str


def _own(db: Session, user: User, document_id: str) -> Document:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.user_id == user.id))
    if not doc:  # also the answer for someone else's document
        raise HTTPException(404, "This document no longer exists.")
    return doc


def _state(doc: Document) -> str:
    if doc.status == "done":
        return "reviewed" if doc.reviewed else "check" if doc.needs_review else "ready"
    return "failed" if doc.status == "failed" else "working"


def _row(doc: Document) -> dict:
    return {
        "id": doc.id, "filename": doc.filename, "state": _state(doc), "doc_type": doc.doc_type,
        "headline": doc.headline, "created_at": doc.created_at.isoformat() + "Z", "error": doc.error, "run": doc.run,
    }  # fmt: skip


def _detail(db: Session, doc: Document) -> dict:
    out = _row(doc) | {"use_ai": doc.use_ai, "result": None}
    if doc.status == "done" and doc.result:
        questions = db.scalars(select(Question).where(Question.document_id == doc.id).order_by(Question.id))
        out["result"] = doc.result | {
            "fields": [f.model_dump() for f in library.effective_fields(doc)],
            "checks": library.current_checks(doc),
            "questions": [{"question": q.question, "answer": q.answer, "quotes": q.quotes} for q in questions],
        }
    return out


@app.post("/api/documents", status_code=202)
async def upload(
    user: Me,
    file: Annotated[UploadFile, File()],
    use_ai: Annotated[bool, Form()] = True,
) -> dict:
    limit = settings.max_file_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if not data:
        raise HTTPException(400, "This file is empty.")
    if len(data) > limit:
        raise HTTPException(413, f"This file is over the {settings.max_file_mb} MB limit.")
    name = Path((file.filename or "document").replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable())[-255:] or "document"
    digest = hashlib.sha256(data).hexdigest()

    def store() -> tuple[dict, bool]:
        with session_scope() as db:
            same = select(Document).where(Document.user_id == user.id, Document.sha256 == digest)
            if existing := db.scalar(same):
                return _row(existing) | {"duplicate": True}, False
            count = db.scalar(select(func.count()).where(Document.user_id == user.id))
            if count >= settings.max_documents:
                raise HTTPException(409, f"You have reached the limit of {settings.max_documents} documents.")
            doc = Document(user_id=user.id, filename=name, sha256=digest, size=len(data), use_ai=use_ai, corrections={})
            db.add(doc)
            db.flush()
            storage.save_original(doc.id, data)
            return _row(doc) | {"duplicate": False}, True

    try:
        row, is_new = await run_in_threadpool(store)
    except IntegrityError as exc:  # the same file sent twice at the same moment
        raise HTTPException(409, "This file is already being added.") from exc
    if is_new:
        worker.add(row["id"])
    return row


def _filtered(user: User, q: str, doc_type: str, state: str):
    query = select(Document).where(Document.user_id == user.id)
    for term in q.lower().split()[:8]:
        query = query.where(Document.search_text.contains(term, autoescape=True))
    if doc_type:
        query = query.where(Document.doc_type == doc_type)
    if state == "check":
        query = query.where(Document.status == "done", Document.needs_review, ~Document.reviewed)
    elif state == "reviewed":
        query = query.where(Document.status == "done", Document.reviewed)
    return query


@app.get("/api/documents")
def list_documents(
    user: Me, db: Db, q: str = "", doc_type: str = "", state: Literal["", "check", "reviewed"] = "",
    page: Annotated[int, Query(ge=1)] = 1,
) -> dict:  # fmt: skip
    query = _filtered(user, q, doc_type, state)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    light = query.options(defer(Document.result), defer(Document.search_text))
    rows = db.scalars(light.order_by(Document.created_at.desc()).limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE))
    to_check = db.scalar(select(func.count()).select_from(_filtered(user, "", "", "check").subquery()))
    everything = db.scalar(select(func.count()).where(Document.user_id == user.id))
    return {
        "items": [_row(d) for d in rows], "total": total, "page": page, "page_size": PAGE_SIZE,
        "to_check": to_check, "everything": everything,
    }  # fmt: skip


def _cell(value: str | None) -> str:
    """Stop spreadsheets from running text in a document as a formula."""
    value = value or ""
    number = value.lstrip("-").replace(".", "", 1).isdigit()
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") and not number else value


@app.get("/api/export.csv")
def export_csv(
    user: Me, db: Db, q: str = "", doc_type: str = "", state: Literal["", "check", "reviewed"] = ""
) -> Response:
    """One row per document, using the same filters as the list."""
    docs = list(db.scalars(_filtered(user, q, doc_type, state).where(Document.status == "done").order_by(Document.created_at)))
    present = {d.doc_type for d in docs}
    columns = {s.key: s.label for kind, specs in FIELDS.items() if kind in present for s in specs}
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["File", "Type", "Reviewed", *columns.values(), "Summary"])
    for doc in docs:
        values = {f.key: f.value for f in library.effective_fields(doc)}
        cells = [doc.filename, TYPE_LABELS[doc.doc_type], "Yes" if doc.reviewed else "No"]
        cells += [values.get(k) for k in columns] + [doc.result["summary"]]
        writer.writerow([_cell(c) for c in cells])
    return Response(
        "\ufeff" + out.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="documents.csv"'},
    )  # fmt: skip


@app.get("/api/documents/{document_id}")
def get_document(document_id: str, user: Me, db: Db) -> dict:
    return _detail(db, _own(db, user, document_id))


@app.patch("/api/documents/{document_id}")
def update_document(document_id: str, body: DocumentUpdate, user: Me, db: Db) -> dict:
    doc = _own(db, user, document_id)
    if doc.status != "done":
        raise HTTPException(409, "Wait until this document has been read.")
    if body.fields:
        try:
            library.apply_corrections(doc, body.fields)
        except library.CorrectionError as exc:
            raise HTTPException(422, str(exc)) from exc
    if body.reviewed is not None:
        doc.reviewed = body.reviewed
    db.commit()
    return _detail(db, doc)


@app.post("/api/documents/{document_id}/reprocess", status_code=202)
async def reprocess(document_id: str, body: Reprocess, user: Me) -> dict:
    def reset() -> dict:
        with session_scope() as db:
            doc = _own(db, user, document_id)
            doc.status, doc.error, doc.reviewed = "queued", "", False
            doc.requested_type, doc.use_ai, doc.run = body.doc_type, body.use_ai, doc.run + 1
            db.flush()
            return _detail(db, doc)

    out = await run_in_threadpool(reset)
    worker.add(document_id)
    return out


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(document_id: str, user: Me, db: Db) -> None:
    library.remove(db, _own(db, user, document_id))


@app.get("/api/documents/{document_id}/original")
def original(document_id: str, user: Me, db: Db) -> FileResponse:
    doc = _own(db, user, document_id)
    # Always a download, never shown inline: the file came from outside.
    return FileResponse(storage.original_path(doc.id), filename=doc.filename, media_type="application/octet-stream")


@app.get("/api/documents/{document_id}/pages/{number}")
def page_image(document_id: str, number: int, user: Me, db: Db) -> FileResponse:
    path = storage.preview_path(_own(db, user, document_id).id, number)
    if not path.is_file():
        raise HTTPException(404, "This page has no preview.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.post("/api/documents/{document_id}/questions", status_code=201)
async def ask(document_id: str, body: QuestionBody, user: Me) -> dict:
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "Type a question first.")
    if len(question) > 500:
        raise HTTPException(422, "Keep the question under 500 characters.")
    auth.questions_by_user.check(str(user.id))
    auth.questions_by_user.hit(str(user.id))

    def load():
        with SessionLocal() as db:
            doc = _own(db, user, document_id)
            llm = ai.for_user(db, user.id)
            if not llm.available:
                raise HTTPException(409, "Questions need an AI key. Add one on your Account page.")
            if doc.status != "done":
                raise HTTPException(409, "Wait until this document has been read.")
            if not doc.use_ai:
                raise HTTPException(409, "This document is kept off AI services.")
            if not llm.may_read(doc.doc_type):
                raise HTTPException(409, f"ID cards are not sent to {llm.provider.label}.")
            if not llm.own_key and not library.allowance_left(db, user.id):
                raise HTTPException(429, "Today's AI limit is used up. Try again tomorrow.")
            recent = db.scalars(
                select(Question).where(Question.document_id == doc.id).order_by(Question.id.desc()).limit(4)
            )
            return doc, llm, [(q.question, q.answer) for q in recent][::-1]

    doc, llm, earlier = await run_in_threadpool(load)
    # Mask the number as first read and as corrected.
    fields = [*library.effective_fields(doc), *(FieldResult(**f) for f in doc.result["fields"])]
    numbers = {f.raw for f in fields if f.key == "id_number" and f.raw}

    def mask(value: str) -> str:
        value = safe_for_ai(value, doc.doc_type, doc.result["type_confidence"], None)
        for number in numbers:
            value = redact_ids(value, number)
        return value

    used = Meter()
    meter.set(used)
    failure = answer = None
    try:
        answer = await llm.ask(mask(doc.result["text"]), mask(question), [(mask(q), mask(a)) for q, a in earlier])
    except LLMError as exc:
        failure = str(exc)

    def save() -> None:
        with session_scope() as db:
            library.record_usage(db, user.id, used.calls, used.input_tokens, used.output_tokens)
            if answer and db.get(Document, document_id):
                db.add(Question(document_id=document_id, question=question, answer=answer.answer, quotes=answer.quotes))

    await run_in_threadpool(save)
    if failure:
        raise HTTPException(502, failure)
    return {"question": question, "answer": answer.answer, "quotes": answer.quotes}


# --- Pages -----------------------------------------------------------------------


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


if SAMPLES.is_dir():
    app.mount("/samples", StaticFiles(directory=SAMPLES), name="samples")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
