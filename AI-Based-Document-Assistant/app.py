import argparse
import os
from pathlib import Path

import fitz
import pytesseract
from PIL import Image
from openai import OpenAI


def extract_from_pdf(path: Path) -> str:
    """Extract selectable text from a PDF."""
    chunks = []
    with fitz.open(path) as doc:
        for page in doc:
            text = page.get_text("text").strip()
            if text:
                chunks.append(text)
            else:
                # OCR scanned pages that contain no selectable text.
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                temp = Path("_ocr_page.png")
                pix.save(temp)
                try:
                    chunks.append(pytesseract.image_to_string(Image.open(temp)))
                finally:
                    temp.unlink(missing_ok=True)
    return "\n\n".join(chunks).strip()


def extract_from_image(path: Path) -> str:
    return pytesseract.image_to_string(Image.open(path)).strip()


def summarize(text: str) -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")

    client = OpenAI(api_key=api_key)
    response = client.responses.create(
        model="gpt-4.1-mini",
        input=(
            "Summarize the following document in concise bullet points. "
            "Preserve important names, dates, amounts, and action items.\n\n"
            + text[:50000]
        ),
    )
    return response.output_text.strip()


def main():
    parser = argparse.ArgumentParser(description="AI-Based Document Assistant")
    parser.add_argument("file", type=Path)
    parser.add_argument("--summarize", action="store_true")
    args = parser.parse_args()

    if not args.file.exists():
        raise SystemExit(f"File not found: {args.file}")

    suffix = args.file.suffix.lower()
    if suffix == ".pdf":
        text = extract_from_pdf(args.file)
    elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}:
        text = extract_from_image(args.file)
    else:
        raise SystemExit("Supported files: PDF, PNG, JPG, JPEG, WEBP, BMP, TIFF")

    if not text:
        raise SystemExit("No text could be extracted.")

    output = args.file.with_name(args.file.stem + "_extracted.txt")
    output.write_text(text, encoding="utf-8")

    print(f"Extracted text saved to: {output}")

    if args.summarize:
        print("\nAI SUMMARY\n" + "-" * 60)
        print(summarize(text))


if __name__ == "__main__":
    main()
