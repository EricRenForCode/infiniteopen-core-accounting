"""Recompute a review from evidence, human decisions and current ledger data."""

from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.invoice_ocr import FIELD_KEYS, LABELS, MONEY_FIELDS, normalize_field
from app.models.invoice_batch import InvoiceBatch, InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.schemas.original_document import CreateVoucherDraftRequest
from app.services.document_drafts import validate_document_draft
from app.services.invoice_matches import duplicate_issues, find_matches, match_signature
from app.services.invoice_rules import propose
from app.services.voucher_numbering import lock_period_for_write

BUSY = {"pending", "uploaded", "processing"}
CHECKABLE = {"recognized", "review", "ready"}
MANUAL_OCR_CODES = {"OCR_UNAVAILABLE", "OCR_EMPTY"}
SOFT_OCR_CODES = {"OCR_FIELD", "OCR_SCORE", "AMOUNT_MISMATCH"}
PROPOSAL_KEYS = ("basis", "company_version", "rule_id", "rule_version", "template_id", "template_version")


def _utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def unchanged(doc: OriginalDocument | None, item: InvoiceBatchItem) -> bool:
    stamp = item.evidence.get("document_updated_at")
    return bool(doc and stamp and doc.status not in {"voucher_created", "archived"}
                and not doc.voucher_id and _utc(doc.updated_at) == _utc(datetime.fromisoformat(stamp)))


async def save_document(db: AsyncSession, doc: OriginalDocument, item: InvoiceBatchItem) -> None:
    """Mirror corrected identity to the original for all existing duplicate checks.

    Never expose batch proposals as approved single-document entries. Keep the
    reviewed batch, not editable original-document JSON, as their source.
    """
    fields = item.fields
    doc.issue_date = date.fromisoformat(fields["issue_date"]) if fields.get("issue_date") else None
    for key in MONEY_FIELDS:
        setattr(doc, key, Decimal(fields[key]) if fields.get(key) else None)
    for key in ("invoice_no", "summary", "counterparty_name"):
        setattr(doc, key, fields.get(key))
    doc.status = "needs_review"
    doc.recognized_fields = {
        "batch_id": str(item.batch_id), "fields": fields, "suggested_entries": [],
    }
    await db.flush()
    item.evidence = {**item.evidence, "document_updated_at": doc.updated_at.isoformat()}


def field_issues(item: InvoiceBatchItem) -> list[dict]:
    """Re-run checks after each correction. An edit acknowledges only those fields."""
    fields = item.fields
    reviewed = item.decision.get("reviewed_fields", [])
    issues = []
    for issue in item.evidence.get("ocr_issues", []):
        code = issue["code"]
        if code in MANUAL_OCR_CODES and item.evidence.get("pages") == 1 and reviewed:
            continue
        if code not in SOFT_OCR_CODES:
            issues.append(issue)
        elif code == "OCR_SCORE" and issue.get("field") not in reviewed:
            issues.append(issue)
    for key in FIELD_KEYS:
        if key == "invoice_code" and len(fields.get("invoice_no", "")) == 20 and not fields.get(key):
            continue
        if not normalize_field(key, fields.get(key)):
            issues.append({"code": "OCR_FIELD", "field": key, "message": f"请核对{LABELS[key]}"})
    if not any(i["code"] == "OCR_FIELD" and i.get("field") in MONEY_FIELDS for i in issues):
        net, tax, total = (Decimal(fields[key]) for key in MONEY_FIELDS)
        if net + tax != total:
            issues.append({"code": "AMOUNT_MISMATCH", "message": "不含税金额与税额之和不等于价税合计"})
    return issues


def draft_request(batch: InvoiceBatch, item: InvoiceBatchItem) -> CreateVoucherDraftRequest:
    fields = item.fields
    return CreateVoucherDraftRequest(
        period_id=batch.period_id, issue_date=fields["issue_date"],
        voucher_date=fields["voucher_date"], confirm_date_change=fields.get("confirm_date_change", False),
    )


