"""Voucher routes (§3.3) — full voucher lifecycle.

GET    /vouchers          — list with filtering
POST   /vouchers          — create voucher
GET    /vouchers/{id}     — detail with entries + auxiliaries
PUT    /vouchers/{id}     — update (draft or rejected)
DELETE /vouchers/{id}     — soft delete (draft or rejected)
POST   /vouchers/{id}/submit  — submit for review
POST   /vouchers/{id}/reject  — return for corrections
POST   /vouchers/{id}/audit   — approve
POST   /vouchers/{id}/unaudit — unaudit
POST   /vouchers/{id}/post    — post to ledger
POST   /vouchers/{id}/reverse — reverse voucher
GET    /vouchers/{id}/print   — print data
POST   /vouchers/import       — batch import (Excel)
GET    /vouchers/export       — batch export (Excel)
"""

import hashlib
import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, UploadFile
from sqlalchemy import func, inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.models.user import User
from app.models.voucher import Voucher, VoucherEntry, VoucherRejection
from app.models.period import Period
from app.models.account import Account
from app.models.auxiliary import EntryAuxiliary
from app.models.original_document import OriginalDocument
from app.schemas.common import PaginatedResponse
from app.schemas.voucher import (
    CreateVoucherRequest,
    ExportVoucherRequest,
    RejectVoucherRequest,
    UpdateVoucherRequest,
    VoucherEntryResponse,
    VoucherEntrySchema,
    VoucherFilters,
    VoucherListParams,
    VoucherPrintResponse,
    VoucherResponse,
)
from app.services.document_drafts import require_draft_maker
from app.services.document_duplicates import check_document_link
from app.services.voucher_export import XLSX, export_entries
from app.services.voucher_header import freeze_print_header, print_header
from app.services.voucher_numbering import (
    MAX_VOUCHER_NO_LENGTH,
    lock_period_for_write,
    save_numbered_voucher,
)
from app.services.voucher_validation import (
    AUXILIARIES,
    VoucherValidationError,
    load_accounts,
    new_voucher_entry,
    validate_date,
    validate_entry,
    validate_group,
    validate_voucher,
)

router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────

async def _invalidate_trial_balance_cache(period_id: str) -> None:
    """Invalidate cached trial-balance reports for a period after posting.

    Deletes keys matching `trial-balance:{period_id}*`. cache_delete_pattern
    swallows Redis errors, so failure never blocks the transaction.
    """
    from app.core.cache import cache_delete_pattern

    await cache_delete_pattern(f"trial-balance:{period_id}*")


def _entry_to_response(entry: VoucherEntry) -> VoucherEntryResponse:
    """Convert a VoucherEntry ORM object to response schema."""
    account = entry.account
    return VoucherEntryResponse(
        id=entry.id,
        row_number=entry.row_number,
        account_id=entry.account_id,
        account={
            "id": str(account.id),
            "code": account.code,
            "name": entry.account_name,
            "quantity_unit": entry.quantity_unit,
            "dc_type": account.dc_type,
            "is_quantity": bool(account.is_quantity),
            "aux_types": account.aux_types or [],
        } if account else None,
        summary=entry.summary,
        debit_amount=entry.debit_amount,
        credit_amount=entry.credit_amount,
        quantity=entry.quantity,
        price=entry.price,
        auxiliaries=[
            {
                "id": str(a.id),
                "aux_type": a.aux_type,
                "department": {"id": str(a.department_id), "name": a.department.name} if a.department else None,
                "individual": {"id": str(a.individual_id), "name": a.individual.name} if a.individual else None,
                "counterparty": {"id": str(a.counterparty_id), "name": a.counterparty.name} if a.counterparty else None,
                "project": {"id": str(a.project_id), "name": a.project.name} if a.project else None,
            }
            for a in (entry.auxiliaries or [])
        ],
    )


def _review_timestamp(value: datetime) -> datetime:
    # SQLite reads UTC timestamps without tzinfo. PostgreSQL returns an offset.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _review_version(v: Voucher) -> str:
    """Bind the decision to one review cycle, voucher, set of entries and originals.

    A line-only edit need not update its parent's timestamp. Include the line
    values and identities as read, with stable ordering across SQL queries.
    """
    def amount(value: Decimal | None) -> str | None:
        # A freshly written 10 and a reloaded 10.00 represent the same amount.
        return None if value is None else format(Decimal(str(value or 0)).normalize(), "f")

    def auxiliary_identity(aux: EntryAuxiliary) -> tuple:
        # A single archive ID can be corrected between preview and approval.
        refs = []
        for attr, _ in AUXILIARIES.values():
            archive_id = getattr(aux, attr + "_id")
            if archive_id is not None:
                archive = getattr(aux, attr)
                refs.append((attr, archive_id, archive.code if archive else None, archive.name if archive else None))
        return aux.id, aux.aux_type, refs

    entries = [
        (
            e.row_number, e.id, e.account_id, e.summary, amount(e.debit_amount), amount(e.credit_amount),
            amount(e.quantity), amount(e.price), e.account.code, e.account_name, e.quantity_unit,
            bool(e.account.is_quantity), sorted(e.account.aux_types or []),
            sorted(auxiliary_identity(a) for a in e.auxiliaries),
        )
        for e in v.entries
    ]
    snapshot = (
        v.id, v.voucher_no, v.period_id, v.date, v.status, _review_timestamp(v.updated_at),
        v.creator_id, v.creator_name, v.auditor_id, v.auditor_name, v.attachments, v.source, v.reversed_voucher_id,
        v.company_name_snapshot, v.currency_snapshot, sorted(entries), sorted(doc.id for doc in v.original_documents),
    )
    return hashlib.sha256(json.dumps(snapshot, default=str, separators=(",", ":")).encode()).hexdigest()


