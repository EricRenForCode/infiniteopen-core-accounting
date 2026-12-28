"""Check source-document identity before linking it to a second live voucher."""

import asyncio
import hashlib
import re
import unicodedata
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import AppException
from app.models.audit import AuditLog
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher


def storage_name(content: bytes, suffix: str) -> str:
    # Keep each upload independent for deletion. The digest lives in a server-
    # generated key, outside the user-editable recognition data.
    return f"{uuid4().hex}-{hashlib.sha256(content).hexdigest()}{suffix}"


def invoice_key(number: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", number or "")
    return "".join(normalized.split()).casefold()


def _legacy_digest(key: str) -> str | None:
    """Compare existing files without renaming or updating historical records."""
    root = Path(Settings().UPLOAD_DIR) / "original_documents"
    path = root / key
    if path.name != key or path.is_symlink():
        return None
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def storage_digest(key: str) -> str | None:
    match = re.fullmatch(r"[0-9a-f]{32}-([0-9a-f]{64})\.[a-z0-9]+", key)
    return match[1] if match else None


async def content_key(key: str) -> str | None:
    if digest := storage_digest(key):
        return digest
    return await asyncio.to_thread(_legacy_digest, key)


async def _lock_identities(db: AsyncSession, invoice: str, digest: str | None) -> None:
    # Different uploads in different months cannot rely on the same period
    # or document row lock. Acquire transaction locks in a consistent order.
    if db.get_bind().dialect.name != "postgresql":
        return
    identities = [f"original-document:{name}:{value}" for name, value in (
        ("invoice", invoice), ("content", digest),
    ) if value]
    keys = {int.from_bytes(hashlib.sha256(s.encode()).digest()[:8], "big", signed=True) for s in identities}
    for key in sorted(keys):
        await db.execute(select(func.pg_advisory_xact_lock(cast(key, BigInteger))))


async def check_document_link(
    db: AsyncSession, doc: OriginalDocument, voucher_id: UUID, user_id: UUID,
    confirmed: list[UUID],
) -> None:
    """Call under the source row lock, before assigning its voucher_id.

    Attachments on the same voucher do not create a second accounting entry.
    Confirmation must cover exactly the live vouchers the maker reviewed.
    """
    invoice = invoice_key(doc.invoice_no)
    digest = await content_key(doc.storage_key)
    await _lock_identities(db, invoice, digest)

    candidates = []
    if invoice:
        candidates.append(or_(
            OriginalDocument.invoice_key == invoice,
            OriginalDocument.invoice_key.is_(None) & OriginalDocument.invoice_no.is_not(None),
        ))
    if digest:
        candidates.append(or_(
            OriginalDocument.content_key == digest,
            OriginalDocument.content_key.is_(None) & (OriginalDocument.file_size == doc.file_size),
        ))
    if not candidates:
        return
    # Use the same Unicode normalization on PostgreSQL and SQLite. Only legacy
    # files of the same byte length need to be read from storage.
    query = (
        select(
            OriginalDocument.invoice_no, OriginalDocument.storage_key, OriginalDocument.file_size,
            Voucher.id, Voucher.voucher_no, Voucher.date,
        )
        .join(Voucher, Voucher.id == OriginalDocument.voucher_id)
        .where(Voucher.deleted_at.is_(None), Voucher.id != voucher_id, or_(*candidates))
        .order_by(Voucher.date, Voucher.voucher_no)
    )
    matches = {}
    async for row in await db.stream(query):
        if row.id in matches:
            continue
        same_invoice = invoice and invoice == invoice_key(row.invoice_no)
        if not same_invoice and not (
            digest and doc.file_size == row.file_size and digest == await content_key(row.storage_key)
        ):
            continue
        matches[row.id] = {
            "voucher_id": str(row.id), "voucher_no": row.voucher_no, "date": row.date.isoformat(),
            "reason": "发票号相同" if same_invoice else "文件内容相同",
        }

    if matches.keys() != set(confirmed):
        if not matches:
            raise AppException(409, "DOCUMENT_REVIEW_STALE", "关联凭证已变更，请重新核对票据")
        numbers = "、".join(match["voucher_no"] for match in matches.values())
        raise AppException(
            409, "DOCUMENT_DUPLICATE", f"票据疑似重复，已关联凭证 {numbers}。请核实是否确需拆分入账。",
            {"matches": list(matches.values())},
        )
    if matches:
        db.add(AuditLog(
            action="CONFIRM_DOCUMENT_SPLIT", user_id=user_id,
            resource_type="original_documents", resource_id=doc.id,
            new_values={"voucher_id": str(voucher_id), "reviewed": list(matches.values())},
        ))
