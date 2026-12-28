"""Set-based duplicate preview including unlinked originals and other batches."""

import unicodedata
from collections import defaultdict
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice_batch import InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher
from app.services.document_duplicates import content_key, invoice_key


def _name(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _weak(doc: OriginalDocument) -> tuple | None:
    if doc.counterparty_name and doc.issue_date and doc.total_amount is not None:
        return _name(doc.counterparty_name), doc.issue_date.isoformat(), str(doc.total_amount)
    return None


async def find_matches(
    db: AsyncSession, documents: list[OriginalDocument], items: list[InvoiceBatchItem],
) -> dict[UUID, list[dict]]:
    """One candidate query per review. Only legacy same-size files need a disk read.

    Exclusion resolves a conflict within the current batch only. It must never
    hide a live voucher or suppress an earlier upload in another batch.
    """
    if not documents:
        return {}
    in_batch = {item.document_id: item for item in items}
    numbers, digests, weak = defaultdict(set), defaultdict(set), defaultdict(set)
    for doc in documents:
        if doc.invoice_no:
            numbers[invoice_key(doc.invoice_no)].add(doc.id)
        digest = doc.content_key or await content_key(doc.storage_key)
        if digest:
            digests[digest].add(doc.id)
        key = _weak(doc)
        if key:
            weak[key].add(doc.id)
    candidates = or_(
        OriginalDocument.invoice_key.in_(list(numbers)),
        and_(OriginalDocument.invoice_key.is_(None), OriginalDocument.invoice_no.is_not(None)),
        OriginalDocument.content_key.in_(list(digests)),
        and_(OriginalDocument.content_key.is_(None),
             OriginalDocument.file_size.in_({d.file_size for d in documents})),
        and_(OriginalDocument.issue_date.in_({d.issue_date for d in documents if d.issue_date}),
             OriginalDocument.total_amount.in_({d.total_amount for d in documents if d.total_amount})),
    )
    rows = await db.execute(
        select(OriginalDocument, Voucher.id, Voucher.voucher_no)
        .outerjoin(Voucher, and_(Voucher.id == OriginalDocument.voucher_id, Voucher.deleted_at.is_(None)))
        .where(candidates).order_by(OriginalDocument.id)
    )
    matches = defaultdict(list)
    for other, voucher_id, voucher_no in rows:
        peer = in_batch.get(other.id)
        if peer and peer.status == "excluded" and not voucher_id:
            continue
        number = invoice_key(other.invoice_no)
        digest = other.content_key or await content_key(other.storage_key)
        same_no, same_file = numbers.get(number, set()), digests.get(digest, set())
        clue = _weak(other)
        for source_id in (same_no | same_file | weak.get(clue, set())) - {other.id}:
            strong = source_id in same_no or source_id in same_file
            reason = ("文件内容相同" if source_id in same_file else
                      "发票号码相同" if strong else "销售方、日期和价税合计相同")
            matches[source_id].append({
                "document_id": str(other.id), "invoice_no": other.invoice_no, "reason": reason,
                "file_name": other.file_name, "voucher_id": str(voucher_id) if voucher_id else None,
                "voucher_no": voucher_no, "same_batch": peer is not None,
                # A split against a live voucher requires the existing single-document flow.
                "blocked": strong and (peer is not None or voucher_id is not None),
                "identity": [number, digest, list(clue) if clue else None],
            })
    return matches


def match_signature(matches: list[dict]) -> list:
    """Bind an exception to what was shown, not to a blanket ignore flag."""
    return [[m["document_id"], m["identity"], m["reason"],
             None if m["same_batch"] else m["voucher_id"]] for m in matches]


def duplicate_issues(matches: list[dict], decision: dict) -> list[dict]:
    if not matches:
        return []
    blocked = any(m["blocked"] for m in matches)
    if not blocked and decision.get("duplicate_matches") == match_signature(matches):
        return []
    if any(m["blocked"] and m["voucher_id"] for m in matches):
        message = "已有相同票据的凭证，请排除或在单票入口核对拆分"
    elif blocked:
        message = "本批存在同号或相同文件，请选择保留一张并排除其余副本"
    else:
        message = "疑似重复，请核对其他原件和凭证，确实不同须逐项说明"
    return [{
        "code": "DUPLICATE", "message": message, "blocked": blocked,
        "matches": [{k: v for k, v in m.items() if k != "identity"} for m in matches],
    }]
