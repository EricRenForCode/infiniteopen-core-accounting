"""Period management and carry-forward routes (§3.8).

GET  /periods           — list all periods
POST /periods           — create period
GET  /periods/current   — current open period
POST /periods/{id}/close    — close period
POST /periods/{id}/reopen   — reopen period
GET  /periods/{id}/trial-balance — trial balance check

GET  /carry-forward/templates — list carry templates
POST /carry-forward/execute   — execute carry forward
GET  /carry-forward/check     — AI pre-check
"""

import hashlib
import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.cache import cache_delete_pattern
from app.core.database import get_db
from app.core.security import get_current_user, get_user_permissions, require_permission
from app.models.period import AccountBalance, CarryForward, CarryTemplate, OpeningDetail, Period
from app.models.user import User
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.common import SuccessMessage
from app.schemas.period import (
    AIProceedCheckResponse,
    CarryForwardRequest,
    CarryForwardResponse,
    CarryForwardResult,
    OpeningBalanceRow,
    OpeningBalancesResponse,
    OpeningBalancesUpdate,
    PeriodCreate,
    PeriodListResponse,
    PeriodSchema,
)
from app.services.account_structure import has_activity, inconsistent_accounts, statement_type_issue, type_mismatch
from app.services.carry_forward import build_carry_entries
from app.services.carry_review import CarryReview, carry_accounts, review_carry
from app.services.opening_details import detail_rows, replace_details, unallocated_accounts
from app.services.working_period import default_period
from app.services.voucher_header import freeze_print_header
from app.services.voucher_numbering import lock_period_for_write, save_numbered_voucher
from app.services.voucher_validation import VoucherValidationError

router = APIRouter()
carry_forward_router = APIRouter()


# ── Periods ───────────────────────────────────────────────────

def _next_month(period: Period) -> tuple[int, int]:
    return (period.year + 1, 1) if period.month == 12 else (period.year, period.month + 1)


async def _lock_calendar(db: AsyncSession) -> None:
    """Serialize calendar changes, including inserts where no row exists to lock.

    Posting still uses only the row lock on its own period. Take the calendar
    lock first, then lock affected period rows in chronological order.
    """
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("core-accounting.periods"))))


