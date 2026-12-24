"""Turn an uploaded image or PDF into pages of positioned words.

PDF pages that already carry text skip OCR. Everything else goes through
Tesseract, one worker thread per page.
"""
from __future__ import annotations

import asyncio
import io
import math
import os
import re
import statistics
import threading
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import settings

# Pages already run in parallel; stop each Tesseract process from also spawning
# its own threads and fighting over the same cores.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
if settings.tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd

Image.MAX_IMAGE_PIXELS = 80_000_000
RENDER_DPI = 220
MIN_LONG_EDGE = 1600
MIN_TEXT_LAYER_CHARS = 40
LOW_CONFIDENCE = 60
DESKEW_OVER_DEGREES = 0.7

_pdf_lock = threading.Lock()  # PDFium is not thread-safe
_ocr_slots = threading.BoundedSemaphore(settings.ocr_workers)


class DocumentError(ValueError):
    """The file cannot be processed; the message is safe to show the user."""


class OcrUnavailable(RuntimeError):
    pass


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 100.0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class Cell:
    """Words on one row with no wide gap between them."""

    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1


@dataclass
class Page:
    number: int
    width: float
    height: float
    words: list[Word]
    reading_text: str
    from_ocr: bool
    preview: Image.Image | None = None
    slope: float = 0.0  # leftover tilt, as vertical drift per unit of width
    rows: list[list[Cell]] = field(default_factory=list)

    def __post_init__(self) -> None:
        # PDF glyph boxes include line spacing, so their gaps look relatively smaller.
        self.rows = group_rows(self.words, gap_ratio=1.2 if self.from_ocr else 0.8, slope=self.slope)

    @property
    def layout_text(self) -> str:
        return "\n".join("   ".join(c.text for c in row) for row in self.rows)

    @property
    def confidence(self) -> float | None:
        if not self.from_ocr:
            return None
        return statistics.fmean(w.conf for w in self.words) if self.words else 0.0


def group_rows(words: list[Word], gap_ratio: float, slope: float = 0.0) -> list[list[Cell]]:
    """Rebuild visual rows, so a label and its value stay together across columns."""
    rows: list[list[Word]] = []

    def drift(w: Word) -> float:
        return slope * (w.x0 + w.x1) / 2

    for word in sorted(words, key=lambda w: (w.y0 + w.y1) / 2 - drift(w)):
        for row in reversed(rows[-4:]):
            ref = row[-1]
            shift = drift(word) - drift(ref)
            overlap = min(ref.y1, word.y1 - shift) - max(ref.y0, word.y0 - shift)
            if overlap > 0.5 * min(ref.height, word.height):
                row.append(word)
                break
        else:
            rows.append([word])

    grouped = []
    for row in rows:
        row.sort(key=lambda w: w.x0)
        max_gap = gap_ratio * statistics.median(w.height for w in row)
        cells = [Cell([row[0]])]
        for prev, word in zip(row, row[1:]):
            if word.x0 - prev.x1 > max_gap:
                cells.append(Cell([word]))
            else:
                cells[-1].words.append(word)
        grouped.append(cells)
    return grouped


# --- Tesseract -------------------------------------------------------------


def _prepare(image: Image.Image) -> Image.Image:
    """Greyscale, stretch contrast, and enlarge small scans."""
    grey = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    long_edge = max(grey.size)
    if long_edge < MIN_LONG_EDGE:
        scale = MIN_LONG_EDGE / long_edge
        grey = grey.resize((round(grey.width * scale), round(grey.height * scale)), Image.LANCZOS)
    return grey


