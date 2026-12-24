"""The document pipeline: read -> classify -> rules -> AI for the gaps -> checks."""
from __future__ import annotations

import asyncio
import re
import statistics
import time
from datetime import date
from decimal import Decimal

from .config import settings
from .llm import LLM, LLMError, Summary, redact_ids
from .normalize import find_date, normalize
from .ocr import DocumentError, Page, Word, preview_jpeg, read_document
from .rules import SETTLED, Candidate, classify, extract, locate
from .schemas import AI_LABELS, FIELDS, TYPE_LABELS, Box, Check, DocumentResult, FieldResult, PagePreview, Timings


def _ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


def _box(page: Page | None, words: list[Word] | None) -> Box | None:
    if not page or not words or not page.width or not page.height:
        return None
    x0, y0 = min(w.x0 for w in words), min(w.y0 for w in words)
    x1, y1 = max(w.x1 for w in words), max(w.y1 for w in words)
    return Box(
        page=page.number, x=x0 / page.width, y=y0 / page.height,
        w=(x1 - x0) / page.width, h=(y1 - y0) / page.height,
    )  # fmt: skip


def _page_text(doc_type: str, pages: list[Page]) -> str:
    # Forms need rows kept together; prose needs natural reading order.
    prose = doc_type in ("academic_paper", "other")
    return "\n\n".join(p.reading_text if prose else p.layout_text for p in pages)


def safe_for_ai(text: str, doc_type: str, type_confidence: float, id_number: str | None) -> str:
    """Mask ID numbers. If the type is unclear it might be an ID, so mask then too."""
    if doc_type in ("id_card", "other") or type_confidence < 0.6 or id_number:
        text = redact_ids(text, id_number)
    return text


def _build_fields(doc_type: str, pages: list[Page], ruled: dict[str, Candidate], ai: dict[str, str], ai_name: str = "openai") -> list[FieldResult]:
    out = []
    for spec in FIELDS[doc_type]:
        field = FieldResult(key=spec.key, label=spec.label, kind=spec.kind)
        rule = ruled.get(spec.key)
        ai_raw = ai.get(spec.key)
        if ai_raw and spec.kind in ("date", "money") and normalize(spec.kind, ai_raw, settings.date_order) is None:
            # Papers often give only a year, which is still worth showing.
            if not (spec.key == "publication_date" and re.search(r"\d{4}", ai_raw)):
                ai_raw = None

        if ai_raw and not (rule and rule.confidence >= SETTLED):
            place = locate(ai_raw, pages)
            derived = spec.key == "currency"  # a code inferred from a symbol
            field.raw, field.source = ai_raw, ai_name
            field.confidence = 0.9 if place or derived else 0.4
            field.box = _box(*place) if place else None
        elif rule:
            field.raw, field.source, field.confidence = rule.raw, "rules", rule.confidence
            field.box = _box(rule.page, rule.words)
        if field.raw:
            field.value = normalize(spec.kind, field.raw, settings.date_order) or field.raw
            field.needs_review = field.confidence < SETTLED
        out.append(field)
    return out


def run_checks(doc_type: str, fields: list[FieldResult], today: date | None = None) -> list[Check]:
    checks: list[Check] = []
    values = {f.key: f.value for f in fields if f.value}

    def add(ok: bool, good: str, bad: str) -> None:
        checks.append(Check(level="ok" if ok else "warning", message=good if ok else bad))

    def day(key: str) -> date | None:
        try:
            return date.fromisoformat(values.get(key, ""))
        except ValueError:
            return None

    if doc_type == "invoice":
        if all(k in values for k in ("subtotal", "tax", "total")):
            expected = Decimal(values["subtotal"]) + Decimal(values["tax"])
            total = Decimal(values["total"])
            add(
                abs(expected - total) <= Decimal("0.02"),
                "Subtotal plus tax matches the total.",
                f"Subtotal plus tax is {expected:.2f}, but the total reads {total:.2f}. "
                "A discount, shipping charge or misread digit could explain it.",
            )
        issued, due = day("invoice_date"), day("due_date")
        if issued and due and due < issued:
            add(False, "", "The due date is before the invoice date.")
    if doc_type == "id_card":
        born, issued, expires = day("date_of_birth"), day("issue_date"), day("expiry_date")
        if expires:
            add(expires >= (today or date.today()), "The ID has not expired.", f"This ID expired on {expires.isoformat()}.")
        if born and issued and issued < born:
            add(False, "", "The issue date is before the date of birth.")

    for f in fields:
        if f.kind == "date" and f.raw and (found := find_date(f.raw, settings.date_order)) and found[2]:
            order = "day/month" if settings.date_order == "DMY" else "month/day"
            checks.append(Check(level="warning", message=f"{f.label} ({f.raw}) is ambiguous; it was read as {order}."))
        if f.source in AI_LABELS and f.confidence < 0.5:
            checks.append(Check(level="warning", message=f"{f.label} came from {AI_LABELS[f.source]} but was not found in the page text."))
    return checks


