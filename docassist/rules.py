"""Rule-based classification and field extraction.

Rules run first because they take milliseconds and cost nothing. Fields they
settle with high confidence never need an OpenAI call.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .config import settings
from .normalize import MONEY, find_currency, find_date, parse_amount
from .ocr import Cell, Page, Word

# A field at or above this confidence is treated as settled.
SETTLED = 0.75
LABELLED, FALLBACK = 0.97, 0.6


@dataclass
class Candidate:
    raw: str
    confidence: float
    page: Page | None = None
    words: list[Word] | None = None


# --- Classification ----------------------------------------------------------

_SIGNALS: dict[str, list[tuple[str, int]]] = {
    "invoice": [
        (r"\btax invoice\b|\binvoice\b", 4),
        (r"\bbill(?:ed)? to\b|\bsold to\b", 3),
        (r"\b(?:amount|balance|total) due\b|\bgrand total\b", 3),
        (r"\bsub\s?-?total\b", 2),
        (r"\bdue date\b|\bpayment terms\b", 2),
        (r"\bqty\b|\bquantity\b|\bunit price\b", 2),
        (r"\bgstin\b|\bvat\b", 1),
    ],
    "id_card": [
        (r"\bidentity card\b|\bidentification card\b|\bnational id\b|\bid card\b", 5),
        (r"\bdriv(?:er'?s?|ing) licen[cs]e\b|\bpassport\b", 5),
        (r"\baadhaar\b|\bpermanent account number\b|\bincome tax department\b", 5),
        (r"\bdate of birth\b|\bdob\b", 3),
        (r"\bnationality\b", 2),
        (r"\b(?:date of )?expir(?:y|es|ation)\b|\bvalid until\b", 2),
        (r"\bsex\b|\bgender\b", 1),
        (r"<<", 4),
    ],
    "academic_record": [
        (r"\btranscript\b|\bstatement of marks\b|\bmark\s?sheet\b|\bgrade report\b", 5),
        (r"\bthis is to certify\b|\bconferred\b|\bhereby (?:confer|award)", 4),
        (r"\b(?:c?gpa|grade point)\b", 3),
        (r"\bsemester\b|\bcredits?\b", 2),
        (r"\b(?:bachelor|master|doctor|diploma)\b", 2),
        (r"\buniversity\b|\bcollege\b|\binstitute\b", 1),
        (r"\b(?:roll|enrol?lment|registration|student) (?:no|number|id)\b", 2),
    ],
    "academic_paper": [
        (r"^\W*abstract\b", 5),
        (r"^\W*(?:\d+\.?\s+)?references\s*$", 3),
        (r"^\W*(?:keywords|index terms)\b", 3),
        (r"\bdoi\b|\barxiv\b", 3),
        (r"^\W*(?:\d+\.?|i\.)?\s*introduction\s*$", 2),
        (r"\bet al\b|\bwe (?:propose|present|show)\b", 1),
    ],
}


def classify(text: str) -> tuple[str, float]:
    scores = {
        doc_type: sum(w for p, w in signals if re.search(p, text, re.I | re.M))
        for doc_type, signals in _SIGNALS.items()
    }
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if scores[best] < 4:
        return "other", 0.3
    margin = (scores[best] - scores[second]) / scores[best]
    strength = min(1.0, scores[best] / 8)
    return best, round(0.4 + 0.3 * strength + 0.3 * margin, 2)


# --- Finding a value next to its label -----------------------------------------

# Most specific label first: earlier patterns win over later ones.
_NO = r"(?:no|number|num|nr|id|#)\b\.?"
LABELS: dict[str, dict[str, list[str]]] = {
    "invoice": {
        "vendor_name": [r"(?:sold by|seller|vendor|supplier|from)\b"],
        "customer_name": [r"(?:bill(?:ed)?|invoiced?|sold) to\b", r"(?:customer|client|buyer)(?: name)?\b"],
        "invoice_number": [rf"(?:tax )?invoice\s*{_NO}", r"(?:tax )?invoice\s*#", rf"bill\s*{_NO}"],
        "invoice_date": [r"(?:invoice|bill|issue) date\b", r"(?:date of issue|issued(?: on)?|dated?)\b"],
        "due_date": [r"(?:payment )?due(?: date| by| on)?\b", r"pay(?:able|ment)? by\b"],
        "tax_id": [r"(?:gstin(?:/uin)?|vat|tax|ein|tin|abn)\s*(?:reg(?:istration)?\.?\s*)?" + _NO, r"gstin\b", r"ein\b"],
        "subtotal": [r"sub\s?-?\s?total\b", r"(?:net|taxable) (?:amount|value|total)\b"],
        "tax": [r"(?:total |sales )?(?:tax|vat|gst|igst)\b(?! ?(?:id|no|number|reg|invoice))"],
        "total": [
            r"(?:grand total|invoice total|total (?:amount|payable)(?! due)|total(?: \(?(?:incl|usd|eur|gbp|inr)[^)]*\)?)?(?! ?(?:due|tax|vat|gst|qty|items)))\b",
            r"(?:total(?: amount)?|amount|balance) due\b",
        ],
    },
    "id_card": {
        "full_name": [r"(?:full |holder'?s? )?name\b"],
        "surname": [r"(?:surname|last name|family name)\b"],
        "given_names": [r"(?:given names?|first names?|forenames?)\b"],
        "id_number": [
            rf"(?:identity|[il1]d|card|licen[cs]e|passport|document|dl|aadhaar|pan|national id)(?: card)?\s*{_NO}",
            r"(?:aadhaar|permanent account number)\b",
        ],
        "date_of_birth": [r"(?:date of birth|birth date|d\.?o\.?b\.?|born)(?=\W|$)"],
        "sex": [r"(?:sex|gender)\b"],
        "nationality": [r"(?:nationality|citizenship)\b"],
        "issue_date": [r"(?:date of issue|issue date|issued(?: on)?|valid from)\b(?! by)"],
        "expiry_date": [r"(?:date of expiry|expiry(?: date)?|expiration(?: date)?|expires(?: on)?|valid (?:until|till|thru|to))\b"],
        "issuing_authority": [r"(?:issuing )?authority\b", r"issued by\b"],
    },
    "academic_record": {
        "student_name": [r"(?:student(?:'?s)? name|name of (?:the )?(?:student|candidate)|candidate(?:'?s)? name|name|student)\b(?! ?(?:id|no|number|#))"],
        "student_id": [rf"(?:student|roll|registration|enrol?lment|matriculation|reg|seat)\.?\s*{_NO}"],
        "institution": [r"(?:university|college|institution|school)(?: name)?(?=\s*:)"],
        "program": [r"(?:degree|program(?:me)?|course of study|course|major|branch)\b(?! ?(?:code|title|no))"],
        "grade": [r"(?:cumulative |final |overall )?(?:c?gpa|grade point average)\b", r"(?:overall|final|aggregate) (?:grade|percentage|result|marks)\b", r"(?:percentage|class|division)(?=\s*:)"],
        "date_issued": [r"(?:date (?:of issue|issued|of award|conferred)|issue date|issued(?: on)?|conferred(?: on)?|graduation date|date)\b"],
    },
    "academic_paper": {
        "authors": [r"authors?(?=\s*:)"],
        "publication_date": [r"(?:published(?: online)?|publication date|accepted|date)(?=\s*:)", r"published(?: online)?\b"],
        "doi": [r"doi\b"],
        "keywords": [r"(?:key\s?words|index terms)\b"],
    },
}
_KINDS = {
    "invoice_date": "date", "due_date": "date", "date_of_birth": "date", "issue_date": "date",
    "expiry_date": "date", "date_issued": "date", "publication_date": "date",
    "subtotal": "money", "tax": "money", "total": "money",
}  # fmt: skip
_AFTER_LABEL = r"\s*(?:\((?!\d+[.,]\d)[^)]*\))?\s*[:.#\-–—=]*\s*"

Validator = Callable[[str], str | None]


def _valid_date(text: str) -> str | None:
    found = find_date(text, settings.date_order)
    return found[0] if found else None


def _valid_money(text: str) -> str | None:
    matches = [m[0] for m in MONEY.finditer(text) if parse_amount(m[0]) is not None]
    return matches[-1].strip() if matches else None


def _valid_code(text: str) -> str | None:
    """An identifier: starts at the front of the text and contains a digit."""
    m = re.match(r"[A-Z0-9][A-Z0-9\-/.]*(?: [A-Z0-9\-/]*\d[A-Z0-9\-/]*)*", text.strip(), re.I)
    value = m[0].strip(" .-/") if m else ""
    return value if len(value) >= 3 and re.search(r"\d", value) else None


def _valid_text(text: str) -> str | None:
    text = text.strip(" :|-–—_")
    return text if len(re.findall(r"[^\W\d_]", text)) >= 2 else None


def _valid_grade(text: str) -> str | None:
    m = re.search(r"\d{1,3}(?:\.\d{1,2})?\s*(?:/|out of)\s*\d{1,3}(?:\.\d{1,2})?|\d{1,3}(?:\.\d{1,2})?\s*%|\b\d{1,2}\.\d{1,2}\b", text)
    if m:
        return m[0]
    m = re.search(r"(?:first|second|third|upper|lower)[\w ]*(?:class|division)[\w ]*|\b(?:distinction|merit|pass)\b|\b[A-F][+-]?(?=\s|$)", text, re.I)
    return m[0].strip() if m else None


def _valid_sex(text: str) -> str | None:
    m = re.match(r"\s*(male|female|other|[MFX])\b", text, re.I)
    return m[1] if m else None


def _valid_nationality(text: str) -> str | None:
    return None if re.search(r"\d", text) else _valid_text(text)


def _valid_doi(text: str) -> str | None:
    m = re.search(r"10\.\d{4,9}/[^\s,;]+", text)
    return m[0].rstrip(".") if m else None


_VALIDATORS: dict[str, Validator] = {
    "invoice_number": _valid_code, "tax_id": _valid_code, "id_number": _valid_code, "student_id": _valid_code,
    "grade": _valid_grade, "sex": _valid_sex, "nationality": _valid_nationality, "doi": _valid_doi,
}  # fmt: skip


def _validator(key: str) -> Validator:
    if key in _VALIDATORS:
        return _VALIDATORS[key]
    return {"date": _valid_date, "money": _valid_money}.get(_KINDS.get(key, ""), _valid_text)


def _words_for(value: str, words: list[Word]) -> list[Word]:
    """The run of words that prints this value, for highlighting and OCR confidence."""
    target = re.sub(r"\W", "", value).lower()
    clean = [re.sub(r"\W", "", w.text).lower() for w in words]
    for start in range(len(words)):
        joined = ""
        for end in range(start, len(words)):
            joined += clean[end]
            if target and target in joined and clean[start]:
                return words[start : end + 1]
            if len(joined) > len(target) + 40:
                break
    return []


def _make(value: str, words: list[Word], page: Page, weight: float) -> Candidate:
    hit = _words_for(value, words) or words
    ocr = min((w.conf for w in hit), default=0) / 100 if page.from_ocr else 1.0
    # Tesseract is routinely 85-95% sure of correct words, so only mark down below that.
    return Candidate(value, round(weight * min(1.0, ocr + 0.12), 2), page, hit)


class Extractor:
    def __init__(self, doc_type: str, pages: list[Page]):
        self.pages = pages
        self.labels = LABELS.get(doc_type, {})
        every = [p for patterns in self.labels.values() for p in patterns]
        self.any_label = re.compile(rf"\W*(?:{'|'.join(every)})", re.I) if every else None

    def _is_label(self, cell: Cell) -> bool:
        return bool(self.any_label and self.any_label.match(cell.text))

    def _hits(self, pattern: str) -> Iterable[tuple[Page, int, int, re.Match]]:
        compiled = re.compile(rf"\W*{pattern}{_AFTER_LABEL}", re.I)
        for page in self.pages:
            for r, row in enumerate(page.rows):
                for c, cell in enumerate(row):
                    m = compiled.match(cell.text)
                    if m:
                        yield page, r, c, m

    def _value_near(self, key: str, page: Page, r: int, c: int, m: re.Match) -> Candidate | None:
        valid = _validator(key)
        row = page.rows[r]
        cell = row[c]
        rest = cell.text[m.end() :]
        if rest.strip():
            value = valid(rest)
            if value:
                return _make(value, cell.words, page, LABELLED)

        # Then to the right. Amounts take the last figure on the row: "VAT  20%  84.00".
        right: list[Word] = []
        for other in row[c + 1 :]:
            if self._is_label(other):
                break
            right.extend(other.words)
            if _KINDS.get(key) != "money" and valid(other.text):
                return _make(valid(other.text), other.words, page, LABELLED)
        if right and (value := valid(" ".join(w.text for w in right))):
            return _make(value, right, page, LABELLED)

        # Then below, for stacked layouts. Skipped for amounts, where the row
        # under a "Total" column heading is a line item rather than the total.
        if _KINDS.get(key) == "money" or rest.strip():
            return None
        for lower in page.rows[r + 1 : r + 3]:
            for other in lower:
                if other.x0 < cell.x1 + 20 and other.x1 > cell.x0 - 20 and not self._is_label(other):
                    value = valid(other.text)
                    if value:
                        return _make(value, other.words, page, LABELLED)
        return None

    def labelled(self, key: str, last: bool = False) -> Candidate | None:
        for pattern in self.labels.get(key, []):
            found = [c for hit in self._hits(pattern) if (c := self._value_near(key, *hit))]
            if found:
                return found[-1] if last else found[0]
        return None

    def search(self, pattern: str, weight: float, flags: int = re.I) -> Candidate | None:
        """Match anywhere in a row; group 1 is the value if the pattern has groups."""
        for page in self.pages:
            for row in page.rows:
                words = [w for cell in row for w in cell.words]
                m = re.search(pattern, " ".join(w.text for w in words), flags)
                if m:
                    return _make((m[1] if m.re.groups else m[0]).strip(), words, page, weight)
        return None


# --- Per-type extraction --------------------------------------------------------


def _invoice(ex: Extractor) -> dict[str, Candidate | None]:
    out = {k: ex.labelled(k, last=k in ("subtotal", "tax", "total")) for k in LABELS["invoice"]}

    # Indian invoices split GST into two equal halves.
    halves = []
    for name in ("cgst", "sgst"):
        compiled = [hit for hit in ex._hits(rf"{name}\b")]
        halves.append(ex._value_near("tax", *compiled[-1]) if compiled else None)
    if all(halves):
        total = sum(parse_amount(h.raw) for h in halves)
        out["tax"] = Candidate(f"{total:.2f}", min(h.confidence for h in halves), halves[0].page, halves[0].words)

    if not out["vendor_name"] and ex.pages and ex.pages[0].rows:
        # Letterhead: the first real text at the top of the page.
        for row in ex.pages[0].rows[:4]:
            cell = next(
                (c for c in row if _valid_text(c.text) and not ex._is_label(c)
                 and not re.match(r"\W*(?:tax |proforma |commercial )?invoice\b|page\b|original\b", c.text, re.I)),
                None,
            )  # fmt: skip
            if cell:
                out["vendor_name"] = _make(_valid_text(cell.text), cell.words, ex.pages[0], FALLBACK)
                break

    # Prefer the currency printed next to the total, then anywhere on the page.
    code, weight = None, LABELLED
    if out["total"]:
        code = find_currency(out["total"].raw)
    if not code:
        code, weight = find_currency("\n".join(p.layout_text for p in ex.pages)), 0.85
    if code:
        near = out["total"]
        out["currency"] = Candidate(code, weight, near.page if near else None, near.words if near else None)
    return out


def _id_card(ex: Extractor) -> dict[str, Candidate | None]:
    out = {k: ex.labelled(k) for k in LABELS["id_card"]}
    surname, given = out.pop("surname"), out.pop("given_names")
    if surname and given:
        same_page = surname.page is given.page
        out["full_name"] = Candidate(
            f"{given.raw} {surname.raw}",
            min(surname.confidence, given.confidence),
            given.page,
            (given.words + surname.words) if same_page else given.words,
        )
    if not out["id_number"]:
        out["id_number"] = (
            ex.search(r"\b\d{4}\s\d{4}\s\d{4}\b", 0.85)  # Aadhaar
            or ex.search(r"\b[A-Z]{5}\d{4}[A-Z]\b", 0.85, 0)  # PAN
            or ex.search(r"\b[A-Z]{1,2}\d{6,9}\b", FALLBACK, 0)
        )
    if not out["issuing_authority"]:
        out["issuing_authority"] = ex.search(
            r"((?:government|republic|state|department|ministry) of [A-Z][\w ]+)|(?!)", FALLBACK
        )
    return out


_INSTITUTION = r"((?:[A-Z][\w.&'-]+ |of |the |and |for )*(?:University|College|Institute|Academy|School|Polytechnic)(?: (?:of|for|and|at|[A-Z][\w.&'-]+))*)"
_DEGREE = r"((?:bachelor|master|doctor|diploma|associate)(?:'?s)?(?: degree)? (?:of|in) [A-Z][\w ,&()-]+|\b(?:B\.?Tech|M\.?Tech|B\.?Sc|M\.?Sc|MBA|Ph\.?D|B\.?E|B\.?A|M\.?A)\b\.?(?: (?:in|of) [\w &()-]+)?)"


def _academic_record(ex: Extractor) -> dict[str, Candidate | None]:
    out = {k: ex.labelled(k) for k in LABELS["academic_record"]}
    out["student_name"] = out["student_name"] or ex.search(
        r"(?:certify that|awarded to|conferred (?:up)?on|presented to)\s+(?:mr\.?|ms\.?|mrs\.?)?\s*([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){1,3})", 0.8
    )
    out["institution"] = out["institution"] or ex.search(_INSTITUTION, 0.85, 0)
    out["program"] = out["program"] or ex.search(_DEGREE, 0.8)
    return out


def _paper(ex: Extractor) -> dict[str, Candidate | None]:
    out = {k: ex.labelled(k) for k in LABELS["academic_paper"]}
    out["doi"] = out["doi"] or ex.search(r"10\.\d{4,9}/[^\s,;]+", LABELLED)
    if out["publication_date"] is None:
        out["publication_date"] = ex.search(r"(?:published|proceedings|conference|journal|vol\.).{0,60}?\b((?:19|20)\d{2})\b", FALLBACK)
    if not ex.pages:
        return out

    # The title is the largest text above the abstract; authors come right after.
    page = ex.pages[0]
    head: list[list[Cell]] = []
    for row in page.rows[:25]:
        if re.match(r"\W*abstract\b", row[0].text, re.I):
            break
        head.append(row)
    heights = [max(w.height for c in row for w in c.words) for row in head]
    texty = [h for h, row in zip(heights, head) if _valid_text(" ".join(c.text for c in row))]
    if not texty:
        return out
    start = heights.index(max(texty))
    end = start
    while end < len(head) and heights[end] >= 0.8 * heights[start]:
        end += 1
    title_words = [w for row in head[start:end] for c in row for w in c.words]
    title = " ".join(w.text for w in title_words)
    if len(title_words) >= 3:
        out["title"] = _make(title, title_words, page, 0.85)
    if out["authors"] is None and end < len(head):
        words = [w for c in head[end] for w in c.words]
        line = re.sub(r"(?<=[a-z])[\d*†‡]+(?:,[\d*†‡]+)*", "", " ".join(w.text for w in words)).strip()
        if re.fullmatch(r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*)+(?:(?:,| and|, and| &) [A-Z][\w.'-]*(?: [A-Z][\w.'-]*)+)*,?", line):
            out["authors"] = _make(line, words, page, 0.8)
    out["institution"] = ex.search(_INSTITUTION, FALLBACK, 0)
    return out


_EXTRACTORS = {
    "invoice": _invoice,
    "id_card": _id_card,
    "academic_record": _academic_record,
    "academic_paper": _paper,
}


def extract(doc_type: str, pages: list[Page]) -> dict[str, Candidate]:
    handler = _EXTRACTORS.get(doc_type)
    if not handler:
        return {}
    return {k: v for k, v in handler(Extractor(doc_type, pages)).items() if v and v.raw}


def locate(value: str, pages: list[Page]) -> tuple[Page, list[Word]] | None:
    """Find where a value is printed. Used to verify and highlight OpenAI's answers."""
    for page in pages:
        for words in (page.words, [w for row in page.rows for c in row for w in c.words]):
            hit = _words_for(value, words)
            if hit:
                return page, hit
    return None