async def _assess(db, batch, item, doc, matches) -> tuple[list, list, dict]:
    evidence = {k: v for k, v in item.evidence.items() if k not in PROPOSAL_KEYS}
    if not unchanged(doc, item):
        return [{"code": "DOCUMENT_CHANGED", "message": "原件已变更、被删除或已关联，请核对原件"}], [], evidence
    evidence["match_signature"] = match_signature(matches)
    issues = duplicate_issues(matches, item.decision)
    issues += field_issues(item)
    if item.decision.get("entries_stale"):
        issues.append({
            "code": "ENTRIES_STALE",
            "message": "票面信息已修改，请按新金额、税额和用途重新核对分录及科目",
        })
    if not item.fields.get("total_amount"):
        return issues, [], evidence
    context = {**batch.context, **item.decision}
    proposal = await propose(db, item.fields, context)
    for key in PROPOSAL_KEYS:
        if proposal.get(key) is not None:
            evidence[key] = proposal[key]
    issues.extend(proposal.get("issues", []))
    entries = proposal.get("entries", [])
    if not entries and not issues:
        issues.append({"code": "NO_ENTRIES", "message": "请补齐业务信息或指定凭证模板"})
    if entries and item.fields.get("issue_date"):
        try:
            await validate_document_draft(
                db, doc.id, batch.owner_id, draft_request(batch, item), entries=entries,
                expected_updated_at=datetime.fromisoformat(item.evidence["document_updated_at"]),
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            issues.append({"code": "INVALID_DRAFT", "message": exc.detail})
    return issues, entries, evidence


async def _items(db, batch) -> list[InvoiceBatchItem]:
    return list(await db.scalars(
        select(InvoiceBatchItem).where(InvoiceBatchItem.batch_id == batch.id).order_by(InvoiceBatchItem.id)
    ))


async def refresh_batch(db: AsyncSession, batch: InvoiceBatch) -> None:
    """Called with batch lock. Never leave reviewable rows while files are settling."""
    if batch.status in {"uploading", "cancelled", "generating"}:
        return
    await db.flush()
    items = await _items(db, batch)
    if any(i.status in BUSY for i in items):
        return
    await lock_period_for_write(db, batch.period_id)
    candidates = [i for i in items if i.status in CHECKABLE]
    docs = {d.id: d for d in await db.scalars(
        select(OriginalDocument).where(OriginalDocument.id.in_([i.document_id for i in candidates]))
        .order_by(OriginalDocument.id).with_for_update().execution_options(populate_existing=True)
    )}
    matches = await find_matches(db, list(docs.values()), items)
    changed = False
    for item in candidates:
        issues, entries, evidence = await _assess(
            db, batch, item, docs.get(item.document_id), matches.get(item.document_id, []),
        )
        state = "review" if issues else "ready"
        if (issues, entries, evidence, state) != (item.issues, item.entries, item.evidence, item.status):
            item.issues, item.entries, item.evidence, item.status = issues, entries, evidence, state
            item.version += 1
            changed = True
    status = "completed" if all(i.status in {"excluded", "generated"} for i in items) else "review"
    if changed or status != batch.status:
        batch.status = status
        batch.version += 1
    await db.flush()


async def verify_item(db: AsyncSession, batch: InvoiceBatch, item: InvoiceBatchItem) -> None:
    """Revalidate without modifying the preview. Never silently replace reviewed entries."""
    if (item.batch_id != batch.id or item.status not in {"ready", "generating"}
            or item.issues or not item.document_id or item.voucher_id):
        raise HTTPException(409, "仅可制单已完成核对且未生成的票据")
    items = await _items(db, batch)
    if any(i.status in BUSY | {"failed", "recognized"} for i in items):
        raise HTTPException(409, "请先完成全批识别，重试或暂缓失败项")
    await lock_period_for_write(db, batch.period_id)
    doc = await db.scalar(
        select(OriginalDocument).where(OriginalDocument.id == item.document_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    matches = await find_matches(db, [doc] if doc else [], items)
    issues, entries, evidence = await _assess(db, batch, item, doc, matches.get(item.document_id, []))
    if issues:
        raise HTTPException(409, issues[0]["message"])
    if entries != item.entries or evidence != item.evidence:
        raise HTTPException(409, "票据、重复项或规则已改变，请重新预览")
