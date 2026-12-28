"""One source document → one draft, within the caller's transaction.

No OCR, external calls or transaction boundaries belong here. Call validation
again at creation time even when the same entries were previewed previously.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from app.core.security import get_user_permissions
from app.models.account import Account
from app.models.original_document import OriginalDocument
from app.models.period import Period
from app.models.user import User
from app.models.voucher import Voucher
from app.schemas.original_document import CreateVoucherDraftRequest
from app.schemas.voucher import VoucherEntrySchema
from app.services.document_duplicates import check_document_link
from app.services.voucher_numbering import lock_period_for_write, save_numbered_voucher
from app.services.voucher_validation import VoucherValidationError, new_voucher_entry, validate_voucher


@dataclass(frozen=True)
class DocumentDraft:
    period: Period
    document: OriginalDocument
    entries: list[VoucherEntrySchema]
    voucher_date: date


async def require_draft_maker(db: AsyncSession, user_id: UUID) -> None:
    """Re-read both user and role. A queued job cannot rely on a past JWT."""
    user = await db.scalar(
        select(User).join(User.role).options(contains_eager(User.role))
        .where(User.id == user_id).with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if not user or not user.is_enabled or "voucher:create" not in get_user_permissions(user):
        raise HTTPException(403, "当前操作人没有制单权限")


async def _original_date_request(
    db: AsyncSession, document_id: UUID,
) -> CreateVoucherDraftRequest:
    """Legacy requests can only use the unmodified issue date in its own month."""
    source = (await db.execute(
        select(OriginalDocument.issue_date).where(OriginalDocument.id == document_id)
    )).one_or_none()
    if source is None:
        raise HTTPException(404, "原始凭证不存在")
    day = source.issue_date
    if day is None:
        raise HTTPException(409, "缺少票据日期，请选择并确认凭证日期")
    period_id = await db.scalar(select(Period.id).where(
        Period.year == day.year, Period.month == day.month,
    ))
    if period_id is None:
        raise HTTPException(409, "票据所属期间不存在，请明确选择入账期间和凭证日期")
    return CreateVoucherDraftRequest(period_id=period_id, voucher_date=day, issue_date=day)


def _entry(
    raw: dict, row: int, accounts: dict[str, UUID], summary: str | None,
) -> VoucherEntrySchema:
    """Accept existing account codes and canonical, reviewed account IDs."""
    code = str(raw.get("account_code") or "").strip()
    if code and code not in accounts:
        raise HTTPException(409, f"第{row}行科目 {code} 不存在")
    fields = {
        **raw,
        "row_number": row,
        "account_id": raw.get("account_id", accounts.get(code)),
        "summary": raw.get("summary") or summary or "原始凭证入账",
    }
    # The legacy single-document editor can leave the unused side empty.
    # Never coerce a malformed amount into zero.
    for side in ("debit_amount", "credit_amount"):
        if fields.get(side) in (None, ""):
            fields[side] = 0
    try:
        entry = VoucherEntrySchema.model_validate(fields)
    except ValidationError as exc:
        raise HTTPException(409, f"第{row}行建议分录无效，请检查科目、摘要、金额、数量和辅助核算") from exc
    if code and accounts[code] != entry.account_id:
        raise HTTPException(409, f"第{row}行科目与编码不符，请重新核对")
    return entry


def _utc(value: datetime) -> datetime:
    # SQLite does not retain timezone information for UTC timestamps.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def validate_document_draft(
    db: AsyncSession, document_id: UUID, user_id: UUID, body: CreateVoucherDraftRequest | None,
    *, entries: list[dict] | None = None, expected_updated_at: datetime | None = None,
) -> DocumentDraft:
    """Check a proposed draft without allocating a voucher number or linking.

    Pass explicit entries and the reviewed source timestamp for batch work.
    The final identity lock and live-duplicate check belong to the write path.
    """
    body = body or await _original_date_request(db, document_id)
    period = await lock_period_for_write(db, body.period_id)
    if not period or period.status != "open":
        raise HTTPException(409, "会计期间未开放，请重新选择入账期间")
    doc = await db.scalar(
        select(OriginalDocument).where(OriginalDocument.id == document_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not doc:
        raise HTTPException(404, "原始凭证不存在")
    await require_draft_maker(db, user_id)
    if doc.voucher_id is not None or doc.status in ("voucher_created", "archived"):
        raise HTTPException(409, "该原始凭证已关联记账凭证或已归档")
    if expected_updated_at is not None and _utc(doc.updated_at) != _utc(expected_updated_at):
        raise HTTPException(409, "原始凭证已变更，请重新核对")
    if doc.issue_date != body.issue_date:
        raise HTTPException(409, "票据日期已变更，请刷新并核对后重试")
    if doc.issue_date != body.voucher_date and not body.confirm_date_change:
        raise HTTPException(409, "凭证日期与票据日期不同，请核对并确认后重试")

    if entries is not None and body.confirmed_duplicate_voucher_ids:
        raise HTTPException(409, "拆分入账须从单票入口核对")
    suggested = entries if entries is not None else (doc.recognized_fields or {}).get("suggested_entries")
    if not suggested or not isinstance(suggested, list) or not all(isinstance(e, dict) for e in suggested):
        raise HTTPException(409, "没有可用的建议分录，请先运行识别并校对")
    codes = {str(e["account_code"]).strip() for e in suggested if e.get("account_code")}
    accounts = dict((await db.execute(
        select(Account.code, Account.id).where(Account.code.in_(codes))
        .order_by(Account.id).with_for_update(read=True)
    )).tuples().all()) if codes else {}
    checked = [_entry(raw, i, accounts, doc.summary) for i, raw in enumerate(suggested, 1)]
    try:
        await validate_voucher(db, period, body.voucher_date, checked)
    except VoucherValidationError as exc:
        row = f"第{exc.row_number}行" if exc.row_number else ""
        raise HTTPException(409, f"{row}{exc}") from exc
    if entries is not None and doc.total_amount is not None:
        if sum(e.debit_amount for e in checked) != doc.total_amount:
            raise HTTPException(409, "分录金额与票据价税合计不一致")
    return DocumentDraft(period, doc, checked, body.voucher_date)


async def create_document_draft(
    db: AsyncSession, document_id: UUID, user_id: UUID, body: CreateVoucherDraftRequest | None,
    *, entries: list[dict] | None = None, expected_updated_at: datetime | None = None,
) -> Voucher:
    """Write a numbered draft and link. Roll back the transaction on any error."""
    plan = await validate_document_draft(
        db, document_id, user_id, body, entries=entries, expected_updated_at=expected_updated_at,
    )
    voucher = Voucher(
        date=plan.voucher_date, period_id=plan.period.id, attachments=1,
        status="draft", creator_id=user_id, source="document",
        entries=[new_voucher_entry(entry) for entry in plan.entries],
    )
    await save_numbered_voucher(db, plan.period, voucher)
    await check_document_link(
        db, plan.document, voucher.id, user_id, body.confirmed_duplicate_voucher_ids if body else [],
    )
    plan.document.voucher_id = voucher.id
    plan.document.status = "voucher_created"
    await db.flush()
    return voucher
