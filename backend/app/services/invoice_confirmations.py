"""Invoice approvals are immutable plans. Execute each item in one transaction."""

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import AppException
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.invoice_batch import InvoiceBatch, InvoiceBatchItem
from app.models.invoice_confirmation import InvoiceConfirmation, InvoiceReceipt
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher
from app.services.document_drafts import create_document_draft, require_draft_maker
from app.services.invoice_files import attachment_unchanged, verified_source
from app.services.invoice_jobs import Factory, enqueue_job
from app.services.invoice_review import draft_request, refresh_batch, verify_item
from app.services.invoice_rules import digest
from app.services.voucher_numbering import lock_period_for_write
from app.services.voucher_validation import AUXILIARIES

PREVIEW_TTL = timedelta(minutes=15)
EXECUTION_TTL = timedelta(minutes=30)
EXECUTION_EXPIRED = "授权执行已超时，请重新预览并确认"


def now() -> datetime:
    return datetime.now(timezone.utc)


def utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _audit(db, approval, action, **details):
    db.add(AuditLog(
        user_id=approval.owner_id, resource_type="invoice_confirmations",
        resource_id=approval.id, action=action,
        new_values={"batch_id": str(approval.batch_id), "digest": approval.snapshot_digest, **details},
    ))


def _scope(batch: InvoiceBatch) -> dict:
    return {
        "owner_id": str(batch.owner_id), "batch_id": str(batch.id), "period_id": str(batch.period_id),
        "context_digest": digest(batch.context),
    }


def _auxiliary_key(ref: dict) -> tuple[str, UUID]:
    # verify_item has validated exactly one typed archive reference per auxiliary.
    kind = ref["aux_type"]
    field, _ = AUXILIARIES[kind]
    return kind, UUID(str(ref[field + "_id"]))


async def _auxiliary_labels(db, entries: list[dict]) -> dict:
    """Freeze each archive identity and displayed label, including a rename back."""
    requested: dict[str, set[UUID]] = {}
    for entry in entries:
        for ref in entry.get("auxiliaries", []):
            kind, archive_id = _auxiliary_key(ref)
            requested.setdefault(kind, set()).add(archive_id)

    labels = {}
    for kind in sorted(requested):
        _, model = AUXILIARIES[kind]
        rows = (await db.execute(
            select(model.id, model.code, model.name, model.updated_at)
            .where(model.id.in_(requested[kind]), model.is_enabled.is_(True))
            .order_by(model.id).with_for_update(read=True)
        )).all()
        if len(rows) != len(requested[kind]) or any(not r.code.strip() or not r.name.strip() for r in rows):
            raise HTTPException(409, f"{kind}辅助核算档案不存在、已禁用或信息不完整")
        for row in rows:
            labels[kind, row.id] = {
                "code": row.code, "name": row.name, "updated_at": utc(row.updated_at).isoformat(),
            }
    return labels


async def _item_plan(db, batch, item) -> dict:
    """Validate the exact evidence and also bind resolved IDs to displayed codes."""
    await verify_item(db, batch, item)
    accounts = {a.code: a for a in await db.scalars(
        select(Account).where(Account.code.in_({e["account_code"] for e in item.entries}))
        .order_by(Account.id).with_for_update(read=True).execution_options(populate_existing=True)
    )}
    labels = await _auxiliary_labels(db, item.entries)
    entries = []
    for entry in item.entries:
        account = accounts[entry["account_code"]]
        line = {**entry, "account_id": str(account.id), "account_name": account.name,
                "account_version": utc(account.updated_at).isoformat()}
        if entry.get("auxiliaries"):
            line["auxiliaries"] = [
                {**ref, **labels[_auxiliary_key(ref)]} for ref in entry["auxiliaries"]
            ]
        entries.append(line)
    return {
        "item_id": str(item.id), "document_id": str(item.document_id), "file_name": item.file_name,
        "invoice_no": item.fields["invoice_no"], "issue_date": item.fields["issue_date"],
        "voucher_date": item.fields["voucher_date"], "total_amount": item.fields["total_amount"],
        "basis": item.evidence.get("basis"), "entries": entries,
        "version": item.version - (1 if item.status == "generating" else 0),
        "review_digest": digest([item.fields, item.decision, item.evidence]),
    }


def _totals(plans: list[dict]) -> dict:
    gross = sum(Decimal(plan["total_amount"]) for plan in plans)
    debit = sum(Decimal(e["debit_amount"]) for plan in plans for e in plan["entries"])
    credit = sum(Decimal(e["credit_amount"]) for plan in plans for e in plan["entries"])
    if debit != credit or gross != debit or gross <= 0:
        raise HTTPException(409, "票面金额与借贷合计不一致")
    return {
        "total_amount": f"{gross:.2f}", "total_debit": f"{debit:.2f}", "total_credit": f"{credit:.2f}",
    }


