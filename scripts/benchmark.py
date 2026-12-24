"""Compare one-at-a-time processing with concurrent processing.

    python scripts/benchmark.py              OCR and rules only
    python scripts/benchmark.py --ai         also calls OpenAI (uses your key and costs money)
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docassist.llm import LLM  # noqa: E402
from docassist.pipeline import process_document  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copies", type=int, default=3, help="copies of each sample to process")
    parser.add_argument("--ai", action="store_true")
    args = parser.parse_args()
    llm = LLM()
    if args.ai and not llm.available:
        sys.exit("Set OPENAI_API_KEY in .env to use --ai.")
    files = [(p.read_bytes(), p.name) for p in sorted((ROOT / "samples").iterdir())] * args.copies

    async def one(data: bytes, name: str):
        return await process_document(data, name, llm, use_ai=args.ai)

    await one(*files[0])  # warm up
    start = time.perf_counter()
    for f in files:
        await one(*f)
    serial = time.perf_counter() - start
    start = time.perf_counter()
    results = await asyncio.gather(*(one(*f) for f in files))
    concurrent = time.perf_counter() - start
    print(f"{len(files)} documents, OpenAI {'on' if args.ai else 'off'}")
    print(f"  one at a time  {serial:6.2f} s")
    print(f"  concurrent     {concurrent:6.2f} s   ({serial / concurrent:.1f}x faster)")
    print(f"  OpenAI calls   {sum(r.ai_calls for r in results)}")
    await llm.close()


if __name__ == "__main__":
    asyncio.run(main())
