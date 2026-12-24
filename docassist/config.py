from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _flag(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    return default if not raw else raw in ("1", "true", "yes", "on")


def _find_tesseract() -> str | None:
    """Explicit setting first, then a project-local copy, then PATH."""
    explicit = _env("TESSERACT_CMD")
    if explicit:
        return explicit
    local = ROOT / ".tesseract" / "bin" / "tesseract"
    if local.exists():
        os.environ.setdefault("TESSDATA_PREFIX", str(ROOT / ".tesseract" / "share" / "tessdata"))
        return str(local)
    return shutil.which("tesseract")


@dataclass(frozen=True)
class Settings:
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"), repr=False)
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL") or "gpt-6-luna")
    openai_effort: str = field(default_factory=lambda: _env("OPENAI_REASONING_EFFORT", "low"))
    # gemini_model is offered first; other free models are listed in llm.py.
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"), repr=False)
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL") or "gemini-3.5-flash-lite")
    secret_key: str = field(default_factory=lambda: _env("SECRET_KEY"), repr=False)
    openai_concurrency: int = field(default_factory=lambda: int(_env("OPENAI_MAX_CONCURRENCY") or 8))
    openai_timeout: float = field(default_factory=lambda: float(_env("OPENAI_TIMEOUT_SECONDS") or 30))
    date_order: str = field(default_factory=lambda: (_env("DATE_ORDER") or "DMY").upper())
    ocr_languages: str = field(default_factory=lambda: _env("OCR_LANGUAGES") or "eng")
    tesseract_cmd: str | None = field(default_factory=_find_tesseract)
    ocr_workers: int = field(default_factory=lambda: max(2, os.cpu_count() or 2))
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR") or ROOT / "data").resolve())
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL"), repr=False)
    # From Google Cloud Console; both are needed for the Google button to appear.
    google_client_id: str = field(default_factory=lambda: _env("GOOGLE_CLIENT_ID"))
    google_client_secret: str = field(default_factory=lambda: _env("GOOGLE_CLIENT_SECRET"), repr=False)
    # The site's address, e.g. https://docs.example.com. Blank uses the address being visited.
    public_url: str = field(default_factory=lambda: _env("PUBLIC_URL").rstrip("/"))
    allow_signup: bool = field(default_factory=lambda: _flag("ALLOW_SIGNUP", True))
    cookie_secure: bool = field(default_factory=lambda: _flag("COOKIE_SECURE", False))
    allowed_hosts: tuple[str, ...] = field(
        # Local names always work, so health checks do too.
        default_factory=lambda: ("localhost", "127.0.0.1", *filter(None, map(str.strip, _env("ALLOWED_HOSTS").split(","))))
    )
    session_days: int = 14
    # 0 keeps documents until the user deletes them.
    retention_days: int = field(default_factory=lambda: int(_env("RETENTION_DAYS") or 0))
    ai_daily_calls: int = field(default_factory=lambda: int(_env("AI_DAILY_CALLS") or 200))
    max_documents: int = field(default_factory=lambda: int(_env("MAX_DOCUMENTS_PER_USER") or 1000))
    workers: int = field(default_factory=lambda: int(_env("WORKERS") or 3))
    max_file_mb: int = 20
    max_pages: int = 30
    preview_pages: int = 5


settings = Settings()