async def _reviewed(db, batch, ids: list[UUID]) -> tuple[list[InvoiceBatchItem], dict]:
    if batch.status != "review":
        raise HTTPException(409, "请等待批次核对结束，不可重复生成")
    items = list(await db.scalars(
        select(InvoiceBatchItem).where(
            InvoiceBatchItem.batch_id == batch.id, InvoiceBatchItem.id.in_(ids),
        ).order_by(InvoiceBatchItem.id).with_for_update()
    ))
    if len(items) != len(ids) or any(i.status != "ready" for i in items):
        raise HTTPException(409, "请仅选择当前批次可制单的票据，不可重复选择")
    try:
        plans = [await _item_plan(db, batch, i) for i in items]
    except HTTPException as exc:
        if exc.status_code == 409:
            # A stale proposal must disappear from the ready list. No approval
            # or job has been created at this point in either API call.
            await refresh_batch(db, batch)
            await db.commit()
        raise
    return items, {**_scope(batch), "batch_version": batch.version, "items": plans, **_totals(plans)}


async def preview(db: AsyncSession, batch: InvoiceBatch, ids: list[UUID]) -> dict:
    """Caller holds the owner-scoped batch lock. No voucher or job is allocated."""
    # A fresh preview can acknowledge a changed label without editing the
    # underlying reference. Re-run every check before showing the new label.
    if batch.status == "review":
        pending = await db.scalars(select(InvoiceBatchItem.issues).where(
            InvoiceBatchItem.batch_id == batch.id, InvoiceBatchItem.id.in_(ids),
            InvoiceBatchItem.status == "review",
        ))
        if any(issues and issues[0]["code"] == "AUXILIARY_CHANGED" for issues in pending):
            await refresh_batch(db, batch)
    _, snapshot = await _reviewed(db, batch, ids)
    approval = InvoiceConfirmation(
        batch_id=batch.id, owner_id=batch.owner_id, snapshot=snapshot,
        snapshot_digest=digest(snapshot), expires_at=now() + PREVIEW_TTL,
    )
    db.add(approval)
    await db.flush()
    _audit(db, approval, "PREVIEW_INVOICE_DRAFTS", count=len(ids))
    return {"id": approval.id, "expires_at": approval.expires_at, **snapshot}


async def confirmation(db, batch, confirmation_id, *, lock=False) -> InvoiceConfirmation:
    query = select(InvoiceConfirmation).where(
        InvoiceConfirmation.id == confirmation_id, InvoiceConfirmation.batch_id == batch.id,
        InvoiceConfirmation.owner_id == batch.owner_id,
    )
    approval = await db.scalar(query.with_for_update() if lock else query)
    if not approval:
        raise HTTPException(404, "未找到当前批次的确认记录")
    return approval


async def receipt_response(db, approval) -> dict:
    rows = await db.execute(
        select(InvoiceReceipt, Voucher.id, Voucher.deleted_at)
        .outerjoin(Voucher, Voucher.id == InvoiceReceipt.voucher_id)
        .where(InvoiceReceipt.confirmation_id == approval.id).order_by(InvoiceReceipt.item_id)
    )
    return {
        "id": approval.id, "status": approval.status, "expires_at": utc(approval.expires_at),
        "confirmed_at": utc(approval.confirmed_at) if approval.confirmed_at else None,
        "items": [{
            "item_id": r.item_id, "status": r.status, "error": r.error,
            "voucher_id": r.voucher_id, "voucher_no": r.voucher_no,
            "deleted": bool(r.voucher_id and (not voucher_id or deleted_at)),
        } for r, voucher_id, deleted_at in rows],
    }