def _basic_summary(doc_type: str, fields: list[FieldResult], pages: list[Page]) -> str:
    """Used when AI is off or unavailable. ID numbers are deliberately left out."""
    v = {f.key: f.raw for f in fields if f.raw}

    def join(*parts: str | None) -> str:
        return " ".join(p for p in parts if p)

    if doc_type == "invoice" and v:
        return join(
            join("Invoice", v.get("invoice_number"), f"from {v['vendor_name']}" if "vendor_name" in v else None,
                 f"to {v['customer_name']}" if "customer_name" in v else None,
                 f"for {v['total']}" if "total" in v else None) + ".",
            f"Dated {v['invoice_date']}." if "invoice_date" in v else None,
            f"Payment is due {v['due_date']}." if "due_date" in v else None,
        )  # fmt: skip
    if doc_type == "id_card" and v:
        return join(
            join("Identity document", f"for {v['full_name']}" if "full_name" in v else None,
                 f"issued by {v['issuing_authority']}" if "issuing_authority" in v else None) + ".",
            f"Valid until {v['expiry_date']}." if "expiry_date" in v else None,
        )  # fmt: skip
    if doc_type == "academic_record" and v:
        return join(
            join("Academic record", f"for {v['student_name']}" if "student_name" in v else None,
                 f"from {v['institution']}" if "institution" in v else None) + ".",
            f"Program: {v['program']}." if "program" in v else None,
            f"Overall result: {v['grade']}." if "grade" in v else None,
        )  # fmt: skip
    text = "\n".join(p.reading_text for p in pages[:2])
    if doc_type == "academic_paper":
        m = re.search(r"^\W*abstract\W*(.+)", text, re.I | re.M | re.S)
        text = m[1] if m else text
    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    return " ".join(sentences[:3])[:600]


async def process_document(
    data: bytes, filename: str, llm: LLM, doc_type: str = "auto", use_ai: bool = True
) -> DocumentResult:
    started = time.perf_counter()
    timings = Timings()
    notices: list[Check] = []

    pages = await read_document(data)
    timings.ocr_ms = _ms(started)
    if not any(p.words for p in pages):
        raise DocumentError("No readable text was found. Try a sharper or higher-resolution scan.")

    mark = time.perf_counter()
    layout = "\n".join(p.layout_text for p in pages)
    if doc_type == "auto":
        kind, type_conf = classify(layout)
        type_source = "rules"
    else:
        kind, type_conf, type_source = doc_type, 1.0, "user"
    ruled = await asyncio.to_thread(extract, kind, pages)
    timings.rules_ms = _ms(mark)

    # --- AI, only for what rules could not settle ---
    ai_fields: dict[str, str] = {}
    summary: Summary | None = None
    ai_calls = 0
    if use_ai and llm.available and not llm.may_read(kind):
        notices.append(Check(level="ok", message=f"ID cards are not sent to {llm.provider.label}, so this was read on the server only."))
    elif use_ai and llm.available:
        mark = time.perf_counter()
        errors: list[str] = []
        if type_source == "rules" and type_conf < 0.6:
            ai_calls += 1
            try:
                kind = await llm.classify(redact_ids(layout))
                type_conf, type_source = 0.85, llm.provider.id
                ruled = await asyncio.to_thread(extract, kind, pages)
            except LLMError as exc:
                errors.append(str(exc))

        if not errors and llm.may_read(kind):
            known_id = ruled["id_number"].raw if "id_number" in ruled else None
            text = safe_for_ai(_page_text(kind, pages), kind, type_conf, known_id)
            gaps = [
                s for s in FIELDS[kind]
                if not s.private and not (s.key in ruled and ruled[s.key].confidence >= SETTLED)
            ]  # fmt: skip
            jobs = [llm.summarize(kind, text)]
            if gaps:
                jobs.append(llm.extract(kind, gaps, text))
                ai_calls += 1
            summary_result, *rest = await asyncio.gather(*jobs, return_exceptions=True)
            for result in (summary_result, *rest):
                if isinstance(result, LLMError):
                    errors.append(str(result))
                elif isinstance(result, BaseException):
                    raise result
            if not isinstance(summary_result, BaseException):
                summary, calls = summary_result
                ai_calls += calls
            else:
                ai_calls += 1
            if rest and not isinstance(rest[0], BaseException):
                ai_fields = rest[0]
        for message in dict.fromkeys(errors):
            notices.append(Check(level="warning", message=f"{message} Showing what rules could find instead."))
        timings.ai_ms = _ms(mark)

    fields = _build_fields(kind, pages, ruled, ai_fields, llm.provider.id)
    checks = run_checks(kind, fields)
    if kind == "id_card" and not any(f.key == "id_number" and f.raw for f in fields):
        notices.append(Check(level="warning", message="The ID number could not be read. It is never requested from an AI service."))

    ocr_scores = [p.confidence for p in pages if p.confidence is not None]
    if ocr_scores and statistics.fmean(ocr_scores) < 70:
        notices.append(Check(level="warning", message="The scan is hard to read, so check every field against the page."))

    def previews() -> list[PagePreview]:
        out = []
        for p in pages[: settings.preview_pages]:
            if p.preview:
                image, w, h = preview_jpeg(p.preview)
                out.append(PagePreview(number=p.number, image=image, width=w, height=h))
        return out

    preview_list = await asyncio.to_thread(previews)
    from_ocr = [p.from_ocr for p in pages]
    timings.total_ms = _ms(started)
    return DocumentResult(
        filename=filename,
        doc_type=kind,
        doc_type_label=TYPE_LABELS[kind],
        type_confidence=type_conf,
        type_source=type_source,
        summary=summary.summary if summary else _basic_summary(kind, fields, pages),
        key_points=summary.key_points if summary else [],
        summary_source=llm.provider.id if summary else "rules",
        fields=fields,
        checks=checks,
        notices=notices,
        page_count=len(pages),
        text_source="ocr" if all(from_ocr) else "mixed" if any(from_ocr) else "pdf_text",
        ocr_confidence=round(statistics.fmean(ocr_scores), 1) if ocr_scores else None,
        ai_calls=ai_calls,
        timings=timings,
        text=_page_text(kind, pages),
        pages=preview_list,
    )