ReviewIfMatch = Annotated[str | None, Header(description='必填，填入预览凭证的 review_version，保留两侧双引号')]


def _require_review_version(voucher: Voucher, if_match: str | None) -> None:
    # Only a single, exact version is a review decision. Never accept "*".
    if not if_match:
        raise HTTPException(status_code=428, detail="缺少凭证版本，请重新加载并核对后再操作")
    if if_match != f'"{_review_version(voucher)}"':
        raise HTTPException(status_code=412, detail="凭证已变更，请重新加载并核对后再操作")


def _voucher_to_response(v: Voucher) -> VoucherResponse:
    """Convert a Voucher ORM object to response schema."""
    return VoucherResponse(
        id=v.id,
        review_version=_review_version(v),
        voucher_no=v.voucher_no,
        date=v.date,
        period_id=v.period_id,
        attachments=v.attachments,
        status=v.status,
        creator_id=v.creator_id,
        creator_name=v.creator_name,
        auditor_id=v.auditor_id,
        auditor_name=v.auditor_name,
        posted_at=v.posted_at,
        source=v.source,
        reversed_voucher_id=v.reversed_voucher_id,
        reversal_type=v.reversal_type,
        deleted_at=v.deleted_at,
        created_at=v.created_at,
        updated_at=v.updated_at,
        linked_document_ids=[doc.id for doc in v.original_documents],
        rejections=v.rejections,
        entries=[_entry_to_response(e) for e in (v.entries or [])],
    )


def _review_load_options():
    """Load the same identity fields for locked transitions and previews."""
    auxiliaries = selectinload(Voucher.entries).selectinload(VoucherEntry.auxiliaries)
    return (
        selectinload(Voucher.original_documents).load_only(OriginalDocument.id),
        selectinload(Voucher.creator).load_only(User.display_name),
        selectinload(Voucher.auditor).load_only(User.display_name),
        selectinload(Voucher.entries).selectinload(VoucherEntry.account),
        auxiliaries.selectinload(EntryAuxiliary.department),
        auxiliaries.selectinload(EntryAuxiliary.individual),
        auxiliaries.selectinload(EntryAuxiliary.counterparty),
        auxiliaries.selectinload(EntryAuxiliary.project),
    )


def _voucher_load_options():
    """List, detail and mutation responses must carry the same review data."""
    return (
        *_review_load_options(),
        selectinload(Voucher.rejections),
    )


async def _reload_voucher_full(db: AsyncSession, voucher_id) -> Voucher:
    """Reload a voucher with all relationships eager-loaded for serialization.

    Needed after mutations: `db.refresh()` does not load relationships, so
    serializing afterwards would trigger lazy IO and fail on async sessions.
    """
    result = await db.execute(
        select(Voucher)
        .options(*_voucher_load_options())
        .where(Voucher.id == voucher_id)
        .execution_options(populate_existing=True)
    )
    return result.unique().scalar_one()


async def _commit_review_change(db: AsyncSession, voucher: Voucher) -> VoucherResponse:
    """Read back the locked result and let commit failures surface before sending success."""
    if inspect(voucher).attrs.status.history.has_changes():
        # Mark a new cycle even on resubmission without any line changes,
        # including when the wall clock repeats a tick or moves backwards.
        previous = _review_timestamp(voucher.updated_at)
        voucher.updated_at = max(datetime.now(timezone.utc), previous + timedelta(microseconds=1))
    await db.flush()
    result = _voucher_to_response(await _reload_voucher_full(db, voucher.id))
    await db.commit()
    return result