async def confirm(db: AsyncSession, batch: InvoiceBatch, confirmation_id: UUID, key: str) -> dict:
    """Serialize confirmations on the batch and claim the items with the outbox."""
    approval = await confirmation(db, batch, confirmation_id, lock=True)
    if approval.confirmed_at:
        if key != approval.idempotency_key:
            raise HTTPException(409, "该确认单已使用，请查看处理结果")
        return await receipt_response(db, approval)
    if not Settings().INVOICE_BATCH_WRITE_ENABLED:
        raise HTTPException(403, "批量创建凭证草稿未启用")
    if await db.scalar(select(InvoiceConfirmation.id).where(
        InvoiceConfirmation.batch_id == batch.id, InvoiceConfirmation.idempotency_key == key,
    )):
        raise HTTPException(409, "请勿复用其他确认单的请求标识")
    if approval.status != "preview" or utc(approval.expires_at) <= now():
        raise HTTPException(409, "确认单已失效，请重新预览")
    if digest(approval.snapshot) != approval.snapshot_digest or batch.version != approval.snapshot["batch_version"]:
        raise HTTPException(409, "批次已变更，请重新预览")
    ids = [UUID(plan["item_id"]) for plan in approval.snapshot["items"]]
    items, current = await _reviewed(db, batch, ids)
    if digest(current) != approval.snapshot_digest:
        # Item IDs have already been checked against the immutable snapshot.
        original = {p["item_id"]: p for p in approval.snapshot["items"]}
        for item, plan in zip(items, current["items"], strict=True):
            previous = original[plan["item_id"]]
            if ([e.get("auxiliaries") for e in previous["entries"]]
                    != [e.get("auxiliaries") for e in plan["entries"]]):
                item.status = "review"
                item.issues = [{"code": "AUXILIARY_CHANGED", "message": "辅助核算档案已变更，请重新核对"}]
                item.version += 1
        approval.status = "stale"
        batch.version += 1
        _audit(db, approval, "STALE_INVOICE_PREVIEW")
        await db.commit()
        raise HTTPException(409, "制单内容已变更，请重新预览")
    confirmed_at = now()
    if utc(approval.expires_at) <= confirmed_at:
        raise HTTPException(409, "确认单已失效，请重新预览")

    approval.confirmed_at, approval.idempotency_key = confirmed_at, key
    approval.status = batch.status = "generating"
    batch.version += 1
    for item in items:
        item.version += 1
        item.status = "generating"
        item.error = None
        db.add(InvoiceReceipt(confirmation_id=approval.id, item_id=item.id))
        await enqueue_job(
            db, kind="generate", batch_id=batch.id, item_id=item.id,
            payload={"confirmation_id": str(approval.id)}, key=f"generate:{approval.id}:{item.id}",
        )
    _audit(db, approval, "CONFIRM_INVOICE_DRAFTS", count=len(items), total=current["total_amount"])
    result = await receipt_response(db, approval)
    # Enqueuing may have waited on locks. Expiry must roll back the entire
    # outbox and approval transaction before the endpoint acknowledges it.
    if utc(approval.expires_at) <= now():
        raise HTTPException(409, "确认单已失效，请重新预览")
    return result


async def _pending(db, approval, item_id=None):
    query = (
        select(InvoiceReceipt, InvoiceBatchItem)
        .join(InvoiceBatchItem, InvoiceBatchItem.id == InvoiceReceipt.item_id)
        .where(
            InvoiceReceipt.confirmation_id == approval.id, InvoiceReceipt.status == "pending",
            InvoiceBatchItem.batch_id == approval.batch_id, InvoiceBatchItem.status == "generating",
        ).order_by(InvoiceReceipt.item_id).with_for_update()
    )
    if item_id is not None:
        query = query.where(InvoiceReceipt.item_id == item_id)
    return (await db.execute(query)).tuples().all()


async def cancel_generation(db, batch) -> None:
    """Under the batch lock, stop just the remaining work and keep every success."""
    approval = await db.scalar(select(InvoiceConfirmation).where(
        InvoiceConfirmation.batch_id == batch.id, InvoiceConfirmation.status == "generating",
    ).with_for_update())
    if approval:
        for receipt, _ in await _pending(db, approval):
            receipt.status = "cancelled"
        approval.status = "cancelled"
        _audit(db, approval, "CANCEL_INVOICE_DRAFTS")


async def _settle(db, batch, approval) -> None:
    batch.version += 1
    await db.flush()
    states = set(await db.scalars(select(InvoiceReceipt.status).where(
        InvoiceReceipt.confirmation_id == approval.id,
    )))
    if "pending" in states:
        return
    approval.status = "completed" if states == {"generated"} else ("partial" if "generated" in states else "failed")
    unprocessed = await db.scalar(select(InvoiceBatchItem.id).where(
        InvoiceBatchItem.batch_id == batch.id,
        InvoiceBatchItem.status.not_in(("generated", "excluded")),
    ).limit(1))
    batch.status = "review" if unprocessed else "completed"


def _flag(db, approval, receipt, item, reason):
    item.status = receipt.status = "review"
    item.error = receipt.error = reason[:255]
    item.issues = [{"code": "GENERATION_REVIEW", "message": item.error}]
    item.version += 1
    _audit(db, approval, "INVOICE_DRAFT_REVIEW", item_id=str(item.id), reason=item.error)


