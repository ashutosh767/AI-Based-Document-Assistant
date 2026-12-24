"""Background processing. Uploads return at once; workers in this process do the reading.

The database is the source of truth for the queue, so work interrupted by a
restart is picked up again.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select, update

from . import storage
from .ai import AI
from .config import settings
from .db import Document, User, now, session_scope
from .library import allowance_left, record_usage, refresh
from .llm import Meter, meter
from .ocr import DocumentError, OcrUnavailable
from .pipeline import process_document
from .schemas import Check

log = logging.getLogger("docassist.worker")


class Worker:
    def __init__(self, ai: AI):
        self.ai = ai
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        def recover() -> list[str]:
            with session_scope() as db:
                db.execute(update(Document).where(Document.status == "processing").values(status="queued"))
                return list(db.scalars(select(Document.id).where(Document.status == "queued").order_by(Document.created_at)))

        for document_id in await asyncio.to_thread(recover):
            self.queue.put_nowait(document_id)
        self._tasks = [asyncio.create_task(self._work()) for _ in range(settings.workers)]
        if settings.retention_days:
            self._tasks.append(asyncio.create_task(self._expire()))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def add(self, document_id: str) -> None:
        self.queue.put_nowait(document_id)

    async def _work(self) -> None:
        while True:
            document_id = await self.queue.get()
            try:
                await self._process(document_id)
            except Exception as exc:  # one bad document must not stop the worker
                log.error("Worker error on %s: %s", document_id, type(exc).__name__, exc_info=True)
            finally:
                self.queue.task_done()

    async def _process(self, document_id: str) -> None:
        def claim():
            with session_scope() as db:
                # The status check in the UPDATE means only one worker can win.
                won = db.execute(
                    update(Document)
                    .where(Document.id == document_id, Document.status == "queued")
                    .values(status="processing", error="")
                ).rowcount
                if not won:
                    return None
                doc = db.get(Document, document_id)
                llm = self.ai.for_user(db, doc.user_id)
                # The daily limit protects the server's key, not a person's own.
                return doc, llm, llm.own_key or allowance_left(db, doc.user_id)

        claimed = await asyncio.to_thread(claim)
        if not claimed:
            return
        doc, llm, allowed = claimed
        run, user_id = doc.run, doc.user_id
        used = Meter()
        meter.set(used)
        result, error = None, ""
        try:
            data = await asyncio.to_thread(storage.original_path(document_id).read_bytes)
            result = await process_document(data, doc.filename, llm, doc.requested_type, doc.use_ai and allowed)
            if doc.use_ai and llm.available and not allowed:
                result.notices.append(
                    Check(level="warning", message="Today's AI limit is used up, so only rules were applied.")
                )
            log.info("Processed %s in %s ms with %s AI calls", document_id, result.timings.total_ms, used.calls)
        except (DocumentError, OcrUnavailable) as exc:
            error = str(exc)
        except Exception as exc:
            # Log the type only: messages could contain document contents.
            log.error("Processing %s failed: %s", document_id, type(exc).__name__)
            error = "Something went wrong while reading this document."

        def finish() -> None:
            if result:
                storage.save_previews(document_id, {p.number: p.image for p in result.pages})
            with session_scope() as db:
                if db.get(User, user_id):
                    record_usage(db, user_id, used.calls, used.input_tokens, used.output_tokens)
                doc = db.get(Document, document_id)
                if doc is None or doc.run != run:  # deleted or reprocessed meanwhile
                    return
                if result is None:
                    doc.status, doc.error = "failed", error
                    return
                if doc.doc_type != result.doc_type:
                    doc.corrections = {}  # they belonged to a different set of fields
                doc.status, doc.doc_type = "done", result.doc_type
                doc.result = result.model_dump(mode="json")
                refresh(doc)

        await asyncio.to_thread(finish)

    async def _expire(self) -> None:
        while True:
            def sweep() -> list[str]:
                cutoff = now() - timedelta(days=settings.retention_days)
                with session_scope() as db:
                    old = list(db.scalars(select(Document).where(Document.created_at < cutoff)))
                    for doc in old:
                        db.delete(doc)
                    return [d.id for d in old]

            for document_id in await asyncio.to_thread(sweep):
                await asyncio.to_thread(storage.delete, document_id)
            await asyncio.sleep(3600)