async def _lock_voucher_for_transition(
    db: AsyncSession, voucher_id: UUID
) -> tuple[Voucher, Period]:
    """Lock the period first, then read the current voucher under its own lock.

    The first query only uses the voucher to locate its period. Never check
    status before the period wait, or reuse an identity-map snapshot afterwards.
    """
    period = await db.scalar(
        select(Period)
        .join(Voucher, Voucher.period_id == Period.id)
        .where(Voucher.id == voucher_id, Voucher.deleted_at.is_(None))
        .with_for_update(of=Period)
        .execution_options(populate_existing=True)
    )
    if period is None:
        raise HTTPException(status_code=404, detail="凭证不存在")

    voucher = await db.scalar(
        select(Voucher)
        .options(*_review_load_options())
        .where(
            Voucher.id == voucher_id,
            Voucher.period_id == period.id,
            Voucher.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if voucher is None:
        raise HTTPException(status_code=404, detail="凭证不存在")
    return voucher, period


async def _validate_draft(
    db: AsyncSession, period: Period, voucher_date: date,
    entries: list[VoucherEntrySchema] | list[VoucherEntry], *, reversal: bool = False,
) -> None:
    try:
        await validate_voucher(db, period, voucher_date, entries, reversal=reversal)
    except VoucherValidationError as exc:
        row = f"第{exc.row_number}行" if exc.row_number is not None else ""
        raise HTTPException(status_code=404 if exc.missing_account else 400, detail=f"{row}{exc}") from exc


async def _validate_locked_voucher(db: AsyncSession, voucher: Voucher, period: Period) -> None:
    try:
        await validate_voucher(
            db, period, voucher.date, voucher.entries, reversal=voucher.reversed_voucher_id is not None,
        )
    except VoucherValidationError as exc:
        row = f"第{exc.row_number}行" if exc.row_number is not None else ""
        raise HTTPException(status_code=409, detail=f"凭证 {voucher.voucher_no} {row}{exc}") from exc


def _filtered_query(query, params: VoucherFilters, reversed_voucher_id: UUID | None):
    """Filter at voucher level, so a matching summary returns the entire voucher."""
    query = query.where(Voucher.deleted_at.is_(None))
    if params.date_from:
        query = query.where(Voucher.date >= params.date_from)
    if params.date_to:
        query = query.where(Voucher.date <= params.date_to)
    if params.status:
        query = query.where(Voucher.status == params.status)
    if params.period_id:
        query = query.where(Voucher.period_id == params.period_id)
    if reversed_voucher_id is not None:
        query = query.where(Voucher.reversed_voucher_id == reversed_voucher_id)
    if params.keyword:
        query = query.where(
            Voucher.voucher_no.icontains(params.keyword, autoescape=True)
            | Voucher.entries.any(VoucherEntry.summary.icontains(params.keyword, autoescape=True))
        )
    sort_col = {
        "date": Voucher.date, "voucher_no": Voucher.voucher_no, "status": Voucher.status,
        "created_at": Voucher.created_at, "updated_at": Voucher.updated_at,
    }.get(params.sort, Voucher.date)
    return query.order_by(sort_col.desc() if params.order == "desc" else sort_col, Voucher.id)


@router.get("", response_model=PaginatedResponse[VoucherResponse])
async def list_vouchers(
    params: VoucherListParams = Depends(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    reversed_voucher_id: UUID | None = None,
    attachable_only: bool = False,
) -> PaginatedResponse[VoucherResponse]:
    """List vouchers with filtering, sorting, and pagination."""
    query = _filtered_query(select(Voucher), params, reversed_voucher_id)
    if attachable_only:
        query = query.where(
            Voucher.creator_id == current_user.id,
            Voucher.status.in_(("draft", "rejected")),
            Voucher.posted_at.is_(None),
            Voucher.period.has(Period.status == "open"),
        )
    total = await db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    offset = (params.page - 1) * params.page_size
    query = (
        query
        .options(*_voucher_load_options())
        .offset(offset)
        .limit(params.page_size)
    )
    result = await db.execute(query)
    vouchers = result.unique().scalars().all()

    items = [_voucher_to_response(v) for v in vouchers]

    return PaginatedResponse(
        items=items,
        total=total,
        page=params.page,
        page_size=params.page_size,
        pages=math.ceil(total / params.page_size) if total > 0 else 1,
    )


@router.post("", response_model=VoucherResponse, status_code=201)
async def create_voucher(
    body: CreateVoucherRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
) -> VoucherResponse:
    """Save a draft or submit immediately, without a second write request."""
    period = await lock_period_for_write(db, body.period_id)
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法创建凭证")

    # Serialize with offboarding even if the request authenticated earlier.
    await require_draft_maker(db, current_user.id)
    await _validate_draft(db, period, body.date, body.entries)
    voucher = Voucher(
        date=body.date,
        period_id=period.id,
        attachments=body.attachments,
        status="submitted" if body.submit_for_review else "draft",
        creator_id=current_user.id,
        creator_name_snapshot=current_user.display_name if body.submit_for_review else None,
        source="document" if body.original_document_id is not None else "manual",
        entries=[new_voucher_entry(entry) for entry in body.entries],
    )
    if body.submit_for_review:
        await freeze_print_header(db, voucher)
    await save_numbered_voucher(db, period, voucher)
    if body.original_document_id is not None:
        # Do not send a voucher for review if its supporting document failed
        # to attach. Keep the same voucher -> document lock order as deletion.
        doc = await db.scalar(
            select(OriginalDocument).where(OriginalDocument.id == body.original_document_id)
            .execution_options(populate_existing=True).with_for_update()
        )
        if doc is None:
            raise HTTPException(status_code=404, detail="原始凭证不存在")
        if doc.voucher_id is not None or doc.status in ("voucher_created", "archived"):
            raise HTTPException(status_code=409, detail="该原始凭证已关联记账凭证或已归档")
        if doc.issue_date != body.issue_date:
            raise HTTPException(status_code=409, detail="票据日期已变更，请刷新并核对后重试")
        if doc.issue_date != body.date and not body.confirm_date_change:
            raise HTTPException(status_code=409, detail="凭证日期与票据日期不同，请核对并确认后重试")
        await check_document_link(
            db, doc, voucher.id, current_user.id, body.confirmed_duplicate_voucher_ids,
        )
        doc.voucher_id = voucher.id
        doc.status = "voucher_created"
    return await _commit_review_change(db, voucher)


# Register the static URL before the single-segment voucher ID route.
@router.get("/export", response_class=Response, responses={200: {"content": {XLSX: {}}}})
async def export_vouchers(
    params: ExportVoucherRequest = Depends(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:export")),
    reversed_voucher_id: UUID | None = None,
) -> Response:
    """Download all matching entries, independent of the visible page or selection."""
    query = _filtered_query(select(VoucherEntry).join(VoucherEntry.voucher), params, reversed_voucher_id)
    contents = await export_entries(db, query)
    filename = f"vouchers-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.xlsx"
    return Response(contents, media_type=XLSX, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store",
    })


class VoucherDetailResponse(VoucherResponse):
    """An old reversed label may refer only to a discarded, unposted draft."""

    retry_deleted_reversal: bool = False


async def _reversal_links(db: AsyncSession, original_id: UUID):
    return (await db.execute(
        select(Voucher.id, Voucher.deleted_at, Voucher.status)
        .where(Voucher.reversed_voucher_id == original_id)
    )).all()


def _can_retry_deleted_reversal(linked) -> bool:
    # Do not infer retry eligibility from absence in the visible voucher list.
    return bool(linked) and all(
        v.deleted_at is not None and v.status in ("draft", "rejected") for v in linked
    )


async def _get_voucher_record(db: AsyncSession, voucher_id: UUID) -> Voucher:
    result = await db.execute(
        select(Voucher)
        .options(*_voucher_load_options())
        .where(Voucher.id == voucher_id, Voucher.deleted_at.is_(None))
    )
    voucher = result.unique().scalar_one_or_none()
    if not voucher:
        raise HTTPException(status_code=404, detail="凭证不存在")
    return voucher


@router.get("/{voucher_id}", response_model=VoucherDetailResponse, response_model_exclude_unset=True)
async def get_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> VoucherResponse:
    """Get voucher detail with entries and auxiliary核算 references."""
    voucher = await _get_voucher_record(db, voucher_id)
    detail = _voucher_to_response(voucher)
    if voucher.status == "reversed" and _can_retry_deleted_reversal(await _reversal_links(db, voucher.id)):
        return VoucherDetailResponse(**detail.model_dump(), retry_deleted_reversal=True)
    return detail


def _require_editable(voucher: Voucher, period: Period, user: User) -> None:
    if voucher.creator_id != user.id:
        raise HTTPException(status_code=403, detail="只能修改或提交自己创建的凭证")
    if voucher.status not in ("draft", "rejected") or voucher.posted_at is not None:
        raise HTTPException(status_code=409, detail="仅草稿和已退回的凭证可以修改或提交")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法修改或提交凭证")


@router.put("/{voucher_id}", response_model=VoucherResponse)
async def update_voucher(
    voucher_id: UUID,
    body: UpdateVoucherRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
) -> VoucherResponse:
    """Validate the complete resulting draft before replacing any entries."""
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    _require_editable(voucher, period, current_user)

    voucher_date = body.date or voucher.date
    if voucher.reversed_voucher_id is not None:
        if body.entries is not None:
            raise HTTPException(status_code=409, detail="全额冲销分录不可修改，请删除草稿后重新冲销")
        # The period is locked and the posted original's date is immutable.
        original_date = await db.scalar(select(Voucher.date).where(
            Voucher.id == voucher.reversed_voucher_id, Voucher.period_id == period.id,
            Voucher.deleted_at.is_(None),
        ))
        if original_date is None:
            raise HTTPException(status_code=409, detail="本期原凭证不存在，请核对冲销关联")
        _check_reversal_date(period, original_date, voucher_date)

    entries = body.entries if body.entries is not None else voucher.entries
    await _validate_draft(db, period, voucher_date, entries, reversal=voucher.reversed_voucher_id is not None)
    voucher.date = voucher_date
    voucher.status = "submitted" if body.submit_for_review else "draft"
    voucher.creator_name_snapshot = current_user.display_name if body.submit_for_review else None
    if body.submit_for_review:
        await freeze_print_header(db, voucher)
    if body.attachments is not None:
        voucher.attachments = body.attachments
    if body.entries is not None:
        # Both collections were eager-loaded under the voucher lock. ORM
        # delete-orphan cascades remove replaced auxiliaries before their entries.
        voucher.entries = [new_voucher_entry(entry) for entry in body.entries]

    return await _commit_review_change(db, voucher)


@router.delete("/{voucher_id}")
async def delete_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:delete:draft")),
    if_match: Annotated[str | None, Header()] = None,
) -> dict:
    """Soft-delete a draft or rejected voucher and release its source documents for review.

    Permission: voucher:delete:draft
    §7.1 constraint: posted vouchers are immutable — reject delete attempts.
    """
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    if voucher.status not in ("draft", "rejected") or voucher.posted_at is not None:
        raise HTTPException(status_code=409, detail="仅草稿和已退回的凭证可以删除")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法删除凭证")

    if voucher.creator_id != current_user.id:
        raise HTTPException(status_code=403, detail="只能删除自己创建的凭证")
    if if_match is not None:
        _require_review_version(voucher, if_match)

    voucher.deleted_at = datetime.now(timezone.utc)
    await db.execute(
        update(OriginalDocument)
        .where(OriginalDocument.voucher_id == voucher.id)
        .values(voucher_id=None, status="needs_review")
    )
    await db.commit()

    return {"message": "凭证已删除"}


@router.post("/{voucher_id}/submit", response_model=VoucherResponse)
async def submit_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
) -> VoucherResponse:
    """Submit an existing draft, including imported and reversal vouchers."""
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    _require_editable(voucher, period, current_user)
    await _validate_locked_voucher(db, voucher, period)
    voucher.status = "submitted"
    voucher.creator_name_snapshot = current_user.display_name
    await freeze_print_header(db, voucher)
    return await _commit_review_change(db, voucher)


def _require_reviewable(voucher: Voucher, period: Period, reviewer: User) -> None:
    if voucher.status != "submitted" or voucher.posted_at is not None:
        raise HTTPException(status_code=409, detail="只能审核或退回待审核状态的凭证")
    if voucher.creator_id == reviewer.id:
        raise HTTPException(status_code=403, detail="制单人不可审核或退回自己的凭证")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法审核或退回凭证")


@router.post("/{voucher_id}/reject", response_model=VoucherResponse)
async def reject_voucher(
    voucher_id: UUID,
    body: RejectVoucherRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:audit")),
) -> VoucherResponse:
    """Return to the maker and persist feedback in the same transaction."""
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    _require_reviewable(voucher, period, current_user)
    voucher.status = "rejected"
    voucher.creator_name_snapshot = None
    voucher.company_name_snapshot = voucher.currency_snapshot = None
    db.add(VoucherRejection(
        voucher_id=voucher.id,
        reviewer_id=current_user.id,
        reviewer_name=current_user.display_name or current_user.username,
        rejected_at=datetime.now(timezone.utc),
        reason=body.reason,
    ))
    return await _commit_review_change(db, voucher)


@router.post("/{voucher_id}/audit", response_model=VoucherResponse)
async def audit_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:audit")),
    if_match: ReviewIfMatch = None,
) -> VoucherResponse:
    """Approve a submitted voucher after checking the latest chart and entries."""
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    _require_reviewable(voucher, period, current_user)
    # Validation refreshes auxiliary identities under their shared row locks.
    await _validate_locked_voucher(db, voucher, period)
    _require_review_version(voucher, if_match)

    creator_name = voucher.creator_name
    if not (creator_name or "").strip() or not current_user.display_name.strip():
        raise HTTPException(status_code=409, detail="制单人或审核人姓名缺失，请先完善人员资料")
    if voucher.source == "document" and not await db.scalar(
        select(OriginalDocument.id).where(OriginalDocument.voucher_id == voucher.id).limit(1)
    ):
        raise HTTPException(status_code=409, detail="原始凭证关联缺失，请先核对附件")

    voucher.status = "audited"
    voucher.auditor_id = current_user.id
    await freeze_print_header(db, voucher)
    voucher.creator_name_snapshot = creator_name
    voucher.auditor_name_snapshot = current_user.display_name
    for entry in voucher.entries:
        entry.freeze_account(entry.account)
    return await _commit_review_change(db, voucher)


