from datetime import date
from decimal import Decimal

import pytest

from docassist.normalize import find_date, parse_amount
from docassist.pipeline import _build_fields, run_checks
from docassist.rules import SETTLED, classify, extract


@pytest.mark.parametrize("text,order,iso,guessed", [
    ("2026-03-04", "DMY", "2026-03-04", False),
    ("03/04/2026", "DMY", "2026-04-03", True),
    ("03/04/2026", "MDY", "2026-03-04", True),
    ("25/12/2026", "MDY", "2026-12-25", False),
    ("March 4th, 2026", "DMY", "2026-03-04", False),
    ("4-Mar-2026", "DMY", "2026-03-04", False),
    ("the 1st of June 2023", "DMY", "2023-06-01", False),
    ("14.03.94", "DMY", "1994-03-14", False),
])  # fmt: skip
def test_dates(text, order, iso, guessed):
    assert find_date(text, order)[1:] == (iso, guessed)


def test_impossible_date_is_rejected():
    assert find_date("31/02/2026") is None


@pytest.mark.parametrize("text,value", [
    ("$1,234.56", "1234.56"), ("1.234,56 €", "1234.56"), ("₹1,23,456.00", "123456.00"), ("Rs. 4,500", "4500"),
    ("EUR 89,90", "89.90"), ("1.234.567", "1234567"), ("£600", "600"),
])  # fmt: skip
def test_amounts(text, value):
    assert parse_amount(text) == Decimal(value)


def values(kind, page):
    return {k: c.raw for k, c in extract(kind, [page]).items()}


def test_invoice_with_labels_above_values_and_total_column(make_page):
    page = make_page([
        [(50, "Acme Tools GmbH"), (700, "INVOICE")],
        [(50, "Invoice #"), (300, "Date"), (550, "Due Date")],
        [(50, "INV-77"), (300, "05/11/2026"), (550, "25/11/2026")],
        [(50, "Item"), (400, "Qty"), (700, "Total")],
        [(50, "Hammer"), (400, "2"), (700, "$40.00")],
        [(400, "Subtotal"), (700, "$40.00")],
        [(400, "Tax 10%"), (700, "$4.00")],
        [(400, "Total"), (700, "$44.00")],
    ])  # fmt: skip
    got = values("invoice", page)
    assert got["invoice_number"] == "INV-77"
    assert (got["invoice_date"], got["due_date"]) == ("05/11/2026", "25/11/2026")
    assert (got["subtotal"], got["tax"], got["total"]) == ("$40.00", "$4.00", "$44.00")
    assert got["vendor_name"] == "Acme Tools GmbH"
    assert got["currency"] == "USD"


def test_indian_invoice_adds_the_gst_halves(make_page):
    page = make_page([
        [(50, "Tax Invoice")],
        [(50, "Sold By: Kaveri Traders")],
        [(50, "GSTIN: 29ABCDE1234F1Z5")],
        [(50, "Taxable Value"), (700, "₹10,000.00")],
        [(50, "CGST (9%)"), (700, "₹900.00")],
        [(50, "SGST (9%)"), (700, "₹900.00")],
        [(50, "Grand Total"), (700, "₹11,800.00")],
    ])  # fmt: skip
    got = values("invoice", page)
    assert got["tax_id"] == "29ABCDE1234F1Z5"
    assert got["tax"] == "1800.00"
    assert got["total"] == "₹11,800.00"
    assert got["currency"] == "INR"
    fields = _build_fields("invoice", [page], extract("invoice", [page]), {})
    assert run_checks("invoice", fields)[0].level == "ok"


def test_invoice_total_mismatch_is_flagged(make_page):
    page = make_page([[(50, "Subtotal"), (700, "100.00")], [(50, "Tax"), (700, "20.00")], [(50, "Total"), (700, "170.00")]])
    fields = _build_fields("invoice", [page], extract("invoice", [page]), {})
    assert any("reads 170.00" in c.message for c in run_checks("invoice", fields))


def test_driving_licence_inline_labels(make_page):
    page = make_page([
        [(50, "DRIVING LICENCE")],
        [(50, "Name: Jonas Petrel")],
        [(50, "DOB: 02-01-1990"), (500, "Sex: M")],
        [(50, "Licence No: DL-0420110149646")],
        [(50, "Valid Until: 19-08-2024")],
    ])  # fmt: skip
    got = values("id_card", page)
    assert got["full_name"] == "Jonas Petrel"
    assert got["id_number"] == "DL-0420110149646"
    assert got["sex"] == "M"
    fields = _build_fields("id_card", [page], extract("id_card", [page]), {})
    messages = [c.message for c in run_checks("id_card", fields, today=date(2026, 1, 1))]
    assert any("expired on 2024-08-19" in m for m in messages)
    assert any("ambiguous" in m for m in messages)


def test_certificate_in_prose(make_page):
    page = make_page([
        [(300, "Larkfield University")],
        [(200, "This is to certify that Noor Halvorsen")],
        [(200, "has been awarded the degree of")],
        [(200, "Master of Arts in History")],
        [(200, "with First Class Honours")],
    ])  # fmt: skip
    assert classify(page.layout_text)[0] == "academic_record"
    got = values("academic_record", page)
    assert got["student_name"] == "Noor Halvorsen"
    assert got["institution"] == "Larkfield University"
    assert "History" in got["program"]


def test_blurry_words_are_not_settled(make_page):
    page = make_page([[(50, "Invoice No: INV-77")]], conf=45)
    assert extract("invoice", [page])["invoice_number"].confidence < SETTLED


def test_unrelated_text_is_other(make_page):
    assert classify(make_page([[(50, "Dear Sam, see you on Friday")]]).layout_text)[0] == "other"
