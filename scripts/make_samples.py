"""Draw the fictional sample documents in samples/. Run: python scripts/make_samples.py"""
from __future__ import annotations

import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "samples"
FONT_DIRS = ["/System/Library/Fonts/Supplemental", "/usr/share/fonts/truetype/msttcorefonts", "C:/Windows/Fonts"]
INK, SOFT, LINE = "#1c2430", "#5b6675", "#c3cad3"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    for folder in FONT_DIRS:
        path = Path(folder) / f"{name}.ttf"
        if path.exists():
            return ImageFont.truetype(str(path), size)
    sys.exit(f"Font {name} not found; edit FONT_DIRS in this script.")


def scan(image: Image.Image, angle: float = 0.35, noise: int = 7) -> Image.Image:
    """Make a clean drawing look like a scan: slight tilt, blur and grain."""
    random.seed(4)
    tilted = image.rotate(angle, Image.BICUBIC, fillcolor="#fbfbf8").filter(ImageFilter.GaussianBlur(0.6))
    grain = Image.effect_noise(image.size, noise * 2).convert("RGB")
    return Image.blend(tilted, grain, 0.06)


def invoice() -> None:
    im = Image.new("RGB", (1654, 2100), "white")
    d = ImageDraw.Draw(im)
    b, r, s = font("Arial Bold", 34), font("Arial", 32), font("Arial", 27)
    d.text((120, 110), "Northwind Paper Supply Ltd", INK, font("Arial Bold", 50))
    d.text((120, 180), "14 Harbour Lane, Bristol BS1 4QA", SOFT, s)
    d.text((120, 218), "VAT No: GB 482 9917 03", SOFT, s)
    d.text((1230, 110), "INVOICE", INK, font("Arial Bold", 62))
    d.line((120, 300, 1534, 300), LINE, 3)
    d.text((120, 350), "Bill to", SOFT, s)
    d.text((120, 392), "Marlow & Finch Studio", INK, b)
    d.text((120, 440), "Unit 6, Canal Works, Leeds LS2 7EY", SOFT, s)
    for i, (k, v) in enumerate([("Invoice No", "NPS-2026-0418"), ("Invoice Date", "18 November 2026"), ("Due Date", "18 December 2026")]):
        d.text((960, 350 + i * 52), k, SOFT, r)
        d.text((1534, 350 + i * 52), v, INK, r, anchor="ra")
    y = 600
    d.rectangle((120, y, 1534, y + 64), "#eef1f4")
    cols = [(145, "Description", "la"), (980, "Qty", "ra"), (1240, "Unit price", "ra"), (1510, "Amount", "ra")]
    for x, t, a in cols:
        d.text((x, y + 14), t, INK, b, anchor=a)
    items = [("Recycled A4 paper, 80gsm (box)", "12", "£21.50", "£258.00"), ("Kraft envelopes C5 (pack 500)", "4", "£34.75", "£139.00"),
             ("Archival folders, acid-free", "30", "£2.90", "£87.00"), ("Delivery, next working day", "1", "£16.00", "£16.00")]  # fmt: skip
    for i, item in enumerate(items):
        yy = y + 90 + i * 70
        for (x, _, a), t in zip(cols, item):
            d.text((x, yy), t, INK, r, anchor=a)
        d.line((120, yy + 54, 1534, yy + 54), LINE, 1)
    for i, (k, v) in enumerate([("Subtotal", "£500.00"), ("VAT (20%)", "£100.00")]):
        d.text((1000, 1010 + i * 54), k, SOFT, r)
        d.text((1510, 1010 + i * 54), v, INK, r, anchor="ra")
    d.line((1000, 1126, 1534, 1126), INK, 3)
    d.text((1000, 1146), "Total due", INK, b)
    d.text((1510, 1146), "£600.00", INK, b, anchor="ra")
    d.text((120, 1330), "Payment terms: 30 days. Please quote the invoice number with your payment.", SOFT, s)
    d.text((120, 1372), "Late payments may incur a 2% monthly charge.", SOFT, s)
    scan(im).save(OUT / "invoice.png", optimize=True)


def id_card() -> None:
    im = Image.new("RGB", (1500, 950), "#e9f0f2")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 1500, 150), "#1f4e5f")
    d.text((60, 36), "REPUBLIC OF ARDENIA", "white", font("Arial Bold", 44))
    d.text((60, 92), "NATIONAL IDENTITY CARD", "#d5e6eb", font("Arial", 30))
    d.rectangle((60, 210, 430, 680), "#c4d3d8")
    d.ellipse((160, 290, 330, 480), "#93abb3")
    d.pieslice((110, 500, 380, 860), 180, 360, "#93abb3")
    d.rectangle((60, 680, 430, 870), "#e9f0f2")
    lab, val = font("Arial", 25), font("Arial Bold", 37)
    fields = [(490, 210, "Surname", "VALEHART"), (980, 210, "Given names", "ELENA MARIS"), (490, 340, "Date of birth", "14 MAR 1994"),
              (980, 340, "Sex", "F"), (490, 470, "Nationality", "ARDENIAN"), (980, 470, "ID No", "ARD-7741-0926"),
              (490, 600, "Date of issue", "02 JUN 2023"), (980, 600, "Date of expiry", "01 JUN 2033"), (490, 730, "Authority", "CIVIL REGISTRY OF PORT VELL")]  # fmt: skip
    for x, y, k, v in fields:
        d.text((x, y), k, "#48626b", lab)
        d.text((x, y + 34), v, INK, val)
    d.text((60, 890), "SPECIMEN - FICTIONAL DOCUMENT", "#7b9099", font("Arial", 25))
    scan(im, 0.2, 5).save(OUT / "id_card.png", optimize=True)