async def _attachment(factory, batch_id, item_id, approval_id):
    async with factory() as db:
        source = (await db.execute(
            select(OriginalDocument.storage_key, OriginalDocument.file_size)
            .join(InvoiceBatchItem, OriginalDocument.id == InvoiceBatchItem.document_id)
            .join(InvoiceReceipt, InvoiceReceipt.item_id == InvoiceBatchItem.id)
            .where(
                InvoiceBatchItem.batch_id == batch_id, InvoiceBatchItem.id == item_id,
                InvoiceReceipt.confirmation_id == approval_id, InvoiceReceipt.status == "pending",
            )
        )).one_or_none()
    if source:
        checked = await asyncio.to_thread(verified_source, source.storage_key, source.file_size)
        if checked:
            return checked.name, checked.revision


async def _execute(factory: Factory, batch_id, item_id, payload, *, failed=False):
    """Each job locks its batch before its receipt. A replay sees no pending row."""
    if item_id is None:
        raise ValueError("Invoice generation requires an item")
    approval_id = UUID(payload["confirmation_id"])
    root = Path(Settings().UPLOAD_DIR) / "original_documents"
    verified = None if failed else await _attachment(factory, batch_id, item_id, approval_id)
    async with factory.begin() as db:
        batch = await db.scalar(select(InvoiceBatch).where(InvoiceBatch.id == batch_id).with_for_update())
        if not batch or batch.status != "generating":
            return
        approval = await confirmation(db, batch, approval_id, lock=True)
        if approval.status != "generating" or not approval.confirmed_at:
            return
        pending = await _pending(db, approval, item_id)
        if not pending:
            return
        receipt, item = pending[0]
        db.info["audit_user_id"] = approval.owner_id
        if failed:
            _flag(db, approval, receipt, item, "生成重试已用尽，请核对后重新确认")
        else:
            await _generate(db, batch, approval, receipt, item, root, verified)
        await _settle(db, batch, approval)


async def _generate(db, batch, approval, receipt, item, root, verified):
    settings = Settings()
    snapshot = approval.snapshot
    deadline = utc(approval.confirmed_at) + EXECUTION_TTL
    try:
        if not settings.INVOICE_BATCH_ENABLED or not settings.INVOICE_BATCH_WRITE_ENABLED:
            raise HTTPException(403, "批量创建草稿已暂停")
        if now() >= deadline:
            raise HTTPException(409, EXECUTION_EXPIRED)
        if digest(snapshot) != approval.snapshot_digest or any(snapshot[k] != v for k, v in _scope(batch).items()):
            raise HTTPException(409, "本批确认内容已变更，请重新核对")
        period = await lock_period_for_write(db, batch.period_id)
        if not period or period.status != "open":
            raise HTTPException(409, "会计期间已关闭，请核对剩余票据")
        await require_draft_maker(db, approval.owner_id)
        if now() >= deadline:
            raise HTTPException(409, EXECUTION_EXPIRED)
    except HTTPException as exc:
        for pending_receipt, pending_item in await _pending(db, approval):
            _flag(db, approval, pending_receipt, pending_item, exc.detail)
        return

    plan = next(p for p in snapshot["items"] if p["item_id"] == str(item.id))
    try:
        # A duplicate may only be discovered after numbering. Roll back the
        # voucher and its audit writes before recording the review outcome.
        async with db.begin_nested():
            if await _item_plan(db, batch, item) != plan:
                raise HTTPException(409, "制单内容已变化，请重新核对")
            document = await db.get(OriginalDocument, item.document_id)
            if not document or not attachment_unchanged(root, document.storage_key, verified):
                raise HTTPException(409, "原票文件缺失或内容已变化，请重新核对")
            voucher = await create_document_draft(
                db, item.document_id, approval.owner_id, draft_request(batch, item),
                entries=plan["entries"],
                expected_updated_at=datetime.fromisoformat(item.evidence["document_updated_at"]),
            )
            if now() >= deadline:
                raise HTTPException(409, EXECUTION_EXPIRED)
    except (HTTPException, AppException) as exc:
        if exc.status_code >= 500:
            raise
        if now() >= deadline:
            for pending_receipt, pending_item in await _pending(db, approval):
                _flag(db, approval, pending_receipt, pending_item, EXECUTION_EXPIRED)
            return
        _flag(db, approval, receipt, item, exc.detail if isinstance(exc, HTTPException) else exc.message)
        return

    receipt.status = item.status = "generated"
    receipt.voucher_id = item.voucher_id = voucher.id
    receipt.voucher_no = item.voucher_no = voucher.voucher_no
    item.version += 1
    _audit(db, approval, "INVOICE_DRAFT_CREATED", item_id=str(item.id),
           document_id=str(item.document_id), voucher_id=str(voucher.id), voucher_no=voucher.voucher_no)


async def generate_handler(factory, batch_id, item_id, payload):
    await _execute(factory, batch_id, item_id, payload)


async def generate_failed(factory, batch_id, item_id, payload):
    await _execute(factory, batch_id, item_id, payload, failed=True)