@router.get("", response_model=PeriodListResponse)
async def list_periods(
    year: int = Query(None),
    status: str = Query(None, description="open/closed"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PeriodListResponse:
    """List accounting periods, optionally filtered by year and status."""
    # 1. Build conditions
    conditions = []
    if year is not None:
        conditions.append(Period.year == year)
    if status is not None:
        conditions.append(Period.status == status)

    # 2. Count total
    count_query = select(func.count(Period.id))
    if conditions:
        count_query = count_query.where(*conditions)
    total = (await db.execute(count_query)).scalar_one()

    # 3. Fetch periods ordered by year DESC, month DESC
    data_query = select(Period).order_by(Period.year.desc(), Period.month.desc())
    if conditions:
        data_query = data_query.where(*conditions)
    result = await db.execute(data_query)
    periods = result.scalars().all()

    return PeriodListResponse(
        periods=[PeriodSchema.model_validate(p) for p in periods],
        total=total,
    )


@router.post("", response_model=PeriodSchema, status_code=201)
async def create_period(
    body: PeriodCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:close")),
) -> PeriodSchema:
    """Create a new accounting period.

    Automatically carries forward opening balances from the previous month
    if balances exist for that period.
    """
    await _lock_calendar(db)
    # 1. Check for duplicate period
    existing = (
        await db.execute(
            select(Period).where(
                Period.year == body.year, Period.month == body.month
            )
        )
    ).scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Period {body.year}-{body.month:02d} already exists",
        )

    # Never insert an open month behind a closed month.
    later_closed = await db.scalar(select(exists().where(
        Period.status == "closed",
        (Period.year * 12 + Period.month) > body.year * 12 + body.month,
    )))
    if later_closed:
        raise HTTPException(status_code=409, detail="后续期间已结账，无法补建更早的期间")

    first = (await db.execute(
        select(Period.year, Period.month).order_by(Period.year, Period.month).limit(1)
    )).first()
    if first and (body.year, body.month) < (first.year, first.month):
        # Only prepending changes which period owns the opening balances. The
        # calendar lock serializes opening edits, but postings lock just their
        # own period, including any pre-opened month following the first.
        await db.execute(select(Period.id).order_by(Period.year, Period.month).with_for_update())
        initialized = await db.scalar(select(
            exists().where(has_activity()) | exists().where(Voucher.in_ledger())
            | exists().where(OpeningDetail.id.is_not(None))
        ))
        if initialized:
            raise HTTPException(
                status_code=409,
                detail=f"账套已有期初余额或记账记录，不能在首期 {first.year} 年 {first.month} 月之前创建期间。",
            )

    # Lock the prior month before reading its provisional closing balances.
    prev_year = body.year
    prev_month = body.month - 1
    if prev_month == 0:
        prev_year -= 1
        prev_month = 12

    previous = await db.scalar(
        select(Period).where(Period.year == prev_year, Period.month == prev_month).with_for_update()
    )
    period = Period(year=body.year, month=body.month, status="open", account_balances=[])
    db.add(period)
    if previous:
        prev_balances = await db.scalars(
            select(AccountBalance).where(AccountBalance.period_id == previous.id)
        )
        for balance in prev_balances:
            period.account_balances.append(AccountBalance(
                account_id=balance.account_id,
                opening_debit=balance.closing_debit,
                opening_credit=balance.closing_credit,
                closing_debit=balance.closing_debit,
                closing_credit=balance.closing_credit,
            ))

    await db.flush()
    return PeriodSchema.model_validate(period)


@router.get("/current", response_model=PeriodSchema)
async def get_current_period(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PeriodSchema:
    """Return the currently open accounting period.

    If no period is open, returns the latest period.
    Priority: open period with the earliest month.
    """
    period = await default_period(db)
    if period is None:
        raise HTTPException(status_code=404, detail="No accounting periods found")
    return PeriodSchema.model_validate(period)


async def _close_order_issue(db: AsyncSession, period: Period) -> str | None:
    """Preflight, closing and carry all require the same verified opening."""
    if period.status != "open":
        return "期间已结账"

    periods = (await db.scalars(select(Period).order_by(Period.year, Period.month))).all()
    previous = None
    for other in periods:
        if (other.year, other.month) < (period.year, period.month):
            if other.status != "closed":
                return f"请先结账 {other.year} 年 {other.month} 月"
            previous = other
        elif other.id != period.id and other.status != "open":
            return f"{other.year} 年 {other.month} 月已结账，无法改写后续期间"

    if previous is None:  # The first month may start with entered balances.
        return None
    if _next_month(previous) != (period.year, period.month):
        return "上月期间缺失，请按月连续结账"

    balances = (await db.scalars(select(AccountBalance).where(
        AccountBalance.period_id.in_([previous.id, period.id])
    ))).all()
    closing = {
        b.account_id: b.closing_debit - b.closing_credit for b in balances
        if b.period_id == previous.id and (b.closing_debit or b.closing_credit)
    }
    opening = {
        b.account_id: b.opening_debit - b.opening_credit for b in balances
        if b.period_id == period.id and (b.opening_debit or b.opening_credit)
    }
    if closing != opening:
        return "本期期初与上月已结期末余额不一致，无法结账"
    return None


async def _movements_match_ledger(
    db: AsyncSession, period_id: UUID, balances: dict[UUID, AccountBalance],
) -> bool:
    """An opening adjustment is safe only if the original movements are intact."""
    rows = await db.execute(
        select(
            VoucherEntry.account_id, func.sum(VoucherEntry.debit_amount), func.sum(VoucherEntry.credit_amount)
        )
        .join(Voucher, Voucher.id == VoucherEntry.voucher_id)
        .where(
            Voucher.period_id == period_id,
            Voucher.deleted_at.is_(None),
            Voucher.status.in_(("posted", "reversed")),
        )
        .group_by(VoucherEntry.account_id)
    )
    ledger = {account_id: (debit, credit) for account_id, debit, credit in rows if debit or credit}
    snapshot = {
        account_id: (b.current_debit, b.current_credit) for account_id, b in balances.items()
        if b.current_debit or b.current_credit
    }
    return ledger == snapshot


async def _trial_balance(db: AsyncSession, period_id: UUID) -> dict:
    """Reconcile all stored accounts, including disabled accounts and missing postings."""
    balances = {
        b.account_id: b for b in await db.scalars(
            select(AccountBalance).where(AccountBalance.period_id == period_id)
            .execution_options(populate_existing=True)
        )
    }
    zero = Decimal("0")
    totals = {}
    issue = None
    display = "current"
    for prefix, label in (("opening", "期初"), ("current", "发生额"), ("closing", "期末")):
        debit = sum((getattr(b, f"{prefix}_debit") for b in balances.values()), zero)
        credit = sum((getattr(b, f"{prefix}_credit") for b in balances.values()), zero)
        totals[prefix] = {"debit": debit, "credit": credit, "difference": abs(debit - credit)}
        if debit != credit and not issue:
            display = prefix
            issue = f"{label}借贷不平衡，借方 {debit}，贷方 {credit}"

    if not issue:
        for b in balances.values():
            net = b.net_debit
            if (b.closing_debit, b.closing_credit) != (max(net, zero), max(-net, zero)):
                issue = f"科目 {b.account_id} 期初与本期净发生额之和不等于期末余额"
                break
    if not issue and not await _movements_match_ledger(db, period_id, balances):
        issue = "本期发生额与记账分录不一致"
    if not issue:
        issue = await statement_type_issue(db, {period_id})

    # Preserve the original summary fields for existing clients. Show the
    # failing pair when the opening or closing totals are out of balance.
    return {
        "is_balanced": issue is None,
        "total_debit": totals[display]["debit"],
        "total_credit": totals[display]["credit"],
        "difference": totals[display]["difference"],
        "totals": totals,
        "issue": issue,
    }


@dataclass
class _CloseChecks:
    chain: list[Period]
    period_issue: str | None
    trial_issue: str | None
    carry: CarryReview
    drafts: int
    submitted: int
    rejected: int
    audited: int

    @property
    def unaudited(self) -> int:
        return self.drafts + self.submitted + self.rejected

    @property
    def review_breakdown(self) -> str:
        return f"草稿 {self.drafts} 条，待审核 {self.submitted} 条，已退回 {self.rejected} 条"

    @property
    def unposted_issue(self) -> str | None:
        if self.unaudited or self.audited:
            return f"{self.unaudited + self.audited} 条未记账凭证（{self.review_breakdown}，已审核 {self.audited} 条）"
        return None


async def _prepare_close(
    db: AsyncSession, period: Period, *, lock: bool = False, show_amounts: bool = False,
) -> _CloseChecks:
    """Use identical blocking conditions in preflight and the locked transaction."""
    issue, chain = await _prepare_roll_forward(db, period, lock=lock, create_next=True)
    counts = dict((await db.execute(
        select(Voucher.status, func.count(Voucher.id))
        .where(
            Voucher.period_id == period.id,
            Voucher.status.in_(("draft", "submitted", "rejected", "audited")),
            Voucher.deleted_at.is_(None),
        )
        .group_by(Voucher.status)
    )).all())
    trial = await _trial_balance(db, period.id)
    return _CloseChecks(
        chain=chain, period_issue=issue, trial_issue=trial["issue"],
        carry=await review_carry(db, period, show_amounts=show_amounts),
        drafts=counts.get("draft", 0), audited=counts.get("audited", 0),
        submitted=counts.get("submitted", 0), rejected=counts.get("rejected", 0),
    )


async def _prepare_roll_forward(
    db: AsyncSession, period: Period, *, lock: bool, create_next: bool,
) -> tuple[str | None, list[Period]]:
    """Check the entire consecutive chain before changing a single balance."""
    issue = await _close_order_issue(db, period)
    if issue:
        return issue, []

    # Acquire period locks in calendar order before loading snapshots. As in
    # posting, these locks cover even accounts that have no balance row yet.
    query = (
        select(Period)
        .where(Period.year * 12 + Period.month >= period.year * 12 + period.month)
        .order_by(Period.year, Period.month)
        .options(selectinload(Period.account_balances))
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update()
    periods = list(await db.scalars(query))
    year, month = _next_month(period)
    if create_next and (len(periods) == 1 or (periods[1].year, periods[1].month) != (year, month)):
        # Only this month is mandatory. Do not jump gaps or persist it in preflight.
        periods.insert(1, Period(year=year, month=month, status="open", account_balances=[]))

    chain = [period]
    accounts = {b.account_id for b in period.account_balances}
    for following in periods[1:]:
        if (following.year, following.month) != _next_month(chain[-1]):
            break
        label = f"{following.year} 年 {following.month} 月"
        if following.status != "open":
            return f"{label}已结账", []
        balances = {b.account_id: b for b in following.account_balances}
        if following.id and not await _movements_match_ledger(db, following.id, balances):
            return f"{label}发生额与记账分录不一致", []
        # Later-only postings are valid. Never discard an unrelated opening.
        if any(
            b.account_id not in accounts and (b.opening_debit or b.opening_credit)
            for b in balances.values()
        ):
            return f"{label}存在无上月来源的期初余额", []
        accounts.update(balances)
        chain.append(following)
    return None, chain


def _roll_forward(db: AsyncSession, chain: list[Period]) -> None:
    """Refresh provisional openings while preserving both sides of each movement."""
    for previous, following in zip(chain, chain[1:]):
        if following.id is None:
            db.add(following)
        balances = {b.account_id: b for b in following.account_balances}
        for source in previous.account_balances:
            target = balances.get(source.account_id)
            if target is None:
                target = AccountBalance(
                    account_id=source.account_id, current_debit=Decimal("0"), current_credit=Decimal("0"),
                )
                following.account_balances.append(target)
                balances[target.account_id] = target
            target.opening_debit = source.closing_debit
            target.opening_credit = source.closing_credit
        for target in balances.values():
            target.apply_movement(Decimal("0"), Decimal("0"))


async def _freeze_cash_classifications(db: AsyncSession, period: Period) -> None:
    """Serialize closing with edits to the affected accounts, in posting lock order."""
    from app.models.account import Account

    flags = await db.execute(
        select(Account.id, Account.is_cash)
        .join(AccountBalance, AccountBalance.account_id == Account.id)
        .where(AccountBalance.period_id == period.id)
        .order_by(Account.id)
        .with_for_update(read=True, of=Account)
    )
    by_account = dict(flags.all())
    for balance in period.account_balances:
        # Older accounts can have a NULL is_cash, previously treated as non-cash.
        balance.is_cash_at_close = bool(by_account[balance.account_id])


@router.post("/{period_id}/close", response_model=PeriodSchema)
async def close_period(
    period_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:close")),
) -> PeriodSchema:
    """Close in chronological order and refresh provisional openings atomically."""
    await _lock_calendar(db)
    period = await db.scalar(select(Period).where(Period.id == period_id).with_for_update())
    if period is None:
        raise HTTPException(status_code=404, detail="Period not found")

    checks = await _prepare_close(db, period, lock=True)
    issue = checks.period_issue or checks.unposted_issue or checks.trial_issue or checks.carry.issue
    if issue:
        raise HTTPException(status_code=409, detail=issue)

    await _freeze_cash_classifications(db, period)
    _roll_forward(db, checks.chain)
    period.status = "closed"
    period.closed_at = datetime.now(timezone.utc)
    period.closed_by = current_user.id

    await db.flush()
    for updated in checks.chain[1:]:
        await cache_delete_pattern(f"trial-balance:{updated.id}*")
    return PeriodSchema.model_validate(period)


@router.post("/{period_id}/reopen", response_model=PeriodSchema)
async def reopen_period(
    period_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:reopen")),
) -> PeriodSchema:
    """Reopen a closed period (admin only).

    Remove carried balances only if the next period is open and unposted.
    """
    await _lock_calendar(db)
    # 1. Acquire row lock
    period = (
        await db.execute(
            select(Period).where(Period.id == period_id).with_for_update()
        )
    ).scalar_one_or_none()

    if period is None:
        raise HTTPException(status_code=404, detail="Period not found")

    # 2. Verify status
    if period.status != "closed":
        raise HTTPException(
            status_code=409,
            detail=f"Period is {period.status} — can only reopen closed periods",
        )

    # 3. Lock in chronological order. Posting and closing also lock their period.
    next_year, next_month = _next_month(period)

    next_period = (
        await db.execute(
            select(Period)
            .where(Period.year == next_year, Period.month == next_month)
            .with_for_update()
        )
    ).scalar_one_or_none()

    # 4. Check the entire next period before removing any carried balances.
    if next_period is not None:
        if next_period.status != "open":
            raise HTTPException(
                status_code=409,
                detail=f"{next_year} 年 {next_month} 月已结账，请先对该期间反结账",
            )

        if await _period_has_activity(db, next_period.id):
            raise HTTPException(
                status_code=409,
                detail=f"{next_year} 年 {next_month} 月已有记账记录，无法对上期反结账",
            )

        # Get the account IDs that had balances in the current (being reopened) period
        current_account_ids = (
            await db.execute(
                select(AccountBalance.account_id).where(
                    AccountBalance.period_id == period_id
                )
            )
        ).scalars().all()

        if current_account_ids:
            # Delete next period balances for those same accounts
            from sqlalchemy import delete

            await db.execute(
                delete(AccountBalance).where(
                    AccountBalance.period_id == next_period.id,
                    AccountBalance.account_id.in_(current_account_ids),
                )
            )

    # Reopening restores the live account settings until the next successful close.
    from sqlalchemy import update

    await db.execute(
        update(AccountBalance)
        .where(AccountBalance.period_id == period_id)
        .values(is_cash_at_close=None)
    )

    # 5. Mark period as open
    period.status = "open"
    period.closed_at = None
    period.closed_by = None

    await db.flush()
    return PeriodSchema.model_validate(period)


@router.get("/{period_id}/trial-balance")
async def period_trial_balance_check(
    period_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Reconcile the same persisted balances and entries used to close."""
    if not await db.get(Period, period_id):
        raise HTTPException(status_code=404, detail="会计期间不存在")
    return await _trial_balance(db, period_id)


# ── Opening Balances (期初余额录入) — §2.9 ────────────────────


async def _period_has_activity(db: AsyncSession, period_id: UUID) -> bool:
    """Neither a missing snapshot nor offsetting movements permit editing."""
    return await db.scalar(select(
        exists().where(
            Voucher.period_id == period_id,
            Voucher.deleted_at.is_(None),
            Voucher.status.in_(("posted", "reversed")),
        ) | exists().where(
            AccountBalance.period_id == period_id,
            or_(AccountBalance.current_debit != 0, AccountBalance.current_credit != 0),
        )
    ))


async def _opening_view(
    db: AsyncSession, period: Period, *, lock_accounts: bool = False,
) -> OpeningBalancesResponse:
    from app.models.account import Account

    # Lock after the affected periods. Account creation and enable/disable
    # must not change which accounts are valid halfway through a replacement.
    if lock_accounts:
        # A concurrent child insert locks its parent. If we waited for it, the
        # locking statement's snapshot predates the child. Read the tree again
        # under the acquired locks before deciding which accounts are leaves.
        await db.execute(select(Account.id).order_by(Account.id).with_for_update())
    accounts = list(await db.scalars(
        select(Account).order_by(Account.code).execution_options(populate_existing=True)
    ))
    parents = {a.parent_id for a in accounts if a.parent_id is not None}
    balances = {
        b.account_id: b for b in await db.scalars(
            select(AccountBalance).where(AccountBalance.period_id == period.id)
            .execution_options(populate_existing=True)
        )
    }
    reason = None
    if period.status != "open":
        reason = "会计期间已结账，无法录入期初余额"
    elif await db.scalar(select(exists().where(
        Period.year * 12 + Period.month < period.year * 12 + period.month,
    ))):
        reason = "本期期初承接前期余额，仅账套首个期间可录入期初"
    elif await _period_has_activity(db, period.id):
        reason = "本期已有记账记录，期初余额不可再修改"

    details, labels = await detail_rows(db, period.id)
    unallocated = {a.id for a in await unallocated_accounts(db, date(period.year, period.month, 1))}
    rows = []
    for account in accounts:
        balance = balances.get(account.id)
        debit = balance.opening_debit if balance else Decimal("0")
        credit = balance.opening_credit if balance else Decimal("0")
        is_leaf = account.id not in parents
        lots = details.get(account.id, [])
        if not account.is_enabled and not (debit or credit or lots):
            continue
        if not reason and (debit or credit or lots) and (not is_leaf or not account.is_enabled):
            reason = f"科目 {account.code} 已停用或为非末级科目，请先核对其已有期初余额"
        rows.append(OpeningBalanceRow(
            account_id=account.id, code=account.code, name=account.name, dc_type=account.dc_type,
            is_leaf=is_leaf, opening_debit=debit, opening_credit=credit,
            details=lots, aux_types=account.aux_types or [], is_quantity=bool(account.is_quantity),
            auxiliary_labels=labels.get(account.id, {}),
            quantity_unit=account.quantity_unit,
            opening_warning="启账期初余额未分配，请核对并补齐明细" if account.id in unallocated else None,
        ))

    # Count persisted direct balances, even for accounts no longer editable.
    total_debit = sum((b.opening_debit for b in balances.values()), Decimal("0"))
    total_credit = sum((b.opening_credit for b in balances.values()), Decimal("0"))
    # A balanced total does not detect a reassignment to a different customer.
    snapshot = json.dumps([str(period.id), [r.model_dump(mode="json") for r in rows]],
                          sort_keys=True, separators=(",", ":"))
    return OpeningBalancesResponse(
        opening_version=hashlib.sha256(snapshot.encode()).hexdigest(),
        period=PeriodSchema.model_validate(period),
        editable=reason is None,
        readonly_reason=reason,
        rows=rows,
        total_debit=total_debit,
        total_credit=total_credit,
        is_balanced=total_debit == total_credit,
    )


@router.get("/{period_id}/opening-balances", response_model=OpeningBalancesResponse)
async def get_opening_balances(
    period_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> OpeningBalancesResponse:
    """Return existing openings and whether the initialization month is editable."""
    period = await db.get(Period, period_id)
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    return await _opening_view(db, period)


@router.put("/{period_id}/opening-balances", response_model=OpeningBalancesResponse)
async def set_opening_balances(
    period_id: UUID,
    body: OpeningBalancesUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("account:manage")),
) -> OpeningBalancesResponse:
    """Replace all opening balances. Omitted rows are zero, including an empty list."""
    await _lock_calendar(db)
    period = await db.scalar(select(Period).where(Period.id == period_id).with_for_update())
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    issue, chain = await _prepare_roll_forward(db, period, lock=True, create_next=False)
    if issue:
        raise HTTPException(status_code=409, detail=issue)
    view = await _opening_view(db, period, lock_accounts=True)
    if not view.editable:
        raise HTTPException(status_code=409, detail=view.readonly_reason)
    # Compare inside the calendar and account locks. Preserve legacy clients
    # for unallocated books only. They cannot replace detailed openings.
    if body.opening_version is not None and body.opening_version != view.opening_version:
        raise HTTPException(412, "期初余额或档案已变更，本次未保存。请记录所改内容，刷新并核对后再录入。")
    if body.opening_version is None and any(row.details for row in view.rows):
        raise HTTPException(428, "已有期初明细，请重新读取期初余额并携带版本保存")

    leaf_ids = {row.account_id for row in view.rows if row.is_leaf}
    entries = {}
    for entry in body.entries:
        if entry.account_id in entries:
            raise HTTPException(status_code=400, detail=f"科目 {entry.account_id} 重复录入")
        if entry.account_id not in leaf_ids:
            raise HTTPException(status_code=400, detail=f"科目 {entry.account_id} 不存在、已停用或为非末级科目")
        if entry.opening_debit and entry.opening_credit:
            raise HTTPException(status_code=400, detail=f"科目 {entry.account_id} 借贷方不能同时有值")
        entries[entry.account_id] = (entry.opening_debit, entry.opening_credit)

    zero = Decimal("0")
    if sum((dr - cr for dr, cr in entries.values()), zero):
        raise HTTPException(status_code=400, detail="期初余额借贷不平衡")

    expected_details = {e.account_id: e.details for e in body.entries if e.details}
    nonzero = {k for k, amounts in entries.items() if any(amounts)} | expected_details.keys()
    if nonzero:
        from app.models.account import Account

        bad = await db.scalar(inconsistent_accounts().where(Account.id.in_(nonzero)).limit(1))
        if bad is not None:
            raise HTTPException(409, type_mismatch(bad))

    await replace_details(db, period, view, body)
    balances = {b.account_id: b for b in period.account_balances}
    for account_id in nonzero:
        if account_id not in balances:
            balance = AccountBalance(account_id=account_id)
            period.account_balances.append(balance)
            balances[account_id] = balance

    # Preserve zero snapshots as sources for previously carried accounts.
    for account_id, balance in balances.items():
        debit, credit = entries.get(account_id, (zero, zero))
        balance.opening_debit = balance.closing_debit = debit
        balance.opening_credit = balance.closing_credit = credit
    await db.flush()

    # Re-read the stored amounts, including any rows outside the payload.
    saved = await _opening_view(db, period)
    actual = {
        row.account_id: (row.opening_debit, row.opening_credit) for row in saved.rows
        if row.opening_debit or row.opening_credit
    }
    expected = {account_id: amounts for account_id, amounts in entries.items() if any(amounts)}
    trial = await _trial_balance(db, period_id)
    actual_details = {row.account_id: row.details for row in saved.rows if row.details}
    if actual != expected or actual_details != expected_details or not saved.is_balanced or not trial["is_balanced"]:
        raise HTTPException(status_code=409, detail="期初余额保存后核对失败，已取消本次保存")

    _roll_forward(db, chain)
    await db.flush()
    for updated in chain:
        await cache_delete_pattern(f"trial-balance:{updated.id}*")
    return saved


# ── Carry Forward ─────────────────────────────────────────────


@carry_forward_router.get("/templates")
async def list_carry_templates(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict]:
    """List available carry-forward templates, ordered by sort_order."""
    result = await db.execute(
        select(CarryTemplate)
        .where(CarryTemplate.is_enabled == True)
        .order_by(CarryTemplate.sort_order)
    )
    templates = result.scalars().all()
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "description": t.description or "",
            "rules": t.rules or {},
            "sort_order": t.sort_order,
            "is_enabled": t.is_enabled,
        }
        for t in templates
    ]


def _validate_carry_policy(body: dict) -> None:
    rules = body.get("rules", {})
    if not isinstance(rules, dict):
        raise HTTPException(status_code=400, detail="结转规则应为对象")
    if "required_on_close" in rules and not isinstance(rules["required_on_close"], bool):
        raise HTTPException(status_code=400, detail="required_on_close 必须是布尔值")


@carry_forward_router.post("/templates", status_code=201)
async def create_carry_template(
    body: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:close")),
) -> dict:
    """Create a new carry-forward template."""
    name = body.get("name", "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="模板名称不能为空")

    _validate_carry_policy(body)
    await _lock_calendar(db)
    template = CarryTemplate(
        name=name,
        description=body.get("description"),
        rules=body.get("rules", {}),
        sort_order=body.get("sort_order", 0),
        is_enabled=body.get("is_enabled", True),
    )
    db.add(template)
    await db.flush()
    return {
        "id": str(template.id),
        "name": template.name,
        "description": template.description or "",
        "rules": template.rules or {},
        "sort_order": template.sort_order,
        "is_enabled": template.is_enabled,
    }


@carry_forward_router.put("/templates/{template_id}")
async def update_carry_template(
    template_id: UUID,
    body: dict,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:close")),
) -> dict:
    """Update a carry-forward template."""
    _validate_carry_policy(body)
    await _lock_calendar(db)
    result = await db.execute(
        select(CarryTemplate).where(CarryTemplate.id == template_id)
    )
    template = result.scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")

    if "name" in body:
        template.name = body["name"]
    if "description" in body:
        template.description = body["description"]
    if "rules" in body:
        template.rules = body["rules"]
    if "sort_order" in body:
        template.sort_order = body["sort_order"]
    if "is_enabled" in body:
        template.is_enabled = body["is_enabled"]

    await db.flush()
    return {
        "id": str(template.id),
        "name": template.name,
        "description": template.description or "",
        "rules": template.rules or {},
        "sort_order": template.sort_order,
        "is_enabled": template.is_enabled,
    }


@carry_forward_router.post("/execute", response_model=CarryForwardResponse)
async def execute_carry_forward(
    body: CarryForwardRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("period:close")),
) -> CarryForwardResponse:
    """Execute carry-forward for specified templates (§7.4).

    1. Verify the period is open and its opening balances are final
    2. For each template: calculate carry entries, auto-create voucher, auto-post
    3. Record carry_forward records
    """
    # Use the same lock order as close/reopen. A pre-opened month may still
    # include last month's untransferred balances until the prior close commits.
    await _lock_calendar(db)
    period = await lock_period_for_write(db, body.period_id)
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    if period.status != "open":
        raise HTTPException(status_code=409, detail="会计期间已结账，无法执行结转")

    issue = await _close_order_issue(db, period)
    if issue:
        raise HTTPException(status_code=409, detail=issue)

    details: list[CarryForwardResult] = []

    for template_id in body.template_ids:
        template = await db.scalar(
            select(CarryTemplate).where(CarryTemplate.id == template_id)
            .with_for_update(read=True).execution_options(populate_existing=True)
        )
        if not template:
            raise HTTPException(status_code=404, detail="结转模板不存在")
        if not template.is_enabled:
            raise HTTPException(status_code=409, detail=f"结转模板 {template.name} 已停用")

        rules = template.rules if isinstance(template.rules, dict) else {}
        try:
            source_ids, target_id = carry_accounts(rules)
        except VoucherValidationError as exc:
            raise HTTPException(status_code=400, detail=f"结转模板 {template.name}：{exc}") from exc

        result = await db.execute(
            select(AccountBalance)
            .where(
                AccountBalance.period_id == period.id,
                AccountBalance.account_id.in_([*source_ids, target_id]),
            )
            .with_for_update()
        )
        balances = {bal.account_id: bal for bal in result.scalars()}
        voucher_date = date(period.year, period.month, monthrange(period.year, period.month)[1])
        try:
            entries = await build_carry_entries(
                db, period, voucher_date, f"结转：{template.name}", source_ids, target_id, balances,
            )
        except VoucherValidationError as exc:
            raise HTTPException(status_code=400, detail=f"结转模板 {template.name}：{exc}") from exc
        if not entries:
            continue

        voucher = Voucher(
            date=voucher_date,
            period_id=body.period_id,
            attachments=0,
            status="draft",
            creator_id=current_user.id,
            creator_name_snapshot=current_user.display_name,
            auditor_name_snapshot=current_user.display_name,
            source="template",
            entries=entries,
        )
        await freeze_print_header(db, voucher)
        await save_numbered_voucher(db, period, voucher)

        # Use exactly the validated entries for both sides of the ledger.
        total_amount = Decimal("0")
        for entry in entries:
            if entry.account_id not in balances:
                balance = AccountBalance(period_id=period.id, account_id=entry.account_id)
                db.add(balance)
                await db.flush()
                balances[entry.account_id] = balance
            balances[entry.account_id].apply_movement(entry.debit_amount, entry.credit_amount)
            if entry.account_id == target_id:
                total_amount += entry.debit_amount - entry.credit_amount

        voucher.status = "posted"
        voucher.auditor_id = current_user.id
        voucher.posted_at = datetime.now(timezone.utc)

        # Keep one summary per template. The voucher lists all source accounts.
        cf = CarryForward(
            period_id=body.period_id,
            template_id=template.id,
            voucher_id=voucher.id,
            from_account_id=entries[0].account_id,
            to_account_id=target_id,
            amount=abs(total_amount),
            executed_at=datetime.now(timezone.utc),
        )
        db.add(cf)

        details.append(CarryForwardResult(
            template_id=template.id,
            template_name=template.name,
            voucher_no=voucher.voucher_no,
        ))

    await db.flush()
    if details:
        await cache_delete_pattern(f"trial-balance:{period.id}*")
    return CarryForwardResponse(
        executed=len(details),
        details=details,
    )


def period_check_permissions(user: User = Depends(get_current_user)) -> frozenset[str]:
    """Use the same live permissions as the asset and ledger endpoints."""
    return frozenset(get_user_permissions(user))


@carry_forward_router.get("/check", response_model=AIProceedCheckResponse)
async def check_period_before_close(
    period_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    permissions: frozenset[str] = Depends(period_check_permissions),
) -> AIProceedCheckResponse:
    """Run pre-close checks on a period. Returns 10 check items with pass/warn/fail status."""
    from app.models.account import Account as AccountModel

    # Verify period exists
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    checks = []
    pass_count = warn_count = fail_count = 0

    review = await _prepare_close(db, period, show_amounts="ledger:read" in permissions)

    # 1–2. Unposted and unaudited vouchers, excluding soft-deleted drafts.
    outstanding = []
    if review.unposted_issue:
        outstanding = (await db.execute(
            select(Voucher.voucher_no, Voucher.status)
            .where(
                Voucher.period_id == period.id,
                Voucher.deleted_at.is_(None),
                Voucher.status.notin_(("posted", "reversed")),
            )
            .order_by(Voucher.voucher_no)
        )).all()
    checks.append({
        "id": 1, "name": "未记账凭证",
        "status": "fail" if review.unposted_issue else "pass",
        "detail": review.unposted_issue or "0 条",
        "items": [no for no, _ in outstanding],
    })
    checks.append({
        "id": 2, "name": "未审核凭证",
        "status": "warn" if review.unaudited else "pass",
        "detail": review.review_breakdown,
        "items": [no for no, state in outstanding if state != "audited"],
    })

    # Count only eligible cards missing a durable record for this month.
    from app.models.asset import FixedAsset, FixedAssetDepreciation, FixedAssetDisposal
    from app.services.asset_depreciation import charge_summary, status_at

    month_end = date(period.year, period.month, monthrange(period.year, period.month)[1])
    charges = charge_summary(period)
    missing = (await db.execute(
        select(FixedAsset.code, FixedAsset.name)
        .outerjoin(FixedAssetDisposal, FixedAsset.id == FixedAssetDisposal.asset_id)
        .outerjoin(charges, FixedAsset.id == charges.c.asset_id)
        .where(
            status_at(month_end) == "in_use",
            FixedAsset.purchase_date <= month_end,
            FixedAsset.net_value + func.coalesce(charges.c.future, 0) > FixedAsset.salvage_value,
            ~exists().where(
                FixedAssetDepreciation.period_id == period.id,
                FixedAssetDepreciation.asset_id == FixedAsset.id,
            ),
        ).order_by(FixedAsset.code)
    )).all()
    if missing:
        s3, d3 = "warn", f"{len(missing)} 项在用固定资产缺少本期折旧记录，后续计提前须补提，已结月份须先反结账"
    else:
        s3, d3 = "pass", "无待核对的本期折旧记录"
    checks.append({
        "id": 3, "name": "折旧计提", "status": s3, "detail": d3,
        "items": [f"{code} {name}" for code, name in missing] if "assets:manage" in permissions else [],
    })

    # 4. Trial balance and per-account reconciliation.
    checks.append({
        "id": 4, "name": "试算平衡",
        "status": "fail" if review.trial_issue else "pass",
        "detail": review.trial_issue or "期初、发生额、期末借贷平衡，科目余额与记账分录一致",
    })

    # 5. Check the actual side, including legacy signed balances.
    closing_net = AccountBalance.closing_debit - AccountBalance.closing_credit
    reverse = (await db.execute(
        select(AccountModel.code, AccountModel.name, closing_net)
        .join(AccountModel, AccountBalance.account_id == AccountModel.id)
        .where(
            AccountBalance.period_id == period_id,
            ((AccountModel.dc_type == "D") & (closing_net < 0))
            | ((AccountModel.dc_type == "C") & (closing_net > 0)),
        )
        .order_by(AccountModel.code)
    )).all()
    checks.append({
        "id": 5, "name": "异常科目余额", "status": "warn" if reverse else "pass",
        "detail": f"{len(reverse)} 个科目存在反向余额" if reverse else "无异常余额",
        "items": [
            f"{code} {name} · {'借' if net > 0 else '贷'} {abs(net):,.2f} 元"
            for code, name, net in reverse
        ] if "ledger:read" in permissions else [],
    })

    # 6. Bank unreconciled items
    from app.services.bank_reconciliation import bank_reconciliation_check
    s6, d6 = await bank_reconciliation_check(db, period_id)
    if s6 == "warn" and "cashier:use" not in permissions:
        d6 = "银行未达账需由出纳核对"
    checks.append({"id": 6, "name": "银行未达账", "status": s6, "detail": d6})

    # 7. The same residuals block the actual close under the period lock.
    checks.append(review.carry.check())

    # 8. Tax accrual
    s8, d8 = "warn", "请确认本月税金已计提（所得税、增值税等）"
    checks.append({"id": 8, "name": "税金计提", "status": s8, "detail": d8})

    # 9. Provisional entries
    s9, d9 = "warn", "尚未自动核对暂估清理，请人工核对暂估入账和冲回记录"
    checks.append({"id": 9, "name": "暂估清理", "status": s9, "detail": d9})

    # 10. Period status
    issue = review.period_issue
    s10, d10 = ("fail", issue) if issue else ("pass", "期间已打开")
    checks.append({"id": 10, "name": "期间状态", "status": s10, "detail": d10})

    # Summarize
    for c in checks:
        if c["status"] == "pass":
            pass_count += 1
        elif c["status"] == "fail":
            fail_count += 1
        else:
            warn_count += 1

    from app.schemas.period import PeriodCheckItem

    check_items = [PeriodCheckItem(**c) for c in checks]

    return AIProceedCheckResponse(
        period_id=period_id,
        checks=check_items,
        summary={"pass": pass_count, "warn": warn_count, "fail": fail_count},
        can_close=fail_count == 0 and period.status == "open",
    )
