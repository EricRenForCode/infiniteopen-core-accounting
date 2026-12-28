"""Replay-safe worker handlers for invoice analysis and the whole-batch check."""

import asyncio
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

from sqlalchemy import select

from app.ai.invoice_ocr import recognize_invoice
from app.api.v1.invoice_batches import ensure_batch_actor, require_batch_enabled
from app.config import Settings
from app.models.invoice_batch import InvoiceBatch, InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.services.document_duplicates import storage_digest
from app.services.invoice_review import MANUAL_OCR_CODES, refresh_batch, save_document, unchanged
from app.services.invoice_rules import recommend
from app.services.voucher_numbering import lock_period_for_write


@dataclass(frozen=True)
class VerifiedInvoice:
    """Use the exact bytes that were verified, even if the file is replaced."""

    name: str
    suffix: str
    content: bytes

    def read_bytes(self) -> bytes:
        return self.content


def _verified_source(key: str, size: int) -> VerifiedInvoice | None:
    digest = storage_digest(key)
    settings = Settings()
    if not digest or not 0 < size <= settings.UPLOAD_MAX_BYTES:
        return None
    root = Path(settings.UPLOAD_DIR) / "original_documents"
    path = root / key
    try:
        if root.is_symlink():
            return None
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                return None
            content = stream.read(size + 1)
    except OSError:
        return None
    if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
        return None
    return VerifiedInvoice(key, path.suffix, content)


async def _processing(db, batch_id):
    batch = await db.scalar(select(InvoiceBatch).where(InvoiceBatch.id == batch_id).with_for_update())
    if not batch or batch.status != "processing":
        return None
    require_batch_enabled()
    await ensure_batch_actor(db, batch.owner_id)
    return batch


async def _target(db, batch_id, item_id, payload):
    batch = await _processing(db, batch_id)
    if not batch:
        return None
    item = await db.scalar(select(InvoiceBatchItem).where(
        InvoiceBatchItem.batch_id == batch.id, InvoiceBatchItem.id == item_id,
        InvoiceBatchItem.status.in_(("uploaded", "processing")),
        InvoiceBatchItem.version == payload["version"],
    ).with_for_update())
    if not item or item.decision or item.voucher_id:
        return None
    return batch, item


async def analyze_handler(factory, batch_id, item_id, payload):
    """Do not keep a session open while reading the image or contacting OCR."""
    async with factory.begin() as db:
        target = await _target(db, batch_id, item_id, payload)
        if not target:
            return
        batch, item = target
        doc = await db.get(OriginalDocument, item.document_id) if item.document_id else None
        if not unchanged(doc, item):
            item.status = "recognized"
            await refresh_batch(db, batch)
            return
        key, size = doc.storage_key, doc.file_size
        item.status = "processing"
        batch.version += 1

    source = await asyncio.to_thread(_verified_source, key, size)
    if source is None:
        result = {
            "source": "upload", "fields": {}, "evidence": {}, "pages": None, "count": None,
            "issues": [{"code": "FILE_INTEGRITY", "message": "原件缺失、非普通文件或内容已变化，请恢复原件后重试"}],
        }
    else:
        result = await recognize_invoice(source)
    fields = result["fields"]
    suggestion = {}
    if fields.get("summary"):
        async with factory() as db:
            suggestion = await recommend(db, fields)

    async with factory.begin() as db:
        target = await _target(db, batch_id, item_id, payload)
        if not target:
            return
        batch, item = target
        await lock_period_for_write(db, batch.period_id)
        doc = await db.scalar(select(OriginalDocument).where(
            OriginalDocument.id == item.document_id,
        ).with_for_update())
        item.version += 1
        batch.version += 1
        item.status = "recognized"
        if unchanged(doc, item):
            item.fields = {**fields, "voucher_date": fields.get("issue_date")}
            item.evidence = {
                **item.evidence, "source": result["source"], "ocr_fields": result["evidence"],
                "ocr_issues": result["issues"], "pages": result["pages"], "count": result["count"],
                "invoice_type": result.get("type"), "recommendation": suggestion,
            }
            if any(i["code"] in MANUAL_OCR_CODES | {"FILE_INTEGRITY"} for i in result["issues"]):
                item.status, item.issues = "failed", result["issues"]
                item.error = item.issues[0]["message"]
            else:
                await save_document(db, doc, item)
        await refresh_batch(db, batch)


async def refresh_handler(factory, batch_id, item_id, payload):
    async with factory.begin() as db:
        batch = await _processing(db, batch_id)
        if batch:
            await refresh_batch(db, batch)
