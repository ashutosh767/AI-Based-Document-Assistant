"""Parse dates and amounts as they are printed on real documents."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

MONTHS = {
    m: i + 1
    for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())
}
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_PATTERNS = [
    ("ymd", re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")),
    ("dMy", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]*(?:of\s+)?{_MONTH}[\s\-/.,]*(\d{{4}})\b", re.I)),
    ("Mdy", re.compile(rf"\b{_MONTH}[\s\-]*(\d{{1,2}})(?:st|nd|rd|th)?,?[\s\-]+(\d{{4}})\b", re.I)),
    ("num", re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b")),
]


def find_date(text: str, order: str = "DMY") -> tuple[str, str, bool] | None:
    """Return (text as printed, ISO date, whether day/month order was a guess)."""
    for kind, pattern in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            guessed = False
            if kind == "ymd":
                y, mo, d = int(m[1]), int(m[2]), int(m[3])
            elif kind == "dMy":
                d, mo, y = int(m[1]), MONTHS[m[2].lower()[:3]], int(m[3])
            elif kind == "Mdy":
                mo, d, y = MONTHS[m[1].lower()[:3]], int(m[2]), int(m[3])
            else:
                a, b, y = int(m[1]), int(m[2]), int(m[3])
                if y < 100:
                    y += 2000 if y <= (date.today().year % 100) + 15 else 1900
                if a > 12:
                    d, mo = a, b
                elif b > 12:
                    mo, d = a, b
                else:
                    d, mo = (a, b) if order == "DMY" else (b, a)
                    guessed = a != b
            try:
                return m[0], date(y, mo, d).isoformat(), guessed
            except ValueError:
                continue
    return None


CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
CURRENCY_CODES = "USD EUR GBP INR JPY CAD AUD NZD SGD AED CHF CNY SEK NOK DKK ZAR BRL MXN HKD".split()
_CODES = "|".join(CURRENCY_CODES)
MONEY = re.compile(
    rf"(?<![\w.,])(?:(?:{_CODES}|Rs\.?|[$€£₹¥])\s*)*-?\d[\d.,']*\d(?:\s*(?:{_CODES}|€))?(?![\w%])"
    rf"|(?<![\w.,])(?:{_CODES}|Rs\.?|[$€£₹¥])\s*\d(?![\w%.,])",
    re.I,
)


def parse_amount(text: str) -> Decimal | None:
    digits = re.sub(r"[^\d.,\-]", "", re.sub(r"Rs\.", "", text, flags=re.I)).strip(".,")
    if not re.search(r"\d", digits):
        return None
    last_dot, last_comma = digits.rfind("."), digits.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        decimal_sep = "." if last_dot > last_comma else ","
    elif last_comma >= 0:
        decimal_sep = "," if len(digits) - last_comma - 1 == 2 and digits.count(",") == 1 else ""
    elif last_dot >= 0:
        # 1.234.567 uses dots for thousands; a single dot is a decimal point.
        decimal_sep = "." if digits.count(".") == 1 else ""
    else:
        decimal_sep = ""
    if decimal_sep:
        whole, _, frac = digits.rpartition(decimal_sep)
        digits = re.sub(r"[.,]", "", whole) + "." + frac
    else:
        digits = re.sub(r"[.,]", "", digits)
    try:
        return Decimal(digits)
    except InvalidOperation:
        return None


def find_currency(text: str) -> str | None:
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    m = re.search(rf"\b({_CODES})\b", text)
    if m:
        return m[1]
    return "INR" if re.search(r"\bRs\.?\s*\d", text) else None


def normalize(kind: str, raw: str, date_order: str = "DMY") -> str | None:
    if kind == "date":
        found = find_date(raw, date_order)
        return found[1] if found else None
    if kind == "money":
        amount = parse_amount(raw)
        return f"{amount:.2f}" if amount is not None else None
    return re.sub(r"\s+", " ", raw).strip()