def _run_tesseract(image: Image.Image) -> tuple[list[Word], str, list[list[Word]]]:
    data = pytesseract.image_to_data(
        image,
        lang=settings.ocr_languages,
        config="--psm 3",
        output_type=pytesseract.Output.DICT,
        timeout=60,
    )
    words: list[Word] = []
    lines: dict[tuple, list[Word]] = {}
    for i, raw in enumerate(data["text"]):
        text = raw.strip()
        conf = float(data["conf"][i])
        if not text or conf < 0:
            continue
        # Rules and borders come back as low-confidence punctuation.
        if conf < 40 and not re.search(r"\w", text):
            continue
        x, y, w, h = (data[k][i] for k in ("left", "top", "width", "height"))
        word = Word(text, x, y, x + w, y + h, conf)
        words.append(word)
        lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(word)

    out, last_block = [], None
    for (block, par, _), line in lines.items():
        if last_block not in (None, (block, par)):
            out.append("")
        out.append(" ".join(w.text for w in line))
        last_block = (block, par)
    return words, "\n".join(out), list(lines.values())


def _turn_needed(lines: list[list[Word]]) -> int:
    """Degrees anticlockwise that would bring the page upright.

    Tesseract reads turned text correctly but reports boxes in the turned page,
    which scrambles rows. The direction each line runs in shows how it is turned.
    Upside-down pages can look normal here, so ocr_image checks for those itself.
    """
    votes = {0: 0, 90: 0, 180: 0, 270: 0}
    for line in lines:
        if len(line) < 2:
            continue
        dx = (line[-1].x0 + line[-1].x1 - line[0].x0 - line[0].x1) / 2
        dy = (line[-1].y0 + line[-1].y1 - line[0].y0 - line[0].y1) / 2
        if abs(dx) >= abs(dy):
            votes[0 if dx > 0 else 180] += len(line)
        else:
            votes[90 if dy > 0 else 270] += len(line)
    return max(votes, key=votes.get)


def _slope(lines: list[list[Word]]) -> float:
    """Typical tilt of the text lines; positive when they fall to the right."""
    slopes = []
    for line in lines:
        first, last = line[0], line[-1]
        dx = (last.x0 + last.x1 - first.x0 - first.x1) / 2
        if dx > 5 * first.height:
            # Bottom edges sit on the baseline, so they vary less than centres.
            slopes.append((last.y1 - first.y1) / dx)
    return statistics.median(slopes) if len(slopes) >= 3 else 0.0


def _mean_conf(words: list[Word]) -> float:
    return statistics.fmean(w.conf for w in words) if words else 0.0


def ocr_image(image: Image.Image, number: int) -> Page:
    if not settings.tesseract_cmd:
        raise OcrUnavailable("Tesseract is not installed. Install it with: brew install tesseract")
    with _ocr_slots:
        try:
            prepared = _prepare(image)
            words, text, lines = _run_tesseract(prepared)
            angle = _turn_needed(lines)
            if angle:
                prepared = prepared.rotate(angle, expand=True)
                image = image.rotate(angle, expand=True)
                words, text, lines = _run_tesseract(prepared)
            # Upside-down text still runs left to right but reads as nonsense.
            if _mean_conf(words) < LOW_CONFIDENCE:
                flipped = prepared.rotate(180)
                alt_words, alt_text, alt_lines = _run_tesseract(flipped)
                if _mean_conf(alt_words) > _mean_conf(words) + 10:
                    words, text, lines = alt_words, alt_text, alt_lines
                    prepared, image = flipped, image.rotate(180)
            tilt = math.degrees(math.atan(_slope(lines)))
            if DESKEW_OVER_DEGREES < abs(tilt) < 20:
                prepared = prepared.rotate(tilt, Image.BICUBIC, expand=True, fillcolor=255)
                image = image.rotate(tilt, Image.BICUBIC, expand=True, fillcolor="white")
                words, text, lines = _run_tesseract(prepared)
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailable("Tesseract could not be started. Check TESSERACT_CMD.") from exc
        except pytesseract.TesseractError as exc:
            raise OcrUnavailable(f"Tesseract failed: {exc.message}") from exc
        except RuntimeError as exc:  # pytesseract's timeout
            raise DocumentError(f"Page {number} took too long to read.") from exc
    return Page(number, prepared.width, prepared.height, words, text, True, image, _slope(lines))


# --- PDF -------------------------------------------------------------------