@router.post("/{voucher_id}/unaudit", response_model=VoucherResponse)
async def unaudit_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:unaudit")),
) -> VoucherResponse:
    """Reverse audit: audited → draft.

    Only allowed if voucher has not been posted.
    """
    voucher, period = await _lock_voucher_for_transition(db, voucher_id)
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法反审核凭证")

    # 2. Assert status is audited
    if voucher.status != "audited":
        raise HTTPException(status_code=409, detail="只能反审核已审核状态的凭证")

    # 3. Assert voucher has not been posted
    if voucher.posted_at is not None:
        raise HTTPException(status_code=409, detail="已记账的凭证不能反审核")

    # 4. Revert status and clear auditor
    voucher.status = "draft"
    voucher.auditor_id = None
    voucher.creator_name_snapshot = voucher.auditor_name_snapshot = None
    voucher.company_name_snapshot = voucher.currency_snapshot = None
    for entry in voucher.entries:
        entry.account_name_snapshot = entry.quantity_unit_snapshot = None
    return await _commit_review_change(db, voucher)


@router.post("/{voucher_id}/post", response_model=VoucherResponse)
async def post_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:post")),
    if_match: ReviewIfMatch = None,
) -> VoucherResponse:
    """Post a voucher to the ledger (status: audited → posted).

    §7.1 — Core accounting operation executed within the request transaction:
    1. Lock the period, then the voucher, and load its entries + auxiliaries
    2. Verify voucher.status == 'audited'
    3. Reject vouchers that already have a posting timestamp
    4. Verify period, date, entries, accounts and auxiliaries
    5. Set voucher.status = 'posted', voucher.posted_at = NOW()
    6. Aggregate entries by account_id (reduce row-lock contention)
    7. For each account: upsert AccountBalance with SELECT FOR UPDATE
       - Increment current_debit/current_credit
       - Recalculate the actual closing side from both opening balances and activity
    8. Audit log written automatically by after_flush listener
    9. Invalidate trial-balance cache for this period (best-effort)
    """
    from datetime import datetime as dt, timezone
    from app.models.period import AccountBalance

    voucher, period = await _lock_voucher_for_transition(db, voucher_id)

    # 2. Assert status is audited
    if voucher.status != "audited":
        raise HTTPException(status_code=409, detail="只能记账已审核状态的凭证")

    # 3. A stale audit must never let a previously posted voucher post again.
    if voucher.posted_at is not None:
        raise HTTPException(status_code=409, detail="凭证已记账，不能重复记账")

    # 4. Verify period is open
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法记账")

    # Validate before mutating either side of the reversal or any balances.
    await _validate_locked_voucher(db, voucher, period)
    _require_review_version(voucher, if_match)
    for entry in voucher.entries:
        if entry.account_name != entry.account.name or entry.quantity_unit != entry.account.quantity_unit:
            raise HTTPException(status_code=412, detail="科目资料与审核时不一致，请撤销审核后重新核对")
    if voucher.reversed_voucher_id is not None:
        original = await _lock_reversal_original(db, period, voucher.reversed_voucher_id, voucher)
        original.status = "reversed"

    # 5. Set voucher status and posted_at
    now = dt.now(timezone.utc)
    voucher.status = "posted"
    voucher.posted_at = now
    # Retain identities on pre-snapshot imports as well.
    await freeze_print_header(db, voucher)
    voucher.creator_name_snapshot = voucher.creator_name
    voucher.auditor_name_snapshot = voucher.auditor_name
    for entry in voucher.entries:
        if entry.account_name_snapshot is None:
            entry.freeze_account(entry.account)

    # 6. Aggregate entries by account_id (reduce row-lock count)
    account_totals: dict[UUID, dict[str, Decimal]] = {}
    for entry in voucher.entries:
        key = entry.account_id
        if key not in account_totals:
            account_totals[key] = {
                "debit": Decimal("0"),
                "credit": Decimal("0"),
            }
        account_totals[key]["debit"] += entry.debit_amount
        account_totals[key]["credit"] += entry.credit_amount

    # 7. For each affected account: upsert AccountBalance with row lock
    for account_id, totals in account_totals.items():
        balance_result = await db.execute(
            select(AccountBalance)
            .where(
                AccountBalance.period_id == period.id,
                AccountBalance.account_id == account_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        balance = balance_result.scalar_one_or_none()

        if not balance:
            balance = AccountBalance(
                period_id=period.id,
                account_id=account_id,
            )
            db.add(balance)
            await db.flush()  # get defaults applied before increment

        balance.apply_movement(totals["debit"], totals["credit"])

    # 8. Audit log — written automatically by SQLAlchemy after_flush listener
    #    (tracks Voucher.status UPDATE and AccountBalance INSERT/UPDATE)

    await db.flush()
    await db.commit()

    # 9. Release row locks and publish balances before invalidating the cache.
    await _invalidate_trial_balance_cache(str(period.id))
    voucher = await _reload_voucher_full(db, voucher.id)

    return _voucher_to_response(voucher)


def _reversal_lines(entries, *, swap: bool = False):
    """Compare full reversals as a multiset, including auxiliary and quantity data."""
    from collections import Counter

    return Counter(
        (
            e.account_id,
            e.credit_amount if swap else e.debit_amount,
            e.debit_amount if swap else e.credit_amount,
            e.quantity,
            e.price,
            frozenset(Counter(
                (a.aux_type, a.department_id, a.individual_id, a.counterparty_id, a.project_id)
                for a in e.auxiliaries
            ).items()),
        )
        for e in entries
    )


def _check_reversal_date(period: Period, original_date: date, reversal_date: date, *, status_code: int = 400) -> None:
    if (reversal_date.year, reversal_date.month) != (period.year, period.month):
        raise HTTPException(status_code=status_code, detail="冲销日期必须在原凭证期间内")
    if reversal_date < original_date:
        raise HTTPException(status_code=status_code, detail="冲销日期不能早于原凭证日期")


async def _lock_reversal_original(
    db: AsyncSession, period: Period, original_id: UUID, reversal: Voucher | None = None
) -> Voucher:
    """Called under the period lock, both when creating a draft and when posting it."""
    original = await db.scalar(
        select(Voucher)
        .where(
            Voucher.id == original_id,
            Voucher.period_id == period.id,
            Voucher.deleted_at.is_(None),
        )
        .options(*_review_load_options())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not original or original.status not in ("posted", "reversed"):
        raise HTTPException(status_code=409, detail="只能冲销本期间已记账的凭证")
    if (original.date.year, original.date.month) != (period.year, period.month):
        raise HTTPException(status_code=409, detail="原凭证日期与会计期间不符")

    # Old versions marked originals reversed at draft creation. A deleted
    # draft must not prevent another attempt, but a live sibling always does.
    linked = await _reversal_links(db, original.id)
    active = [v for v in linked if v.deleted_at is None]
    if reversal is None:
        if active:
            raise HTTPException(status_code=409, detail="该凭证已有冲销凭证")
        if original.status == "reversed" and not _can_retry_deleted_reversal(linked):
            raise HTTPException(status_code=409, detail="该凭证已被冲销")
        return original

    if len(active) != 1 or active[0].id != reversal.id or active[0].status != "audited":
        raise HTTPException(status_code=409, detail="冲销凭证重复或状态已变更，请核对后重试")
    _check_reversal_date(period, original.date, reversal.date, status_code=409)

    # Older drafts were editable. Revalidate the actual lines before
    # posting, including auxiliary allocations that affect subledgers.
    entries = await db.scalars(
        select(VoucherEntry)
        .where(VoucherEntry.voucher_id == reversal.id)
        .options(selectinload(VoucherEntry.auxiliaries))
    )
    if _reversal_lines(entries) != _reversal_lines(original.entries, swap=True):
        raise HTTPException(status_code=409, detail="冲销分录与原凭证不符")

    return original


@router.post("/{voucher_id}/reverse", response_model=VoucherResponse, status_code=201)
async def reverse_voucher(
    voucher_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:reverse")),
    # Only the maker can submit the newly created draft for review.
    _can_submit: bool = Depends(require_permission("voucher:create")),
    reversal_date: date | None = None,
    if_match: Annotated[str | None, Header()] = None,
) -> VoucherResponse:
    """Create a same-period reversal draft. The original stays posted until the reversal posts."""
    # Lock the period before the original, in the same order as posting and closing.
    period = await db.scalar(
        select(Period)
        .join(Voucher, Voucher.period_id == Period.id)
        .where(Voucher.id == voucher_id, Voucher.deleted_at.is_(None))
        .with_for_update(of=Period)
        .execution_options(populate_existing=True)
    )
    if not period:
        raise HTTPException(status_code=404, detail="凭证不存在")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法冲销凭证")

    await require_draft_maker(db, current_user.id)
    original = await _lock_reversal_original(db, period, voucher_id)
    if if_match is not None:
        _require_review_version(original, if_match)
    reversal_date = reversal_date or original.date
    _check_reversal_date(period, original.date, reversal_date)
    reversal = Voucher(
        date=reversal_date,
        period_id=original.period_id,
        attachments=original.attachments,
        status="draft",
        creator_id=current_user.id,
        source="reversal",
        reversed_voucher_id=original.id,
        reversal_type="full",
    )
    await save_numbered_voucher(db, period, reversal)

    # Copy entries with debit↔credit swapped
    for orig_entry in original.entries:
        summary = f"[冲销] {orig_entry.summary}"
        reversal_entry = VoucherEntry(
            voucher_id=reversal.id,
            row_number=orig_entry.row_number,
            account_id=orig_entry.account_id,
            summary=summary if len(summary) <= 200 else orig_entry.summary,
            debit_amount=orig_entry.credit_amount,   # swap
            credit_amount=orig_entry.debit_amount,   # swap
            quantity=orig_entry.quantity,
            price=orig_entry.price,
        )
        db.add(reversal_entry)
        await db.flush()

        # Copy auxiliaries
        for orig_aux in (orig_entry.auxiliaries or []):
            aux = EntryAuxiliary(
                entry_id=reversal_entry.id,
                aux_type=orig_aux.aux_type,
                department_id=orig_aux.department_id,
                individual_id=orig_aux.individual_id,
                counterparty_id=orig_aux.counterparty_id,
                project_id=orig_aux.project_id,
            )
            db.add(aux)

    await db.flush()
    return await _commit_review_change(db, reversal)


@router.get("/{voucher_id}/print", response_model=VoucherPrintResponse)
async def print_voucher(
    voucher_id: UUID,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:export")),
) -> VoucherPrintResponse:
    """Return a current, non-deleted voucher ready for the single-voucher print layout."""
    record = await _get_voucher_record(db, voucher_id)
    company_name, currency = await print_header(db, record)
    voucher = _voucher_to_response(record)
    original_no = None
    if voucher.reversed_voucher_id:
        original_no = await db.scalar(select(Voucher.voucher_no).where(
            Voucher.id == voucher.reversed_voucher_id, Voucher.deleted_at.is_(None),
        ))
    response.headers["Cache-Control"] = "private, no-store"
    return VoucherPrintResponse(
        **voucher.model_dump(),
        company_name=company_name,
        currency=currency,
        total_debit=sum((entry.debit_amount for entry in voucher.entries), Decimal("0")),
        total_credit=sum((entry.credit_amount for entry in voucher.entries), Decimal("0")),
        reversed_voucher_no=original_no,
    )


def _read_import_groups(content: bytes) -> dict[str, list[tuple[int, dict[str, str]]]]:
    """Group before validation so even a malformed first/last row rejects its voucher."""
    import io
    from contextlib import closing
    from openpyxl import load_workbook

    required = ("voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount")
    optional = ["quantity", "price", *(attr + "_code" for attr, _ in AUXILIARIES.values())]
    groups = {}
    try:
        with closing(load_workbook(io.BytesIO(content), read_only=True)) as wb:
            # Some spreadsheet writers omit dimensions or report a truncated
            # range. Always read through the end, including trailing bad rows.
            sheet = wb.active
            sheet.reset_dimensions()
            rows = sheet.iter_rows()
            headers = [str(c.value or "").strip().lower() for c in next(rows, ())]
            columns = {}
            for name in (*required, *optional):
                if name not in headers:
                    if name in required:
                        raise HTTPException(status_code=400, detail=f"缺少必需列: {name}")
                    continue
                if headers.count(name) != 1:
                    raise HTTPException(status_code=400, detail=f"重复列: {name}")
                columns[name] = headers.index(name)

            for index, cells in enumerate(rows, start=2):
                row = {}
                for name, col in columns.items():
                    if col >= len(cells):
                        row[name] = ""
                        continue
                    cell = cells[col]
                    value = cell.value
                    if cell.data_type in ("e", "f"):
                        # A formula without a cached value must never become a blank zero.
                        row["invalid_column"] = name
                    if name == "date" and isinstance(value, datetime):
                        value = value.date()
                    row[name] = "" if value is None else str(value).strip()
                if any(row.values()):
                    groups.setdefault(row["voucher_no"], []).append((index, row))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail="无法解析 Excel 文件") from exc

    if not groups:
        raise HTTPException(status_code=400, detail="Excel 文件至少需要表头和数据行")
    return groups


def _import_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d" if "-" in value else "%Y%m%d").date()
    except ValueError as exc:
        raise VoucherValidationError(f"日期格式错误: {value}") from exc


def _import_entry(
    number: int, row: dict[str, str], accounts: dict[str, tuple[Account, bool]],
    archives: dict[str, dict[str, UUID]],
) -> VoucherEntrySchema:
    code = row["account_code"]
    if code not in accounts:
        raise VoucherValidationError(f"科目代码不存在: {code}")
    account, is_parent = accounts[code]
    auxiliaries = []
    for kind, (attr, _) in AUXILIARIES.items():
        archive_code = row.get(attr + "_code")
        if not archive_code:
            continue
        archive_id = archives[kind].get(archive_code)
        if archive_id is None:
            raise VoucherValidationError(f"{kind}辅助核算档案不存在或已禁用: {archive_code}")
        auxiliaries.append({"aux_type": kind, attr + "_id": archive_id})

    return validate_entry({
        "row_number": number,
        "account_id": account.id,
        "summary": row["summary"],
        "debit_amount": row["debit_amount"] or "0",
        "credit_amount": row["credit_amount"] or "0",
        "quantity": row.get("quantity") or None,
        "price": row.get("price") or None,
        "auxiliaries": auxiliaries,
    }, account, is_parent)


@router.post("/import")
async def import_vouchers(
    file: UploadFile,
    period_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("voucher:create")),
) -> dict:
    """Import complete drafts grouped by voucher_no.

    Required: voucher_no, date, account_code, summary, debit_amount, credit_amount.
    Supply a positive quantity on quantity-enabled accounts. Price is optional.
    Auxiliary archive codes: department_code, individual_code, counterparty_code,
    project_code. Supply all types required by each account.
    """
    from sqlalchemy.exc import DataError, IntegrityError

    groups = _read_import_groups(await file.read())
    # Serialize with close and other imports before checking the period's status.
    period = await lock_period_for_write(db, period_id)
    if period is None or period.status != "open":
        message = "会计期间不存在" if period is None else "会计期间已结账，无法导入凭证"
        return {
            "imported": 0, "skipped": len(groups),
            "errors": [{"voucher_no": no, "row": rows[0][0], "error": message}
                       for no, rows in groups.items()],
        }

    await require_draft_maker(db, current_user.id)
    # Resolve codes once per workbook. Hold shared locks through draft creation.
    def codes(column: str) -> set[str]:
        return {row[column] for rows in groups.values() for _, row in rows if row.get(column)}

    accounts = {
        account.code: (account, is_parent)
        for account, is_parent in await load_accounts(db, Account.code.in_(codes("account_code")))
    }
    archives = {}
    for kind, (attr, model) in AUXILIARIES.items():
        requested = codes(attr + "_code")
        if requested:
            archives[kind] = dict((await db.execute(
                select(model.code, model.id)
                .where(model.code.in_(requested), model.is_enabled.is_(True))
                .order_by(model.id).with_for_update(read=True)
            )).all())

    imported = 0
    errors = []
    for voucher_no, rows in groups.items():
        voucher_date = None
        entries = []
        for number, (index, row) in enumerate(rows, start=1):
            try:
                if not voucher_no or len(voucher_no) > MAX_VOUCHER_NO_LENGTH:
                    raise VoucherValidationError("凭证号应为1至20个字符")
                if "invalid_column" in row:
                    raise VoucherValidationError(f"列 {row['invalid_column']} 包含公式或错误值，请填入实际值")
                line_date = _import_date(row["date"])
                validate_date(period, line_date)
                if voucher_date is not None and voucher_date != line_date:
                    raise VoucherValidationError("同一凭证号下有不同日期")
                voucher_date = line_date
                entries.append(_import_entry(number, row, accounts, archives))
            except VoucherValidationError as exc:
                errors.append({"voucher_no": voucher_no, "row": index, "error": str(exc)})

        if len(entries) != len(rows):
            continue

        try:
            validate_group(period, voucher_date, entries)
            # A database error (including a concurrent duplicate number) must
            # roll back the entire draft without aborting unrelated vouchers.
            async with db.begin_nested():
                voucher = Voucher(
                    voucher_no=voucher_no, date=voucher_date, period_id=period_id,
                    source="import", status="draft", creator_id=current_user.id,
                    entries=[new_voucher_entry(entry) for entry in entries],
                )
                db.add(voucher)
                await db.flush()
            imported += 1
        except VoucherValidationError as exc:
            errors.append({"voucher_no": voucher_no, "row": rows[0][0], "error": str(exc)})
        except (DataError, IntegrityError):
            existing = await db.scalar(select(Voucher.id).where(Voucher.voucher_no == voucher_no))
            message = "凭证号已存在" if existing else "写入失败，已撤销整张凭证"
            errors.append({"voucher_no": voucher_no, "row": rows[0][0], "error": message})

    return {"imported": imported, "skipped": len(groups) - imported, "errors": errors}
