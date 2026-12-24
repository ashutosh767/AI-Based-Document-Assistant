"""Makes the pictures and data for the 3D scene on the sign-in page.

It reads the samples with the real pipeline (no AI), so the details that lift off
each page are ones the app found, where it found them. Run after changing samples/.
"""
import asyncio
import io
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from docassist.llm import LLM  # noqa: E402
from docassist.pipeline import process_document  # noqa: E402

OUT = ROOT / "docassist/static/scene"
SHOW = {
    "invoice.png": ["vendor_name", "invoice_number", "invoice_date", "due_date", "total"],
    "id_card.png": ["full_name", "date_of_birth", "id_number", "expiry_date"],
    "transcript.pdf": ["student_name", "institution", "program", "date_issued"],
}


async def main() -> None:
    OUT.mkdir(exist_ok=True)
    scene = []
    for name, wanted in SHOW.items():
        result = await process_document((ROOT / "samples" / name).read_bytes(), name, LLM(api_key=""), use_ai=False)
        page = result.pages[0]
        image = Image.open(io.BytesIO(page.image)).convert("RGB")
        image.thumbnail((1400, 1400), Image.LANCZOS)
        picture = f"{Path(name).stem}.webp"
        image.save(OUT / picture, quality=82, method=6)
        found = {f.key: f for f in result.fields if f.box and f.box.page == page.number and f.raw}
        print(name, image.size, "available:", {k: f.raw for k, f in found.items()})
        scene.append({
            "image": picture, "aspect": round(image.width / image.height, 4),
            "fields": [
                {"label": found[k].label, "value": found[k].raw, "box": [round(getattr(found[k].box, a), 4) for a in "xywh"]}
                for k in wanted if k in found
            ],
        })  # fmt: skip
    (OUT / "scene.json").write_text(json.dumps(scene, ensure_ascii=False, indent=1) + "\n")


asyncio.run(main())
