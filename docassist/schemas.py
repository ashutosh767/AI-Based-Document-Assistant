"""Document types, their fields, and the API response models."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

Kind = Literal["text", "date", "money", "id"]
DocType = Literal["invoice", "id_card", "academic_record", "academic_paper", "other"]


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    kind: Kind = "text"
    hint: str = ""
    # Private fields are read locally only and are never requested from an AI service.
    private: bool = False


AI_LABELS = {"openai": "OpenAI", "gemini": "Gemini"}

TYPE_LABELS: dict[str, str] = {
    "invoice": "Invoice",
    "id_card": "ID card",
    "academic_record": "Academic record",
    "academic_paper": "Research paper",
    "other": "Other document",
}

FIELDS: dict[str, list[FieldSpec]] = {
    "invoice": [
        FieldSpec("vendor_name", "Vendor", hint="Business that issued the invoice"),
        FieldSpec("customer_name", "Billed to", hint="Person or business being billed"),
        FieldSpec("invoice_number", "Invoice number", "id"),
        FieldSpec("invoice_date", "Invoice date", "date"),
        FieldSpec("due_date", "Due date", "date"),
        FieldSpec("tax_id", "Tax ID", "id", "Vendor's VAT, GSTIN, EIN or similar"),
        FieldSpec("subtotal", "Subtotal", "money", "Amount before tax"),
        FieldSpec("tax", "Tax", "money", "Tax amount, not the rate"),
        FieldSpec("total", "Total", "money", "Invoice total including tax"),
        FieldSpec("currency", "Currency", hint="ISO 4217 code, e.g. USD"),
    ],
    "id_card": [
        FieldSpec("full_name", "Full name"),
        FieldSpec("id_number", "ID number", "id", private=True),
        FieldSpec("date_of_birth", "Date of birth", "date"),
        FieldSpec("sex", "Sex"),
        FieldSpec("nationality", "Nationality"),
        FieldSpec("issue_date", "Issued", "date"),
        FieldSpec("expiry_date", "Expires", "date"),
        FieldSpec("issuing_authority", "Issuing authority"),
    ],
    "academic_record": [
        FieldSpec("student_name", "Student"),
        FieldSpec("student_id", "Student ID", "id"),
        FieldSpec("institution", "Institution"),
        FieldSpec("program", "Program", hint="Degree or programme of study"),
        FieldSpec("grade", "GPA / grade", hint="Overall result, e.g. 8.7/10 or First Class"),
        FieldSpec("date_issued", "Date issued", "date"),
    ],
    "academic_paper": [
        FieldSpec("title", "Title"),
        FieldSpec("authors", "Authors"),
        FieldSpec("institution", "Institution"),
        FieldSpec("publication_date", "Published", "date", hint="Publication date or year"),
        FieldSpec("doi", "DOI", "id"),
        FieldSpec("keywords", "Keywords"),
    ],
    "other": [],
}


class Box(BaseModel):
    """Position on the page, as fractions of page width and height."""

    page: int
    x: float
    y: float
    w: float
    h: float


class FieldResult(BaseModel):
    key: str
    label: str
    kind: Kind
    raw: str | None = None  # exactly as printed
    value: str | None = None  # normalised: ISO dates, plain decimals
    source: Literal["rules", "openai", "gemini", "user"] | None = None
    confidence: float = 0.0
    needs_review: bool = False
    box: Box | None = None


class Check(BaseModel):
    level: Literal["ok", "warning"]
    message: str


class PagePreview(BaseModel):
    number: int
    image: bytes = Field(default=b"", exclude=True, repr=False)  # JPEG, stored as a file
    width: int
    height: int


class Timings(BaseModel):
    ocr_ms: int = 0
    rules_ms: int = 0
    ai_ms: int = 0
    total_ms: int = 0


class DocumentResult(BaseModel):
    filename: str
    doc_type: DocType
    doc_type_label: str
    type_confidence: float
    type_source: Literal["rules", "openai", "gemini", "user"]
    summary: str
    key_points: list[str] = []
    summary_source: Literal["openai", "gemini", "rules"]
    fields: list[FieldResult]
    checks: list[Check]  # about the values; re-run after a correction
    notices: list[Check] = []  # about the processing itself
    page_count: int
    text_source: Literal["ocr", "pdf_text", "mixed"]
    ocr_confidence: float | None
    ai_calls: int
    timings: Timings
    text: str
    pages: list[PagePreview]
