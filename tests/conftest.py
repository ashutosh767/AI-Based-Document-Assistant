import json
import os
import sys
import tempfile
from pathlib import Path

# Set before docassist is imported: tests get their own data folder and never use a real key.
os.environ.update(
    DATA_DIR=tempfile.mkdtemp(prefix="docassist-tests-"), DATABASE_URL="", OPENAI_API_KEY="", GEMINI_API_KEY="", GEMINI_MODEL="", SECRET_KEY="", GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="", PUBLIC_URL="",
    ALLOWED_HOSTS="testserver", COOKIE_SECURE="false", ALLOW_SIGNUP="true", AI_DAILY_CALLS="200", RETENTION_DAYS="0",
)  # fmt: skip

import httpx2
import pytest
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docassist.llm import LLM, PROVIDERS  # noqa: E402
from docassist.ocr import Page, Word  # noqa: E402


@pytest.fixture
def samples():
    return ROOT / "samples"


@pytest.fixture
def make_page():
    """Build a page from rows of (x, text) cells, as if OCR had read it."""

    def build(rows, conf=95.0, number=1):
        words = []
        for r, row in enumerate(rows):
            for x, text in row:
                for token in text.split():
                    width = 10 * len(token)
                    words.append(Word(token, x, r * 40, x + width, r * 40 + 20, conf))
                    x += width + 6
        text = "\n".join(" ".join(t for _, t in row) for row in rows)
        return Page(number, 1000, 1400, words, text, True)

    return build


class FakeOpenAI:
    """Answers at the HTTP layer, so the real SDK builds requests and parses replies."""

    def __init__(self):
        self.requests, self.fields, self.doc_type = [], {}, "other"
        self.quotes = []
        self.fail_status = None
        self.delay = 0.0
        self.active = self.peak = 0

    async def handle(self, request):
        import asyncio

        body = json.loads(request.content)
        self.requests.append(body)
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(self.delay)
        self.active -= 1
        if self.fail_status:
            return httpx2.Response(self.fail_status, json={"error": {"message": "secret detail", "type": "x"}})
        chat = request.url.path.endswith("/chat/completions")
        body_format = body["response_format"]["json_schema"] if chat else body["text"]["format"]
        schema = body_format["schema"]["properties"]
        if "quotes" in schema:
            answer = {"answer": "It is there.", "quotes": self.quotes}
        elif "summary" in schema:
            answer = {"summary": "A short summary.", "key_points": ["One point"]}
        elif "doc_type" in schema:
            answer = {"doc_type": self.doc_type}
        else:
            answer = {k: self.fields.get(k) for k in schema}
        if chat:
            return httpx2.Response(200, json={
                "id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            })  # fmt: skip
        return httpx2.Response(200, json={
            "id": "resp_1", "object": "response", "created_at": 0, "status": "completed", "model": body["model"],
            "output": [{"id": "m", "type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": json.dumps(answer), "annotations": []}]}],
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120,
                      "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
        })  # fmt: skip

    def llm(self, provider="openai"):
        http = DefaultAsyncHttpxClient(transport=httpx2.MockTransport(self.handle))
        return LLM(AsyncOpenAI(api_key="test", http_client=http, max_retries=0), model="test-model", provider=PROVIDERS[provider])


@pytest.fixture
def fake():
    return FakeOpenAI()