def transcript() -> None:
    pages = []
    terms = [("Semester 1", [("CS101", "Introduction to Programming", "4", "A"), ("MA110", "Calculus and Linear Algebra", "4", "A-"), ("PH105", "Engineering Physics", "3", "B+"), ("HU120", "Technical Writing", "2", "A")]),
             ("Semester 2", [("CS142", "Data Structures", "4", "A"), ("CS155", "Digital Logic Design", "3", "A-"), ("MA164", "Probability and Statistics", "4", "A"), ("EC130", "Basic Electronics", "3", "B")])]  # fmt: skip
    later = [("Semester 3", [("CS210", "Algorithms", "4", "A"), ("CS224", "Operating Systems", "4", "A-"), ("CS236", "Database Systems", "3", "A")]),
             ("Semester 4", [("CS251", "Computer Networks", "4", "B+"), ("CS268", "Machine Learning", "4", "A"), ("CS290", "Capstone Project", "6", "A")])]  # fmt: skip
    b, r = font("Times New Roman Bold", 36), font("Times New Roman", 33)
    for n, blocks in enumerate((terms, later)):
        im = Image.new("RGB", (1654, 2100), "white")
        d = ImageDraw.Draw(im)
        d.text((827, 120), "Westbrook Institute of Technology", INK, font("Times New Roman Bold", 58), anchor="ma")
        d.text((827, 205), "OFFICIAL ACADEMIC TRANSCRIPT", INK, r, anchor="ma")
        d.line((120, 270, 1534, 270), INK, 3)
        y = 320
        if n == 0:
            for k, v in [("Student Name:", "Rohan Iyer Mathews"), ("Student ID:", "WIT-2022-1187"), ("Program:", "Bachelor of Science in Computer Science"), ("Date of Issue:", "30 June 2026")]:
                d.text((120, y), k, SOFT, r)
                d.text((430, y), v, INK, b)
                y += 56
            y += 30
        for term, rows in blocks:
            d.text((120, y), term, INK, b)
            y += 60
            for x, t in [(120, "Code"), (360, "Course title"), (1200, "Credits"), (1420, "Grade")]:
                d.text((x, y), t, SOFT, r)
            y += 50
            for row in rows:
                for x, t in zip((120, 360, 1200, 1420), row):
                    d.text((x, y), t, INK, r)
                y += 50
            y += 45
        if n == 1:
            d.line((120, y, 1534, y), INK, 2)
            d.text((120, y + 30), "Cumulative GPA: 3.82 / 4.00", INK, b)
            d.text((120, y + 85), "Total credits earned: 52", INK, r)
            d.text((120, y + 230), "Office of the Registrar", SOFT, r)
        d.text((827, 1980), f"Page {n + 1} of 2", SOFT, r, anchor="ma")
        pages.append(scan(im, 0.3 - 0.5 * n))
    pages[0].save(OUT / "transcript.pdf", save_all=True, append_images=pages[1:], resolution=200, quality=80)


def pdf_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def paper() -> None:
    """A PDF with real embedded text, written by hand to avoid another dependency."""
    lines = [
        ("F1", 9, 0, "Journal of Applied Document Systems, Vol. 12, 2025"), ("F2", 19, 30, "Hybrid Rule and Language Model Extraction"),
        ("F2", 19, 24, "for Scanned Business Documents"), ("F1", 12, 28, "Amara Lindqvist, Tomas Okafor and Priya Venn"),
        ("F1", 10, 16, "Department of Computing, Halden University"), ("F1", 10, 14, "DOI: 10.5555/jads.2025.0147"), ("F2", 12, 32, "Abstract"),
        ("F1", 10, 18, "Extracting fields from scanned documents is usually done with either hand-written rules or large"),
        ("F1", 10, 14, "language models. Rules are fast but brittle, while models are flexible but slow and costly. We present"),
        ("F1", 10, 14, "a hybrid pipeline that runs rules first and sends only unresolved fields to a model. On a fictional set of"),
        ("F1", 10, 14, "1,200 pages, the hybrid approach matched model-only accuracy with far fewer model requests."),
        ("F1", 10, 24, "Keywords: document understanding, OCR, information extraction, language models"), ("F2", 12, 32, "1. Introduction"),
        ("F1", 10, 18, "Organisations still receive a large share of invoices, certificates and forms as scans. Manual entry"),
        ("F1", 10, 14, "is slow and error-prone. Earlier systems relied on templates, which fail when a layout changes."),
        ("F1", 10, 14, "We show that simple label rules resolve most fields, leaving a small remainder for a model."),
        ("F2", 12, 32, "2. Method"), ("F1", 10, 18, "Each page is recognised, grouped into visual rows, and matched against label patterns. A field is"),
        ("F1", 10, 14, "accepted when both the pattern and the recognition confidence are high. All other fields are requested"),
        ("F1", 10, 14, "together in one call, while a second call writes the summary at the same time."), ("F2", 12, 32, "References"),
        ("F1", 9, 18, "[1] A. Lindqvist. Reading order in noisy scans. Halden University Press, 2023."),
    ]  # fmt: skip
    ops, y = ["BT"], 780
    for name, size, gap, text in lines:
        y -= gap
        ops.append(f"/{name} {size} Tf 1 0 0 1 64 {y} Tm ({pdf_escape(text)}) Tj")
    stream = "\n".join(ops + ["ET"]).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 6 0 R /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>", b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Bold >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]  # fmt: skip
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    (OUT / "research_paper.pdf").write_bytes(out)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for make in (invoice, id_card, transcript, paper):
        make()
    print("Wrote", ", ".join(sorted(p.name for p in OUT.iterdir())))
