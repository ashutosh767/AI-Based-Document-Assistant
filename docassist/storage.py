"""Uploaded files and page previews, kept on disk outside the web root."""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import settings

FILES = settings.data_dir / "documents"


def _folder(document_id: str) -> Path:
    if not document_id.isalnum():  # ids are generated here, but never trust a path
        raise ValueError("Bad document id")
    return FILES / document_id[:2] / document_id


def save_original(document_id: str, data: bytes) -> None:
    folder = _folder(document_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    (folder / "original").write_bytes(data)


def original_path(document_id: str) -> Path:
    return _folder(document_id) / "original"


def preview_path(document_id: str, number: int) -> Path:
    return _folder(document_id) / f"page-{number}.jpg"


def save_previews(document_id: str, images: dict[int, bytes]) -> None:
    folder = _folder(document_id)
    if not folder.is_dir():  # deleted while it was being processed
        return
    for number, data in images.items():
        preview_path(document_id, number).write_bytes(data)


def delete(document_id: str) -> None:
    shutil.rmtree(_folder(document_id), ignore_errors=True)