def _pdf_words(textpage: pdfium.PdfTextPage, page_height: float) -> list[Word]:
    words: list[Word] = []
    chars: list[str] = []
    box: list[float] = []

    def flush() -> None:
        if chars:
            words.append(Word("".join(chars), *box))
            chars.clear()

    text = textpage.get_text_range()
    count = textpage.count_chars()
    # Only trust per-character positions when text and characters line up.
    if len(text) != count:
        text = "".join(textpage.get_text_range(i, 1) or " " for i in range(count))
    for i, ch in enumerate(text[:count]):
        if ch.isspace() or not ch.isprintable():
            flush()
            continue
        left, bottom, right, top = textpage.get_charbox(i, loose=True)
        y0, y1 = page_height - top, page_height - bottom
        if chars and (abs(y0 - box[1]) > (y1 - y0) * 0.6 or left - box[2] > (y1 - y0) * 0.5):
            flush()
        if not chars:
            box = [left, y0, right, y1]
        else:
            box = [box[0], min(box[1], y0), max(box[2], right), max(box[3], y1)]
        chars.append(ch)
    flush()
    return words


def _open_pdf(data: bytes) -> list[Page | Image.Image]:
    """Return a finished Page where the PDF has text, or a rendering to OCR."""
    with _pdf_lock:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            hint = "It may be password-protected or damaged."
            raise DocumentError(f"This PDF could not be opened. {hint}") from exc
        try:
            if len(pdf) == 0:
                raise DocumentError("This PDF has no pages.")
            if len(pdf) > settings.max_pages:
                raise DocumentError(f"This PDF has {len(pdf)} pages; the limit is {settings.max_pages}.")
            out: list[Page | Image.Image] = []
            for index in range(len(pdf)):
                page = pdf[index]
                width, height = page.get_size()
                textpage = page.get_textpage()
                text = textpage.get_text_range().replace("\r\n", "\n").strip()
                has_text = len(re.sub(r"\s", "", text)) >= MIN_TEXT_LAYER_CHARS
                usable = has_text and page.get_rotation() == 0
                if usable:
                    wants_preview = index < settings.preview_pages
                    preview = page.render(scale=130 / 72).to_pil().convert("RGB") if wants_preview else None
                    out.append(Page(index + 1, width, height, _pdf_words(textpage, height), text, False, preview))
                else:
                    scale = min(RENDER_DPI / 72, 5000 / max(width, height))
                    out.append(page.render(scale=scale).to_pil().convert("RGB"))
                textpage.close()
                page.close()
            return out
        finally:
            pdf.close()


def _open_image(data: bytes) -> list[Image.Image]:
    try:
        image = Image.open(io.BytesIO(data))
        frames = []
        for index in range(min(getattr(image, "n_frames", 1), settings.max_pages)):
            image.seek(index)
            frame = ImageOps.exif_transpose(image)
            if frame.mode in ("RGBA", "LA", "P"):
                frame = frame.convert("RGBA")
                backing = Image.new("RGBA", frame.size, "white")
                frame = Image.alpha_composite(backing, frame)
            frames.append(frame.convert("RGB"))
        return frames
    except Image.DecompressionBombError as exc:
        raise DocumentError("This image is too large to process safely.") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise DocumentError("Unsupported or damaged file. Use PDF, PNG, JPG, TIFF, BMP or WebP.") from exc


async def read_document(data: bytes) -> list[Page]:
    is_pdf = data[:1024].lstrip().startswith(b"%PDF-")
    parts = await asyncio.to_thread(_open_pdf if is_pdf else _open_image, data)

    async def finish(part: Page | Image.Image, number: int) -> Page:
        if isinstance(part, Page):
            return part
        return await asyncio.to_thread(ocr_image, part, number)

    return list(await asyncio.gather(*(finish(p, i + 1) for i, p in enumerate(parts))))


def preview_jpeg(image: Image.Image, long_edge: int = 1400) -> tuple[bytes, int, int]:
    copy = image.copy()
    copy.thumbnail((long_edge, long_edge))
    buffer = io.BytesIO()
    copy.save(buffer, "JPEG", quality=82)
    return buffer.getvalue(), copy.width, copy.height
