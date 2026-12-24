import asyncio
import io
import json

import pytest
from PIL import Image

from docassist.config import settings
from docassist.llm import LLM, redact_ids, split_text
from docassist.ocr import DocumentError
from docassist.pipeline import process_document
from docassist.rules import locate

needs_tesseract = pytest.mark.skipif(not settings.tesseract_cmd, reason="Tesseract is not installed")
OFFLINE = LLM()  # always used with use_ai=False


def run(coro):
    return asyncio.run(coro)


def by_key(result):
    return {f.key: f for f in result.fields}


@needs_tesseract
@pytest.mark.parametrize("name,kind,expected", [
    ("invoice.png", "invoice", {"invoice_number": "NPS-2026-0418", "due_date": "2026-12-18", "total": "600.00", "currency": "GBP"}),
    ("id_card.png", "id_card", {"full_name": "ELENA MARIS VALEHART", "date_of_birth": "1994-03-14", "expiry_date": "2033-06-01"}),
    ("transcript.pdf", "academic_record", {"student_id": "WIT-2022-1187", "grade": "3.82 / 4.00"}),
    ("research_paper.pdf", "academic_paper", {"doi": "10.5555/jads.2025.0147", "publication_date": "2025"}),
])  # fmt: skip
def test_samples(samples, name, kind, expected):
    result = run(process_document((samples / name).read_bytes(), name, OFFLINE, use_ai=False))
    assert result.doc_type == kind
    fields = by_key(result)
    assert {k: fields[k].value for k in expected} == expected
    assert all(0 <= f.box.x <= 1 and 0 <= f.box.y <= 1 for f in result.fields if f.box)
    assert result.ai_calls == 0 and result.summary


@needs_tesseract
@pytest.mark.parametrize("angle", [90, 180, 270])
def test_turned_scan_is_corrected(samples, angle):
    buffer = io.BytesIO()
    Image.open(samples / "invoice.png").convert("RGB").rotate(angle, expand=True).save(buffer, "JPEG", quality=90)
    result = run(process_document(buffer.getvalue(), "turned.jpg", OFFLINE, use_ai=False))
    assert by_key(result)["total"].value == "600.00"
    assert result.pages[0].height > result.pages[0].width  # the preview is upright too


@needs_tesseract
@pytest.mark.parametrize("name", ["invoice.png", "id_card.png"])
@pytest.mark.parametrize("tilt", [-4, 2, 5])
def test_tilted_photo_never_gives_wrong_values(samples, name, tilt):
    original = (samples / name).read_bytes()
    truth = by_key(run(process_document(original, name, OFFLINE, use_ai=False)))
    buffer = io.BytesIO()
    Image.open(samples / name).convert("RGB").rotate(tilt, expand=True, fillcolor="white").save(buffer, "PNG")
    got = by_key(run(process_document(buffer.getvalue(), "tilted.png", OFFLINE, use_ai=False)))
    wrong = {k: f.value for k, f in got.items() if f.value and f.value != truth[k].value}
    assert not wrong
    assert sum(bool(f.value) for f in got.values()) >= len(truth) - 1


@needs_tesseract
def test_openai_is_asked_only_for_gaps(samples, fake):
    fake.fields = {"vendor_name": "Northwind Paper Supply Ltd"}
    result = run(process_document((samples / "invoice.png").read_bytes(), "i.png", fake.llm()))
    asked = [r["text"]["format"]["schema"]["properties"] for r in fake.requests]
    assert {"vendor_name"} in [set(a) for a in asked]
    assert len(fake.requests) == result.ai_calls == 2
    vendor = by_key(result)["vendor_name"]
    assert vendor.source == "openai" and not vendor.needs_review and vendor.box
    assert result.summary_source == "openai"
    assert all(r["store"] is False for r in fake.requests)


@needs_tesseract
def test_value_missing_from_the_page_is_flagged(samples, fake):
    fake.fields = {"vendor_name": "Invented Company"}
    result = run(process_document((samples / "invoice.png").read_bytes(), "i.png", fake.llm()))
    assert by_key(result)["vendor_name"].needs_review
    assert any("not found in the page text" in c.message for c in result.checks)


@needs_tesseract
def test_id_number_never_reaches_openai(samples, fake):
    result = run(process_document((samples / "id_card.png").read_bytes(), "id.png", fake.llm()))
    sent = json.dumps(fake.requests)
    assert by_key(result)["id_number"].raw == "ARD-7741-0926"
    assert "7741" not in sent and "id_number" not in sent
    assert "14 MAR 1994" in sent  # dates survive masking


@pytest.mark.parametrize("status,phrase", [(401, "rejected the API key"), (429, "rate limit"), (500, "HTTP 500")])
def test_openai_failure_falls_back_to_rules(samples, fake, status, phrase):
    fake.fail_status = status
    result = run(process_document((samples / "research_paper.pdf").read_bytes(), "p.pdf", fake.llm()))
    assert by_key(result)["doi"].value and result.summary_source == "rules"
    messages = " ".join(c.message for c in result.notices)
    assert phrase in messages and "secret detail" not in messages


def test_calls_for_one_document_overlap(samples, fake):
    fake.delay = 0.1
    run(process_document((samples / "research_paper.pdf").read_bytes(), "p.pdf", fake.llm()))
    assert fake.peak == 2


def test_long_documents_are_summarised_in_parallel(fake):
    fake.delay = 0.05
    text = "A line of text.\n" * 3000
    _, calls = run(fake.llm().summarize("other", text))
    assert calls == len(split_text(text)) + 1 and fake.peak == calls - 1
    assert "".join(split_text(text)) == text


@pytest.mark.parametrize("secret", ["1234 5678 9012", "ABCDE1234F", "123-45-6789", "X1234567", "P<UTOERIKSSON<<ANNA<MARIA<<<"])
def test_redaction(secret):
    out = redact_ids(f"Number {secret} born 14-03-1994 issued 2020-01-02")
    assert secret not in out
    assert "14-03-1994" in out and "2020-01-02" in out


def test_locate_requires_the_value_to_be_present(make_page):
    page = make_page([[(50, "Total due 44.00")]])
    assert locate("44.00", [page]) and locate("99.00", [page]) is None


@pytest.mark.parametrize("data", [b"not a document", b"%PDF-1.4 broken"])
def test_unreadable_files_are_reported(data):
    with pytest.raises(DocumentError):
        run(process_document(data, "x.pdf", OFFLINE, use_ai=False))


@needs_tesseract
def test_blank_page_is_reported():
    buffer = io.BytesIO()
    Image.new("RGB", (800, 1000), "white").save(buffer, "PNG")
    with pytest.raises(DocumentError, match="No readable text"):
        run(process_document(buffer.getvalue(), "blank.png", OFFLINE, use_ai=False))
