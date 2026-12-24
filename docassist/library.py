"""What happens to a stored document: results, corrections, search text, removal."""
from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import storage
from .config import settings
from .db import Document, Usage, now
from .normalize import normalize
from .pipeline import run_checks
from .schemas import FIELDS, FieldResult

_HEADLINES = {
    "invoice": ("vendor_name", "total"),
    "id_card": ("full_name",),
    "academic_record": ("student_name", "institution"),
    "academic_paper": ("title",),
}


class CorrectionError(ValueError):
    pass


def effective_fields(document: Document) -> list[FieldResult]:
    """Extracted fields with the person's corrections laid over them."""
    fields = [FieldResult(**f) for f in (document.result or {}).get("fields", [])]
    for field in fields:
        if field.key not in document.corrections:
            continue
        text = document.corrections[field.key]
        field.source, field.confidence, field.needs_review = "user", 1.0, False
        field.raw = text or None
        field.value = (normalize(field.kind, text, settings.date_order) or text) if text else None
    return fields


def apply_corrections(document: Document, changes: dict[str, str | None]) -> None:
    """A string replaces a value, an empty string clears it, and null undoes the correction."""
    specs = {s.key: s for s in FIELDS.get(document.doc_type or "other", [])}
    merged = dict(document.corrections)
    for key, text in changes.items():
        if key not in specs:
            raise CorrectionError("This document has no such field.")
        if text is None:
            merged.pop(key, None)
            continue
        text = text.strip()
        if len(text) > 1000:
            raise CorrectionError(f"{specs[key].label} is too long.")
        year_only = key == "publication_date" and text.isdigit() and len(text) == 4
        if text and not year_only and normalize(specs[key].kind, text, settings.date_order) is None:
            example = "a date such as 18 Nov 2026" if specs[key].kind == "date" else "an amount such as 1,250.00"
            raise CorrectionError(f"Enter {example}.")
        merged[key] = text
    document.corrections = merged
    refresh(document)


def refresh(document: Document) -> None:
    """Recompute everything derived from the result and corrections."""
    result = document.result or {}
    fields = effective_fields(document)
    values = {f.key: f.raw for f in fields if f.raw}
    checks = run_checks(document.doc_type or "other", fields)
    document.needs_review = (
        any(f.needs_review for f in fields)
        or any(c.level == "warning" for c in checks)
        or any(n["level"] == "warning" for n in result.get("notices", []))
    )
    picked = [values[k] for k in _HEADLINES.get(document.doc_type or "", ()) if k in values]
    document.headline = ", ".join(picked)[:300]
    document.search_text = "\n".join(
        [document.filename, *values.values(), result.get("summary", ""), result.get("text", "")]
    ).lower()


def current_checks(document: Document) -> list[dict]:
    checks = [c.model_dump() for c in run_checks(document.doc_type or "other", effective_fields(document))]
    return (document.result or {}).get("notices", []) + checks


def remove(db: Session, document: Document) -> None:
    document_id = document.id
    db.delete(document)
    db.commit()
    storage.delete(document_id)


# --- AI allowance ---------------------------------------------------------


def calls_today(db: Session, user_id: int) -> int:
    row = db.get(Usage, (user_id, now().date().isoformat()))
    return row.calls if row else 0


def allowance_left(db: Session, user_id: int) -> bool:
    return calls_today(db, user_id) < settings.ai_daily_calls


def record_usage(db: Session, user_id: int, calls: int, input_tokens: int, output_tokens: int) -> None:
    """Added up inside the database, so parallel work does not lose counts."""
    if not calls:
        return
    day = now().date().isoformat()
    add = (
        update(Usage)
        .where(Usage.user_id == user_id, Usage.day == day)
        .values(
            calls=Usage.calls + calls,
            input_tokens=Usage.input_tokens + input_tokens,
            output_tokens=Usage.output_tokens + output_tokens,
        )
    )
    if db.execute(add).rowcount:
        return
    try:
        with db.begin_nested():
            db.add(Usage(user_id=user_id, day=day, calls=calls, input_tokens=input_tokens, output_tokens=output_tokens))
    except IntegrityError:  # another request created today's row first
        db.execute(add)
