"""Reports and financial statements routes (§3.6, §3.7).

Reports (§3.6):
  GET /reports/ledger-range               — 跨期账簿查询
  GET /reports/trial-balance              — 科目余额表
  GET /reports/general-ledger             — 总账
  GET /reports/detail-ledger/{account_id} — 三栏明细账
  GET /reports/multi-column-ledger/{account_id} — 多栏明细账
  GET /reports/journal                    — 序时账
  GET /reports/quantity-ledger/{account_id}   — 数量金额账

Statements (§3.7):
  GET  /statements/balance-sheet — 资产负债表
  GET  /statements/income        — 利润表
  GET  /statements/cash-flow     — 现金流量表
  GET  /statements/templates     — 报表模板列表
  POST /statements/export        — 导出报表
"""

from uuid import UUID

from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import CTE

from app.core.database import get_db
from app.core.security import get_current_user, require_permission
from app.services.working_period import report_period
from app.models.user import User
from app.models.voucher import Voucher, VoucherEntry
from app.schemas.report import (
    BalanceSheetResponse,
    CashFlowStatementResponse,
    DetailLedgerResponse,
    GeneralLedgerResponse,
    IncomeStatementResponse,
    JournalResponse,
    MultiColumnLedgerColumn,
    MultiColumnLedgerResponse,
    MultiColumnLedgerRow,
    QuantityLedgerResponse,
    StatementExportRequest,
    StatementItem,
    StatementSection,
    TrialBalanceResponse,
)
from app.services.account_structure import ensure_statement_types
from app.services.carry_review import is_profit_account
from app.services.ledger_range import LedgerMode, LedgerRange, ledger_range
from app.services.ledger_scope import balance_direction, ledger_scope

report_router = APIRouter()
statement_router = APIRouter()


def _content_disposition_attachment(filename: str) -> str:
    """Build a standards-compliant attachment header for UTF-8 filenames."""
    ascii_fallback = "".join(ch if ord(ch) < 128 else "_" for ch in filename)
    encoded_filename = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_filename}"


# ── Reports (§3.6) ────────────────────────────────────────────


@report_router.get("/ledger-range", response_model=LedgerRange)
async def get_ledger_range(
    from_period_id: UUID,
    to_period_id: UUID,
    mode: LedgerMode,
    account_id: UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LedgerRange:
    """跨期查询科目余额、总账、明细账或序时账，余额借正贷负。"""
    permission = "report:read" if mode == "balance" else "ledger:read"
    await require_permission(permission)(current_user)
    return await ledger_range(db, from_period_id, to_period_id, mode, account_id, page, page_size)


@report_router.get("/trial-balance", response_model=TrialBalanceResponse)
async def trial_balance(
    period_id: UUID = Query(...),
    level: int = Query(None, ge=1, le=4),
    include_zero: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> TrialBalanceResponse:
    """科目余额表 — trial balance with tree structure (§7.2)."""
    from app.core.cache import TRIAL_BALANCE_TTL, cache_get_json, cache_set_json
    from app.models.period import AccountBalance, Period
    from app.models.account import Account as AccountModel
    from app.schemas.report import TrialBalanceRow, TrialBalanceSummary

    # 0. Cache lookup. Normalize params: report_interpreter calls this
    # function directly, so `level`/`include_zero` may be Query defaults.
    level_key = level if isinstance(level, int) else "all"
    zero_key = include_zero if isinstance(include_zero, bool) else False
    cache_key = f"trial-balance:{period_id}:{level_key}:{zero_key}"
    # 1. Get period info
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    metadata = await report_period(db, period)

    # Reopening a previous month changes the warning even on a cache hit.
    cached = await cache_get_json(cache_key)
    if cached is not None:
        return TrialBalanceResponse.model_validate({**cached, "period": metadata})

    # Include disabled ancestors so historical balances can roll up.
    acct_result = await db.execute(
        select(AccountModel)
        .order_by(AccountModel.code)
    )
    accounts: list[AccountModel] = list(acct_result.scalars().all())

    # 3. Get all balances for this period
    bal_result = await db.execute(
        select(AccountBalance).where(AccountBalance.period_id == period_id)
    )
    balances: dict[UUID, AccountBalance] = {
        b.account_id: b for b in bal_result.scalars().all()
    }

    # 4. Build account tree
    # Keep unused disabled branches out of the account selector, even when
    # zero balances are requested. A recorded snapshot always takes priority.
    visible = {a.id for a in accounts if a.is_enabled or a.id in balances}
    for account in sorted(accounts, key=lambda a: a.level, reverse=True):
        if account.id in visible and account.parent_id:
            visible.add(account.parent_id)
    children_by_parent: dict[UUID, list[AccountModel]] = {}
    roots: list[AccountModel] = []

    for acct in accounts:
        if acct.id not in visible:
            continue
        if acct.parent_id:
            children_by_parent.setdefault(acct.parent_id, []).append(acct)
        else:
            roots.append(acct)

    # 5. Build rows recursively
    def _build_row(acct: AccountModel) -> TrialBalanceRow:
        bal = balances.get(acct.id)
        opening_debit = bal.opening_debit if bal else Decimal("0")
        opening_credit = bal.opening_credit if bal else Decimal("0")
        current_debit = bal.current_debit if bal else Decimal("0")
        current_credit = bal.current_credit if bal else Decimal("0")
        closing_debit = bal.closing_debit if bal else Decimal("0")
        closing_credit = bal.closing_credit if bal else Decimal("0")

        # Direction-aware display balance
        if acct.dc_type == "D":
            opening_balance = opening_debit - opening_credit
            closing_balance = closing_debit - closing_credit
        else:
            opening_balance = opening_credit - opening_debit
            closing_balance = closing_credit - closing_debit

        # Aggregate children
        child_rows: list[TrialBalanceRow] = []
        for child in children_by_parent.get(acct.id, []):
            child_row = _build_row(child)
            # Add child amounts to parent
            opening_debit += child_row.opening_debit
            opening_credit += child_row.opening_credit
            current_debit += child_row.current_debit
            current_credit += child_row.current_credit
            closing_debit += child_row.closing_debit
            closing_credit += child_row.closing_credit

            # Skip zero-balance children if not include_zero
            if (not isinstance(level, int) or child.level <= level) and (include_zero or _has_balance(child_row)):
                child_rows.append(child_row)

        # Recalculate parent's display balance after aggregation
        if acct.dc_type == "D":
            opening_balance = opening_debit - opening_credit
            closing_balance = closing_debit - closing_credit
        else:
            opening_balance = opening_credit - opening_debit
            closing_balance = closing_credit - closing_debit

        return TrialBalanceRow(
            account_id=acct.id,
            code=acct.code,
            name=acct.name,
            level=acct.level,
            opening_debit=opening_debit,
            opening_credit=opening_credit,
            current_debit=current_debit,
            current_credit=current_credit,
            closing_debit=closing_debit,
            closing_credit=closing_credit,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            children=child_rows,
        )

    rows = [_build_row(r) for r in roots]

    # Filter out zero-balance roots
    if not include_zero:
        rows = [r for r in rows if _has_balance(r)]

    # 6. Compute summary
    def _sum(fn):
        return sum((fn(r) for r in rows), Decimal("0"))

    summary = TrialBalanceSummary(
        total_opening_debit=_sum(lambda r: r.opening_debit),
        total_opening_credit=_sum(lambda r: r.opening_credit),
        total_current_debit=_sum(lambda r: r.current_debit),
        total_current_credit=_sum(lambda r: r.current_credit),
        total_closing_debit=_sum(lambda r: r.closing_debit),
        total_closing_credit=_sum(lambda r: r.closing_credit),
    )

    response = TrialBalanceResponse(
        period=metadata,
        rows=rows,
        summary=summary,
    )
    # Cache the JSON-safe dump; invalidated on posting, TTL as backstop.
    await cache_set_json(
        cache_key, response.model_dump(mode="json"), TRIAL_BALANCE_TTL
    )
    return response


def _has_balance(row) -> bool:
    """Check if a TrialBalanceRow (or any descendant) has non-zero balances."""
    if any(
        v != Decimal("0")
        for v in [
            row.opening_debit, row.opening_credit,
            row.current_debit, row.current_credit,
            row.closing_debit, row.closing_credit,
        ]
    ):
        return True
    return any(_has_balance(c) for c in row.children)


@report_router.get("/general-ledger", response_model=GeneralLedgerResponse)
async def general_ledger(
    period_id: UUID = Query(...),
    account_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("ledger:read")),
) -> GeneralLedgerResponse:
    """总账 — general ledger for an account and all its descendants."""
    from app.models.period import Period
    from app.models.account import Account as AccountModel
    from app.schemas.report import GeneralLedgerRow

    # 1. Get account
    acct_result = await db.execute(
        select(AccountModel).where(AccountModel.id == account_id)
    )
    account = acct_result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="科目不存在")

    # 2. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    codes, net = await ledger_scope(db, account_id, period_id)
    opening_balance = net if account.dc_type == "D" else -net

    # 4. Query posted entries for this account in the period
    entry_result = await db.execute(
        select(VoucherEntry, Voucher)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .where(
            VoucherEntry.account_id.in_(codes.keys()),
            Voucher.period_id == period_id,
            Voucher.in_ledger(),
        )
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)
    )

    rows: list[GeneralLedgerRow] = []
    running = opening_balance

    for entry, voucher in entry_result:
        diff = entry.debit_amount - entry.credit_amount
        if account.dc_type == "D":
            running += diff
            direction = "借" if running >= 0 else "贷"
        else:
            running = running + entry.credit_amount - entry.debit_amount
            direction = "贷" if running >= 0 else "借"

        rows.append(GeneralLedgerRow(
            date=voucher.date,
            voucher_no=voucher.voucher_no,
            summary=entry.summary,
            account_code=codes[entry.account_id],
            debit=entry.debit_amount,
            credit=entry.credit_amount,
            balance_direction=direction,
            balance=abs(running),
        ))

    return GeneralLedgerResponse(
        period={"year": period.year, "month": period.month},
        account={"id": str(account.id), "code": account.code, "name": account.name},
        opening_balance=opening_balance,
        opening_direction=balance_direction(net, account.dc_type),
        closing_direction=rows[-1].balance_direction if rows else balance_direction(net, account.dc_type),
        rows=rows,
        closing_balance=abs(running) if rows else opening_balance,
    )


@report_router.get("/detail-ledger/{account_id}", response_model=DetailLedgerResponse)
async def detail_ledger(
    account_id: UUID,
    period_id: UUID = Query(...),
    date_from: str = Query(None),
    date_to: str = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("ledger:read")),
) -> DetailLedgerResponse:
    """三栏明细账 — three-column detail ledger with debit/credit/balance."""
    from datetime import datetime
    from app.models.period import Period
    from app.models.account import Account as AccountModel
    from app.schemas.report import DetailLedgerRow

    # 1. Get account
    acct_result = await db.execute(
        select(AccountModel).where(AccountModel.id == account_id)
    )
    account = acct_result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="科目不存在")

    # 2. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    codes, net = await ledger_scope(db, account_id, period_id)

    from sqlalchemy import func

    def parse_bound(value: str | None):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail=f"日期格式错误: {value}")

    start, end = parse_bound(date_from), parse_bound(date_to)
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="起始日期不能晚于截止日期")

    # A range limits displayed rows and turnover. Earlier entries in this
    # same period still determine the opening balance of the selected range.
    query = (
        select(VoucherEntry, Voucher)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .where(
            VoucherEntry.account_id.in_(codes.keys()),
            Voucher.period_id == period_id,
            Voucher.in_ledger(),
        )
    )
    if start:
        earlier = query.where(Voucher.date < start).with_only_columns(
            func.sum(VoucherEntry.debit_amount - VoucherEntry.credit_amount)
        )
        net += await db.scalar(earlier) or Decimal("0")
        query = query.where(Voucher.date >= start)
    if end:
        query = query.where(Voucher.date <= end)
    opening_balance = net if account.dc_type == "D" else -net
    opening_direction = balance_direction(net, account.dc_type)

    query = query.order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)

    result = await db.execute(query)

    rows: list[DetailLedgerRow] = []
    running = opening_balance
    current_debit = Decimal("0")
    current_credit = Decimal("0")

    for entry, voucher in result:
        current_debit += entry.debit_amount
        current_credit += entry.credit_amount

        if account.dc_type == "D":
            running = running + entry.debit_amount - entry.credit_amount
            direction = "借" if running >= 0 else "贷"
        else:
            running = running + entry.credit_amount - entry.debit_amount
            direction = "贷" if running >= 0 else "借"

        rows.append(DetailLedgerRow(
            date=voucher.date,
            voucher_no=voucher.voucher_no,
            summary=entry.summary,
            account_code=codes[entry.account_id],
            debit=entry.debit_amount,
            credit=entry.credit_amount,
            balance_direction=direction,
            balance=abs(running),
        ))

    if account.dc_type == "D":
        closing_balance = running
        closing_direction = "借" if closing_balance >= 0 else "贷"
    else:
        closing_balance = running
        closing_direction = "贷" if closing_balance >= 0 else "借"

    return DetailLedgerResponse(
        period={"year": period.year, "month": period.month},
        account={"id": str(account.id), "code": account.code, "name": account.name},
        opening_balance=abs(opening_balance),
        opening_direction=opening_direction,
        rows=rows,
        current_debit=current_debit,
        current_credit=current_credit,
        closing_balance=abs(closing_balance),
        closing_direction=closing_direction,
    )


@report_router.get(
    "/multi-column-ledger/{account_id}",
    response_model=MultiColumnLedgerResponse,
)
async def multi_column_ledger(
    account_id: UUID,
    period_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("ledger:read")),
) -> MultiColumnLedgerResponse:
    """多栏明细账 — multi-column detail ledger by counterparty accounts.

    For a given account, find all posted vouchers where it appears.
    For each voucher, show the amounts broken down by the other accounts
    (对方科目/counterparty accounts) in the same voucher as dynamic columns.

    Columns are sorted by account code; each column has its own debit/credit
    sub-columns showing the amount for that counterparty account in each row.
    """
    from collections import defaultdict
    from app.models.period import Period
    from app.models.account import Account as AccountModel

    # 1. Get account
    acct_result = await db.execute(
        select(AccountModel).where(AccountModel.id == account_id)
    )
    account = acct_result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="科目不存在")

    # 2. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    # 3. Find all vouchers where this account appears (posted only)
    voucher_subq = (
        select(Voucher.id)
        .join(VoucherEntry, VoucherEntry.voucher_id == Voucher.id)
        .where(
            VoucherEntry.account_id == account_id,
            Voucher.period_id == period_id,
            Voucher.in_ledger(),
        )
        .distinct()
        .subquery()
    )

    # 4. Get ALL entries for these vouchers (including the target account)
    all_entries_result = await db.execute(
        select(VoucherEntry, Voucher, AccountModel)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .join(AccountModel, VoucherEntry.account_id == AccountModel.id)
        .where(Voucher.id.in_(select(voucher_subq.c.id)))
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)
    )

    # 5. Build data structures
    # voucher_id -> {summary, date, voucher_no, entries: {account_code: {debit, credit}}}
    voucher_data: dict = {}
    counterparty_codes: set[str] = set()
    account_code_map: dict[str, str] = {}  # code -> name

    for entry, voucher, entry_account in all_entries_result:
        vid = voucher.id
        if vid not in voucher_data:
            voucher_data[vid] = {
                "date": voucher.date,
                "voucher_no": voucher.voucher_no,
                "entries": {},
                "summary": "",
            }
            # Use the target account's entry summary for the row

        code = entry_account.code
        name = entry_account.name
        account_code_map[code] = name

        if code not in voucher_data[vid]["entries"]:
            voucher_data[vid]["entries"][code] = {
                "debit": Decimal("0"),
                "credit": Decimal("0"),
            }
        voucher_data[vid]["entries"][code]["debit"] += entry.debit_amount
        voucher_data[vid]["entries"][code]["credit"] += entry.credit_amount

        # Track the target account's summary
        if str(entry.account_id) == str(account_id):
            voucher_data[vid]["summary"] = entry.summary

        # Track counterparty columns (exclude the target account itself)
        if code != account.code:
            counterparty_codes.add(code)

    # 6. Sort counterparty columns by code
    sorted_columns = sorted(counterparty_codes)

    # 7. Build rows
    rows: list[MultiColumnLedgerRow] = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")

    for vid in sorted(voucher_data.keys(), key=lambda v: (
        voucher_data[v]["date"], voucher_data[v]["voucher_no"]
    )):
        vd = voucher_data[vid]
        entries = vd["entries"]

        # Amounts for the target account (this row's totals)
        target = entries.get(account.code, {"debit": Decimal("0"), "credit": Decimal("0")})
        row_debit = target["debit"]
        row_credit = target["credit"]
        total_debit += row_debit
        total_credit += row_credit

        # Build column values — only for counterparty accounts
        column_values: dict[str, dict] = {}
        for col_code in sorted_columns:
            if col_code in entries:
                col = entries[col_code]
                column_values[col_code] = {
                    "debit": str(col["debit"]),
                    "credit": str(col["credit"]),
                }
            else:
                column_values[col_code] = {"debit": "0", "credit": "0"}

        rows.append(MultiColumnLedgerRow(
            date=vd["date"],
            voucher_no=vd["voucher_no"],
            summary=vd["summary"],
            column_values=column_values,
            total_debit=row_debit,
            total_credit=row_credit,
        ))

    # 8. Build columns
    columns = [
        MultiColumnLedgerColumn(
            account_code=code, account_name=account_code_map[code]
        )
        for code in sorted_columns
    ]

    return MultiColumnLedgerResponse(
        period={"year": period.year, "month": period.month},
        account={"id": str(account.id), "code": account.code, "name": account.name},
        columns=columns,
        rows=rows,
        total_debit=total_debit,
        total_credit=total_credit,
    )


@report_router.get("/journal", response_model=JournalResponse)
async def journal(
    period_id: UUID = Query(...),
    date_from: str = Query(None),
    date_to: str = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("ledger:read")),
) -> JournalResponse:
    """序时账 — chronological journal listing all posted entries."""
    from datetime import date as dt_date, datetime
    from app.models.period import Period
    from app.models.account import Account as AccountModel
    from app.schemas.report import JournalRow
    from sqlalchemy.orm import selectinload

    # 1. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    # 2. Query posted entries
    query = (
        select(VoucherEntry, Voucher, AccountModel)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .join(AccountModel, VoucherEntry.account_id == AccountModel.id)
        .where(
            Voucher.period_id == period_id,
            Voucher.in_ledger(),
        )
    )

    if date_from:
        try:
            start = datetime.strptime(date_from, "%Y-%m-%d").date()
            query = query.where(Voucher.date >= start)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"日期格式错误: {date_from}")
    if date_to:
        try:
            end = datetime.strptime(date_to, "%Y-%m-%d").date()
            query = query.where(Voucher.date <= end)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"日期格式错误: {date_to}")

    query = query.order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)

    result = await db.execute(query)

    rows: list[JournalRow] = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")

    for entry, voucher, account in result:
        total_debit += entry.debit_amount
        total_credit += entry.credit_amount
        rows.append(JournalRow(
            date=voucher.date,
            voucher_no=voucher.voucher_no,
            account_code=account.code,
            account_name=account.name,
            summary=entry.summary,
            debit=entry.debit_amount,
            credit=entry.credit_amount,
        ))

    return JournalResponse(
        period={"year": period.year, "month": period.month},
        rows=rows,
        total_debit=total_debit,
        total_credit=total_credit,
    )


@report_router.get("/quantity-ledger/{account_id}", response_model=QuantityLedgerResponse)
async def quantity_ledger(
    account_id: UUID,
    period_id: UUID = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("ledger:read")),
) -> QuantityLedgerResponse:
    """数量金额账 — quantity and amount ledger for inventory-type accounts."""
    from app.models.account import Account as AccountModel
    from app.models.period import AccountBalance, OpeningDetail, Period
    from app.schemas.report import QuantityLedgerRow

    # 1. Get account, verify is_quantity
    acct_result = await db.execute(
        select(AccountModel).where(AccountModel.id == account_id)
    )
    account = acct_result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="科目不存在")
    if not account.is_quantity:
        raise HTTPException(status_code=400, detail="该科目未启用数量核算")

    # 2. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")

    # Amount openings already include the initial trial balance. Rebuild the
    # quantity side from cutover lots plus earlier posted periods, including reversals.
    from sqlalchemy import case, func

    opening_amt = await db.scalar(
        select(AccountBalance.opening_debit - AccountBalance.opening_credit)
        .where(AccountBalance.period_id == period_id, AccountBalance.account_id == account_id)
    ) or Decimal("0")
    prior_qty, prior_amt, missing = (await db.execute(
        select(
            func.sum(case((VoucherEntry.debit_amount > 0, VoucherEntry.quantity), else_=-VoucherEntry.quantity)),
            func.sum(VoucherEntry.debit_amount - VoucherEntry.credit_amount),
            func.sum(case((func.coalesce(VoucherEntry.quantity, 0) <= 0, 1), else_=0)),
        )
        .select_from(VoucherEntry)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .join(Period, Voucher.period_id == Period.id)
        .where(
            VoucherEntry.account_id == account_id,
            Voucher.in_ledger(),
            Period.year * 12 + Period.month < period.year * 12 + period.month,
        )
    )).one()
    initial_qty, initial_amt = (await db.execute(
        select(
            func.sum(case((OpeningDetail.amount > 0, OpeningDetail.quantity), else_=-OpeningDetail.quantity)),
            func.sum(OpeningDetail.amount),
        )
        .join(Period, OpeningDetail.period_id == Period.id)
        .where(
            OpeningDetail.account_id == account_id,
            Period.year * 12 + Period.month <= period.year * 12 + period.month,
        )
    )).one()
    opening_qty = (initial_qty or Decimal("0")) + (prior_qty or Decimal("0"))
    incomplete = bool(missing) or (initial_amt or Decimal("0")) + (prior_amt or Decimal("0")) != opening_amt

    # Only show this month’s movements in the detail rows.
    result = await db.execute(
        select(VoucherEntry, Voucher)
        .join(Voucher, VoucherEntry.voucher_id == Voucher.id)
        .where(
            VoucherEntry.account_id == account_id,
            Voucher.period_id == period_id,
            Voucher.in_ledger(),
        )
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)
    )

    rows: list[QuantityLedgerRow] = []
    qty_bal = opening_qty
    amt_bal = opening_amt

    for entry, voucher in result:
        qty = entry.quantity or Decimal("0")
        incomplete |= qty <= 0
        price = entry.price or Decimal("0")
        debit = entry.debit_amount
        credit = entry.credit_amount

        # Debit=increase(in), Credit=decrease(out) for inventory accounts
        if debit > 0:
            qty_in = qty
            amt_in = debit
            qty_out = Decimal("0")
            amt_out = Decimal("0")
        else:
            qty_in = Decimal("0")
            amt_in = Decimal("0")
            qty_out = qty
            amt_out = credit

        qty_bal = qty_bal + qty_in - qty_out
        amt_bal = amt_bal + amt_in - amt_out

        # Unit price: prefer the recorded entry price; derive amount/qty
        # as fallback (P6 — 数量金额账单价显示).
        def _unit_price(amount: Decimal, quantity: Decimal) -> Decimal | None:
            if price > 0:
                return price
            if quantity > 0 and amount > 0:
                return (amount / quantity).quantize(Decimal("0.0001"))
            return None

        rows.append(QuantityLedgerRow(
            date=voucher.date,
            voucher_no=voucher.voucher_no,
            summary=entry.summary,
            quantity_in=qty_in,
            amount_in=amt_in,
            quantity_out=qty_out,
            amount_out=amt_out,
            quantity_balance=qty_bal,
            amount_balance=amt_bal,
            unit_price_in=_unit_price(amt_in, qty_in) if qty_in > 0 else None,
            unit_price_out=_unit_price(amt_out, qty_out) if qty_out > 0 else None,
        ))

    return QuantityLedgerResponse(
        period={"year": period.year, "month": period.month},
        account={"id": str(account.id), "code": account.code, "name": account.name},
        unit=account.quantity_unit or "",
        opening_quantity=opening_qty,
        opening_amount=opening_amt,
        quantity_warning=(
            "数量只汇总已记录的期初明细和分录。期初数量未分配或分录不完整，请核对期初和历史凭证。"
            if incomplete else None
        ),
        total_quantity_in=sum((r.quantity_in for r in rows), Decimal("0")),
        total_amount_in=sum((r.amount_in for r in rows), Decimal("0")),
        total_quantity_out=sum((r.quantity_out for r in rows), Decimal("0")),
        total_amount_out=sum((r.amount_out for r in rows), Decimal("0")),
        rows=rows,
        closing_quantity=qty_bal,
        closing_amount=amt_bal,
    )


# ── Financial Statements (§3.7) ───────────────────────────────


# The layout defines both display order and the standard four-digit prefixes.
# A prefix only applies within its declared account type.
_BALANCE_SHEET_SECTIONS = (
    ("流动资产", "asset", {
        "货币资金": ("1001", "1002", "1012"),
        "应收账款": ("1122",),
        "预付账款": ("1123",),
        "其他应收款": ("1221",),
        "存货": ("1403", "1405", "1406", "1407", "1408"),
        "其他流动资产": (),
    }),
    ("非流动资产", "asset", {
        "固定资产": ("1601",),
        "累计折旧": ("1602",),
        "无形资产": ("1701",),
        "其他非流动资产": (),
    }),
    ("流动负债", "liability", {
        "短期借款": ("2001",),
        "应付账款": ("2202",),
        "应付职工薪酬": ("2211",),
        "应交税费": ("2221",),
        "其他应付款": ("2241",),
        "其他流动负债": (),
    }),
    ("非流动负债", "liability", {
        "长期借款": ("2501",),
        "其他非流动负债": (),
    }),
    ("所有者权益", "equity", {
        "实收资本": ("4001",),
        "资本公积": ("4002",),
        "盈余公积": ("4101",),
        "未分配利润": ("4103", "4104"),
        "其他权益": (),
    }),
)
_BALANCE_SHEET_PREFIXES = {
    (kind, prefix): name
    for _, kind, items in _BALANCE_SHEET_SECTIONS
    for name, prefixes in items.items()
    for prefix in prefixes
}


def _balance_sheet_line(kind: str, code: str) -> str:
    """Assign one line per snapshot, including custom and contra accounts."""
    if kind in ("revenue", "expense"):
        # Untransferred results net to zero once posted to 4103/4104.
        return "未分配利润"
    prefix = code[:4]
    standard = _BALANCE_SHEET_PREFIXES.get((kind, prefix))
    if standard:
        return standard
    if kind == "equity":
        return "其他权益"
    # Keep the existing current/non-current ranges for unmapped account codes.
    number = int(code) if code.isdecimal() else 0
    if kind == "asset":
        return "其他流动资产" if number < 1600 else "其他非流动资产"
    if kind == "liability":
        return "其他流动负债" if number < 2500 else "其他非流动负债"
    raise HTTPException(status_code=409, detail=f"科目 {code} 的类型无法归入资产负债表，请核对科目类型")


def _statement_groups(standard: ColumnElement, kinds: tuple[str, ...]) -> CTE:
    """Inherit the first recognized line along each branch, including disabled detail codes."""
    from sqlalchemy import func

    from app.models.account import Account

    groups = (
        select(Account.id, standard.label("line"))
        .where(Account.parent_id.is_(None), Account.type.in_(kinds))
        .cte(recursive=True)
    )
    return groups.union(
        select(Account.id, func.coalesce(groups.c.line, standard))
        .join(groups, Account.parent_id == groups.c.id)
    )


@statement_router.get("/balance-sheet", response_model=BalanceSheetResponse)
async def balance_sheet(
    period_id: UUID = Query(...),
    template_id: UUID = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> BalanceSheetResponse:
    """资产负债表 — balance sheet (§3.7).

    Returns a formatted balance sheet with current/non-current assets,
    current/non-current liabilities, and equity sections.
    """
    from app.models.period import AccountBalance, Period
    from app.models.account import Account as AccountModel

    # 1. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    metadata = await report_period(db, period)
    await ensure_statement_types(db, {period_id})

    # Only recognized prefixes of this type may determine a descendant's line.
    from sqlalchemy import case, func, or_

    prefix = func.substr(AccountModel.code, 1, 4)
    kinds = ("asset", "liability", "equity")
    recognized = or_(*(
        (AccountModel.type == kind) & prefix.in_([code for k, code in _BALANCE_SHEET_PREFIXES if k == kind])
        for kind in kinds
    ))
    groups = _statement_groups(case((recognized, prefix)), kinds)

    # Only snapshots have amounts. Retired accounts still contribute on both dates.
    rows = await db.execute(
        select(
            AccountModel.type, func.coalesce(groups.c.line, AccountModel.code),
            AccountBalance, is_profit_account(include_distribution=True),
        )
        .select_from(AccountModel)
        .join(AccountBalance, AccountBalance.account_id == AccountModel.id)
        .outerjoin(groups, groups.c.id == AccountModel.id)
        .where(AccountBalance.period_id == period_id)
    )
    lines = {
        name: StatementItem(name=name)
        for _, _, items in _BALANCE_SHEET_SECTIONS for name in items
    }
    for kind, code, balance, retained in rows:
        opening = balance.opening_debit - balance.opening_credit
        closing = balance.closing_debit - balance.closing_credit
        if not opening and not closing:
            continue
        item = lines["未分配利润" if retained else _balance_sheet_line(kind, code)]
        # Credit balances reduce assets, debit balances reduce liabilities/equity.
        item.opening += opening if kind == "asset" else -opening
        item.closing += closing if kind == "asset" else -closing

    result_sections: list[StatementSection] = []
    totals_assets = {"opening": Decimal("0"), "closing": Decimal("0")}
    totals_liab_eq = {"opening": Decimal("0"), "closing": Decimal("0")}
    for label, kind, names in _BALANCE_SHEET_SECTIONS:
        items = [lines[name] for name in names]
        opening = sum(item.opening for item in items)
        closing = sum(item.closing for item in items)
        result_sections.append(StatementSection(
            label=label, items=items,
            subtotal={"opening": str(opening), "closing": str(closing)},
        ))
        totals = totals_assets if kind == "asset" else totals_liab_eq
        totals["opening"] += opening
        totals["closing"] += closing

    return BalanceSheetResponse(
        period=metadata,
        template={"name": "一般企业", "id": "default"},
        sections=result_sections,
        totals={
            "assets": {
                "closing": str(totals_assets["closing"]),
                "opening": str(totals_assets["opening"]),
            },
            "liabilities_equity": {
                "closing": str(totals_liab_eq["closing"]),
                "opening": str(totals_liab_eq["opening"]),
            },
        },
    )


# Account prefixes take precedence over the two fallback rows, even when
# the specific line (e.g. income tax) comes later in the printed statement.
_INCOME_SECTIONS = {
    "一、营业收入": {"6001": "营业收入", "6051": "其他业务收入"},
    "减：营业成本": {
        "6401": "营业成本", "6402": "其他业务成本", "6403": "税金及附加",
        "6601": "销售费用", "6602": "管理费用", "6603": "财务费用",
        "6701": "信用减值损失", "expense": "其他费用",
    },
    "加：其他收益": {
        "6111": "投资收益", "6101": "公允价值变动收益",
        "6301": "营业外收入", "revenue": "其他收益",
    },
    "减：营业外支出": {"6711": "营业外支出"},
    "减：所得税费用": {"6801": "所得税费用"},
}


def _income_closings(period_ids: set[UUID] | Select, december_ids: set[UUID] | Select):
    """Identify pure P&L transfers to 本年利润 and their posted reversals."""
    from app.models.account import Account
    from app.models.period import CarryForward

    posted = Voucher.in_ledger() & Voucher.period_id.in_(period_ids)
    pnl = Account.type.in_(("revenue", "expense"))
    profit = is_profit_account()

    def has_line(condition):
        return (
            select(VoucherEntry.id)
            .join(Account, Account.id == VoucherEntry.account_id)
            .where(VoucherEntry.voucher_id == Voucher.id, condition)
            .exists()
        )

    # A break-even template omits the zero-valued 4103 line. Only the
    # recorded target (not today's editable template) identifies that close.
    zero_to_profit = (
        select(CarryForward.id)
        .join(Account, Account.id == CarryForward.to_account_id)
        .where(
            CarryForward.voucher_id == Voucher.id,
            CarryForward.period_id == Voucher.period_id,
            CarryForward.amount == 0,
            profit,
        )
        .exists()
    )
    exclusive = ~has_line(~(pnl | profit))
    if isinstance(december_ids, Select) or december_ids:
        from sqlalchemy import case, func

        # A December voucher may include both P&L -> 4103 and 4103 -> 4104.
        # Match the entire distribution against the opposite side of 4103,
        # including any opening profit/loss. A direct P&L -> 4104 posting
        # or a payment bundled with the closing is not enough evidence.
        retained = is_profit_account(include_distribution=True)

        def covered(profit_side, distribution_side):
            # Both trees are in retained. The first CASE arm isolates 4103.
            difference = case((profit, profit_side), (retained, -distribution_side), else_=0)
            return func.round(func.sum(difference), 2) >= 0

        debit, credit = VoucherEntry.debit_amount, VoucherEntry.credit_amount
        paired = (
            select(VoucherEntry.voucher_id)
            .join(Account, Account.id == VoucherEntry.account_id)
            .where(VoucherEntry.voucher_id == Voucher.id)
            .group_by(VoucherEntry.voucher_id)
            .having(
                func.max(case((pnl | retained, 0), else_=1)) == 0,
                covered(debit, credit),
                covered(credit, debit),
            )
            .exists()
        )
        exclusive |= Voucher.period_id.in_(december_ids) & paired

    # Apply the same test to manual, imported and generated vouchers. A
    # transfer from inventory to cost, or a mixed voucher, stays in activity.
    closing = (
        select(Voucher.id.label("voucher_id"))
        .where(
            posted,
            Voucher.reversed_voucher_id.is_(None),
            has_line(profit) | zero_to_profit,
            has_line(pnl),
            exclusive,
        )
        .cte("income_closing", recursive=True)
    )
    return closing.union(
        select(Voucher.id)
        .join(closing, Voucher.reversed_voucher_id == closing.c.voucher_id)
        .where(posted)
    )


def _income_activity(period_ids: set[UUID] | Select, december_ids: set[UUID] | Select):
    """Signed monthly activity, excluding only profit-closing adjustments."""
    from sqlalchemy import case, func
    from app.models.account import Account
    from app.models.period import AccountBalance

    closing = _income_closings(period_ids, december_ids)
    adjustments = (
        select(
            Voucher.period_id, VoucherEntry.account_id,
            func.sum(VoucherEntry.credit_amount - VoucherEntry.debit_amount).label("net"),
        )
        .join(VoucherEntry, VoucherEntry.voucher_id == Voucher.id)
        .join(closing, closing.c.voucher_id == Voucher.id)
        .group_by(Voucher.period_id, VoucherEntry.account_id)
        .subquery()
    )

    # The first standard account in a branch sets the line for all of its
    # descendants, including local codes such as 6001 → SALES → 01. A custom
    # root can still contain standard branches, and retired accounts count.
    prefixes = [key for section in _INCOME_SECTIONS.values() for key in section if key.isdecimal()]
    prefix = func.substr(Account.code, 1, 4)
    standard = case((prefix.in_(prefixes), prefix))
    groups = _statement_groups(standard, ("revenue", "expense"))

    # Read snapshots and adjustments in one statement so a concurrent carry
    # cannot appear on only one side. Preserve activity from snapshot-only data.
    net = AccountBalance.current_credit - AccountBalance.current_debit
    return (
        select(
            func.coalesce(groups.c.line, Account.code).label("code"), Account.type, AccountBalance.period_id,
            (net - func.coalesce(adjustments.c.net, 0)).label("amount"),
        )
        .select_from(Account)
        .join(AccountBalance, AccountBalance.account_id == Account.id)
        .outerjoin(groups, groups.c.id == Account.id)
        .outerjoin(
            adjustments,
            (adjustments.c.account_id == AccountBalance.account_id)
            & (adjustments.c.period_id == AccountBalance.period_id),
        )
        .where(Account.type.in_(("revenue", "expense")), AccountBalance.period_id.in_(period_ids))
    )


def monthly_income() -> CTE:
    """One row per ledger month for read-only queries, including months without activity."""
    from sqlalchemy import func
    from app.models.period import Period

    activity = _income_activity(
        select(Period.id), select(Period.id).where(Period.month == 12),
    ).subquery()
    operating = func.substr(activity.c.code, 1, 4).in_(_INCOME_SECTIONS["一、营业收入"])
    return (
        select(
            Period.year, Period.month,
            func.coalesce(func.sum(activity.c.amount).filter(operating), 0).label("revenue"),
            func.coalesce(func.sum(activity.c.amount), 0).label("net_profit"),
        )
        .outerjoin(activity, activity.c.period_id == Period.id)
        .group_by(Period.year, Period.month)
        .cte("monthly_income")
    )


@statement_router.get("/income", response_model=IncomeStatementResponse)
async def income_statement(
    period_id: UUID = Query(...),
    template_id: UUID = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> IncomeStatementResponse:
    """利润表 — monthly activity, calendar YTD and the previous month's activity."""
    from app.models.period import Period

    period = await db.get(Period, period_id)
    if period is None:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    metadata = await report_period(db, period)

    # December is a comparison month for January, never part of January's YTD.
    prior_year, prior_month = (
        (period.year, period.month - 1) if period.month > 1 else (period.year - 1, 12)
    )
    periods = await db.execute(
        select(Period.id, Period.year, Period.month).where(
            ((Period.year == period.year) & (Period.month <= period.month))
            | ((Period.year == prior_year) & (Period.month == prior_month))
        )
    )
    month_ids = {(year, month): pid for pid, year, month in periods}
    period_ids = set(month_ids.values())
    await ensure_statement_types(db, period_ids)
    prior_id = month_ids.get((prior_year, prior_month))
    year_ids = {pid for (year, month), pid in month_ids.items() if year == period.year}

    # Preserve the API column names: closing = 本期, opening = 本年累计.
    columns = ("closing", "opening", "prior") if prior_id else ("closing", "opening")
    amounts = {
        key: {column: Decimal("0") for column in columns}
        for items in _INCOME_SECTIONS.values() for key in items
    }
    # January's prior-period comparison must use December's closing rules too.
    december_ids = {pid for (_, month), pid in month_ids.items() if month == 12}
    rows = await db.execute(_income_activity(period_ids, december_ids))
    for code, account_type, pid, amount in rows:
        line = amounts[code[:4]] if code[:4] in amounts else amounts[account_type]
        # Credit minus debit is the signed contribution to profit for both
        # revenues and expenses, including refunds on either side.
        if pid == period_id:
            line["closing"] += amount
        if pid in year_ids:
            line["opening"] += amount
        if pid == prior_id:
            line["prior"] += amount

    def subtotal(keys):
        return {
            column: str(sum((amounts[key][column] for key in keys), Decimal("0")))
            for column in columns
        }

    sections = [
        StatementSection(
            label=label,
            items=[StatementItem(name=name, **amounts[key]) for key, name in items.items()],
            subtotal=subtotal(items),
        )
        for label, items in _INCOME_SECTIONS.items()
    ]
    return IncomeStatementResponse(
        period=metadata,
        template={"name": "一般企业", "id": "default"},
        sections=sections,
        totals={
            "revenue": subtotal(_INCOME_SECTIONS["一、营业收入"]),
            "operating_profit": subtotal(amounts.keys() - {"6301", "6711", "6801"}),
            "net_profit": subtotal(amounts),
        },
    )


@statement_router.get("/cash-flow", response_model=CashFlowStatementResponse)
async def cash_flow(
    period_id: UUID = Query(...),
    template_id: UUID = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> CashFlowStatementResponse:
    """现金流量表 — cash flow statement (§3.7).

    Computes cash inflows/outflows from cash account movements in the period.
    Sections: operating, investing, financing activities.
    """
    from app.models.period import AccountBalance, Period
    from app.models.account import Account as AccountModel

    # 1. Get period
    period_result = await db.execute(
        select(Period).where(Period.id == period_id)
    )
    period = period_result.scalar_one_or_none()
    if not period:
        raise HTTPException(status_code=404, detail="会计期间不存在")
    metadata = await report_period(db, period)

    template = {"name": "一般企业", "id": "default"}

    from sqlalchemy import case
    from app.services.cash_flow import CashFlowError, Line, Posting, SECTIONS, account_groups, cash_items

    # Closing freezes each account's cash flag, including non-cash accounts.
    cash_flag = case(
        (Period.status == "closed", AccountBalance.is_cash_at_close),
        else_=AccountModel.is_cash.is_(True),
    )
    activity = await db.execute(
        select(
            AccountBalance.account_id, AccountModel.code,
            AccountBalance.current_debit, AccountBalance.current_credit, cash_flag,
        )
        .join(AccountModel, AccountModel.id == AccountBalance.account_id)
        .join(Period, Period.id == AccountBalance.period_id)
        .where(
            AccountBalance.period_id == period_id,
            (AccountBalance.current_debit != 0) | (AccountBalance.current_credit != 0),
        )
    )
    cash_ids: set[UUID] = set()
    net_cash_flow = Decimal("0")
    for account_id, code, debit, credit, is_cash in activity:
        if is_cash is None:
            raise HTTPException(status_code=409, detail=f"已结账科目 {code} 缺少现金分类快照，请核对")
        if is_cash:
            cash_ids.add(account_id)
            net_cash_flow += debit - credit

    # Fetch both sides of relevant vouchers and their posted originals in a
    # single query. UNION terminates even if an imported reversal link cycles.
    related = (
        select(Voucher.id, Voucher.reversed_voucher_id)
        .where(
            Voucher.period_id == period_id, Voucher.in_ledger(),
            Voucher.entries.any(VoucherEntry.account_id.in_(cash_ids)),
        )
        .cte("cash_vouchers", recursive=True)
    )
    related = related.union(
        select(Voucher.id, Voucher.reversed_voucher_id)
        .join(related, Voucher.id == related.c.reversed_voucher_id)
        .where(Voucher.in_ledger())
    )
    entries = await db.execute(
        select(
            Voucher.id, Voucher.voucher_no, Voucher.period_id, Voucher.reversed_voucher_id,
            AccountModel.code, AccountModel.type, cash_flag,
            VoucherEntry.debit_amount - VoucherEntry.credit_amount,
        )
        .select_from(Voucher)
        .join(related, related.c.id == Voucher.id)
        .join(VoucherEntry, VoucherEntry.voucher_id == Voucher.id)
        .join(AccountModel, AccountModel.id == VoucherEntry.account_id)
        .join(Period, Period.id == Voucher.period_id)
        .outerjoin(AccountBalance, (AccountBalance.account_id == AccountModel.id)
                   & (AccountBalance.period_id == Voucher.period_id))
        .order_by(Voucher.date, Voucher.voucher_no, VoucherEntry.row_number)
    )
    postings: dict[UUID, Posting] = {}
    groups = await account_groups(db)
    for vid, number, pid, reversal_of, code, kind, is_cash, amount in entries:
        if is_cash is None:
            raise HTTPException(status_code=409, detail=f"已结账科目 {code} 缺少现金分类快照，请核对")
        if vid not in postings:
            postings[vid] = Posting(number, pid, reversal_of)
        postings[vid].lines.append(Line(code, kind, is_cash, amount, groups.get(code)))
    try:
        items = cash_items(postings, period_id, net_cash_flow)
    except CashFlowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _make_section(
        label: str, items: list[tuple[str, Decimal]]
    ) -> StatementSection:
        section_items = [
            StatementItem(
                name=name, closing=amt, opening=Decimal("0")
            )
            for name, amt in items
        ]
        subtotal = sum((item.closing for item in section_items), Decimal("0"))
        return StatementSection(
            label=label,
            items=section_items,
            subtotal={
                "closing": str(subtotal),
                "opening": "0",
            },
        )

    sections = []
    totals = {}
    for key, title in SECTIONS.items():
        rows = [
            (name, amount) for (category, name), amount in items.items()
            if category == key and (key != "unclassified" or amount)
        ]
        if rows:
            section = _make_section(title, rows)
            sections.append(section)
            totals[key] = section.subtotal
    totals["net_increase"] = {"closing": str(net_cash_flow), "opening": "0"}

    return CashFlowStatementResponse(
        period=metadata,
        template=template,
        sections=sections,
        totals=totals,
    )


@statement_router.get("/templates")
async def statement_templates(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:read")),
) -> list[dict]:
    """List available financial statement templates."""
    return [
        {
            "id": "default",
            "name": "一般企业",
            "type": "balance_sheet",
            "description": "适用于一般企业的标准资产负债表模板",
        },
        {
            "id": "default",
            "name": "一般企业",
            "type": "income",
            "description": "适用于一般企业的标准利润表模板",
        },
        {
            "id": "default",
            "name": "一般企业",
            "type": "cash_flow",
            "description": "适用于一般企业的标准现金流量表模板",
        },
        {
            "id": "small_business",
            "name": "小企业",
            "type": "balance_sheet",
            "description": "适用于小企业的简化资产负债表模板",
        },
        {
            "id": "small_business",
            "name": "小企业",
            "type": "income",
            "description": "适用于小企业的简化利润表模板",
        },
    ]


@statement_router.post("/export")
async def export_statement(
    body: StatementExportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: bool = Depends(require_permission("report:export")),
):
    """Export a financial statement as Excel.

    Body: {type: 'balance_sheet'|'income'|'cash_flow', period_id, format: 'excel'}
    """
    from io import BytesIO
    from fastapi.responses import StreamingResponse

    # 1. Generate the statement data by calling the existing endpoint logic
    if body.type == "balance_sheet":
        statement_data = await balance_sheet(
            period_id=body.period_id,
            template_id=None,
            db=db,
            current_user=current_user,
        )
        title = "资产负债表"
    elif body.type == "income":
        statement_data = await income_statement(
            period_id=body.period_id,
            template_id=None,
            db=db,
            current_user=current_user,
        )
        title = "利润表"
    elif body.type == "cash_flow":
        statement_data = await cash_flow(
            period_id=body.period_id,
            template_id=None,
            db=db,
            current_user=current_user,
        )
        title = "现金流量表"
    elif body.type == "trial_balance":
        statement_data = await trial_balance(
            period_id=body.period_id,
            level=None,
            include_zero=False,
            db=db,
            current_user=current_user,
        )
        title = "科目余额表"
    else:
        raise HTTPException(status_code=400, detail=f"Unknown statement type: {body.type}")

    # 2. Build Excel workbook
    if body.format == "excel":
        try:
            import openpyxl
            from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
            from openpyxl.utils import get_column_letter
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="openpyxl not installed. Run: pip install openpyxl",
            )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = title

        # Styles
        title_font = Font(name="微软雅黑", size=16, bold=True)
        header_font = Font(name="微软雅黑", size=10, bold=True)
        normal_font = Font(name="微软雅黑", size=10)
        bold_font = Font(name="微软雅黑", size=10, bold=True)
        center_align = Alignment(horizontal="center", vertical="center")
        right_align = Alignment(horizontal="right", vertical="center")
        left_align = Alignment(horizontal="left", vertical="center")
        thin_border = Border(
            left=Side(style="thin"),
            right=Side(style="thin"),
            top=Side(style="thin"),
            bottom=Side(style="thin"),
        )
        header_fill = PatternFill(start_color="F0F0F0", end_color="F0F0F0", fill_type="solid")
        subtotal_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")

        row = 1

        # Title
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        cell = ws.cell(row=row, column=1, value=title)
        cell.font = title_font
        cell.alignment = center_align
        row += 1

        # Period info
        period = statement_data.period
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        cell = ws.cell(
            row=row, column=1,
            value=f"{period['year']}年{period['month']}月 | 单位：元",
        )
        cell.font = normal_font
        cell.alignment = center_align
        row += 1
        if period.get("provisional"):
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
            warning = ws.cell(row=row, column=1, value=period["warning"])
            warning.font = Font(name="微软雅黑", size=10, bold=True, color="994400")
            warning.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[row].height = 36
        row += 1

        # Build based on statement type
        if body.type == "balance_sheet":
            _export_balance_sheet_excel(ws, row, statement_data)
        elif body.type == "income":
            _export_income_excel(ws, row, statement_data)
        elif body.type == "cash_flow":
            _export_cash_flow_excel(ws, row, statement_data)
        elif body.type == "trial_balance":
            _export_trial_balance_excel(ws, row, statement_data)

        # Save to buffer
        buffer = BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        if period.get("provisional"):
            title += "_暂定"
        filename = f"{title}_{period['year']}{period['month']:02d}.xlsx"
        return StreamingResponse(
            buffer,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": _content_disposition_attachment(filename)},
        )

    elif body.format == "pdf":
        raise HTTPException(
            status_code=501,
            detail="PDF export not yet supported. Use Excel format.",
        )
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {body.format}")


# ── Excel Export Helpers ───────────────────────────────────────


def _export_balance_sheet_excel(ws, start_row: int, data: BalanceSheetResponse) -> int:
    """Write balance sheet data to Excel worksheet. Returns final row."""
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

    normal_font = Font(name="微软雅黑", size=10)
    bold_font = Font(name="微软雅黑", size=10, bold=True)
    header_font = Font(name="微软雅黑", size=10, bold=True)
    right_align = Alignment(horizontal="right", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    center_align = Alignment(horizontal="center", vertical="center")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )
    header_fill = PatternFill(start_color="F0F0F0", end_color="F0F0F0", fill_type="solid")
    subtotal_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")

    row = start_row

    # Column headers
    for col, (text, width) in enumerate(
        [("项目", 30), ("期末余额", 18), ("期初余额", 18)], 1
    ):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[cell.column_letter].width = width
    row += 1

    def _fmt(v: str | Decimal) -> str:
        return f"{Decimal(v):,.2f}"

    for section in data.sections:
        # Section header
        cell = ws.cell(row=row, column=1, value=section.label)
        cell.font = bold_font
        cell.fill = subtotal_fill
        cell.border = thin_border
        for c in (2, 3):
            ws.cell(row=row, column=c).fill = subtotal_fill
            ws.cell(row=row, column=c).border = thin_border
        row += 1

        # Items
        for item in section.items:
            ws.cell(row=row, column=1, value=f"  {item.name}").font = normal_font
            ws.cell(row=row, column=1).alignment = left_align
            ws.cell(row=row, column=1).border = thin_border

            cell2 = ws.cell(row=row, column=2, value=_fmt(item.closing))
            cell2.font = normal_font
            cell2.alignment = right_align
            cell2.border = thin_border

            cell3 = ws.cell(row=row, column=3, value=_fmt(item.opening))
            cell3.font = normal_font
            cell3.alignment = right_align
            cell3.border = thin_border
            row += 1

        # Section subtotal
        cell = ws.cell(row=row, column=1, value=f"  {section.label}合计")
        cell.font = bold_font
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(section.subtotal["closing"]))
        cell2.font = bold_font
        cell2.alignment = right_align
        cell2.border = thin_border
        cell3 = ws.cell(row=row, column=3, value=_fmt(section.subtotal["opening"]))
        cell3.font = bold_font
        cell3.alignment = right_align
        cell3.border = thin_border
        row += 1

    # Totals
    row += 1
    for label, key in [("资产总计", "assets"), ("负债及所有者权益总计", "liabilities_equity")]:
        cell = ws.cell(row=row, column=1, value=label)
        cell.font = Font(name="微软雅黑", size=10, bold=True)
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(data.totals[key]["closing"]))
        cell2.font = Font(name="微软雅黑", size=10, bold=True)
        cell2.alignment = right_align
        cell2.border = thin_border
        cell3 = ws.cell(row=row, column=3, value=_fmt(data.totals[key]["opening"]))
        cell3.font = Font(name="微软雅黑", size=10, bold=True)
        cell3.alignment = right_align
        cell3.border = thin_border
        row += 1

    return row


def _export_income_excel(ws, start_row: int, data: IncomeStatementResponse) -> int:
    """Write income statement data to Excel worksheet."""
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

    normal_font = Font(name="微软雅黑", size=10)
    bold_font = Font(name="微软雅黑", size=10, bold=True)
    header_font = Font(name="微软雅黑", size=10, bold=True)
    right_align = Alignment(horizontal="right", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    center_align = Alignment(horizontal="center", vertical="center")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )
    header_fill = PatternFill(start_color="F0F0F0", end_color="F0F0F0", fill_type="solid")
    subtotal_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")

    row = start_row

    for col, (text, width) in enumerate(
        [("项目", 30), ("本期金额", 18), ("本年累计", 18)], 1
    ):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[cell.column_letter].width = width
    row += 1

    def _fmt(v):
        try:
            return f"{float(v):,.2f}"
        except (ValueError, TypeError):
            return str(v) if v else ""

    for section in data.sections:
        # Section header
        cell = ws.cell(row=row, column=1, value=section.label)
        cell.font = bold_font
        cell.fill = subtotal_fill
        for c in (1, 2, 3):
            ws.cell(row=row, column=c).border = thin_border
        row += 1

        for item in section.items:
            ws.cell(row=row, column=1, value=f"  {item.name}").font = normal_font
            ws.cell(row=row, column=1).alignment = left_align
            ws.cell(row=row, column=1).border = thin_border

            cell2 = ws.cell(row=row, column=2, value=_fmt(item.closing))
            cell2.font = normal_font
            cell2.alignment = right_align
            cell2.border = thin_border

            cell3 = ws.cell(row=row, column=3, value=_fmt(item.opening))
            cell3.font = normal_font
            cell3.alignment = right_align
            cell3.border = thin_border
            row += 1

        # Subtotal
        cell = ws.cell(row=row, column=1, value="  小计")
        cell.font = bold_font
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(section.subtotal["closing"]))
        cell2.font = bold_font
        cell2.alignment = right_align
        cell2.border = thin_border
        cell3 = ws.cell(row=row, column=3, value=_fmt(section.subtotal["opening"]))
        cell3.font = bold_font
        cell3.alignment = right_align
        cell3.border = thin_border
        row += 1

    # Net profit
    row += 1
    totals = data.totals
    if totals and "net_profit" in totals:
        cell = ws.cell(row=row, column=1, value="四、净利润")
        cell.font = Font(name="微软雅黑", size=10, bold=True)
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(totals["net_profit"]["closing"]))
        cell2.font = Font(name="微软雅黑", size=10, bold=True)
        cell2.alignment = right_align
        cell2.border = thin_border
        cell3 = ws.cell(row=row, column=3, value=_fmt(totals["net_profit"]["opening"]))
        cell3.font = Font(name="微软雅黑", size=10, bold=True)
        cell3.alignment = right_align
        cell3.border = thin_border
        row += 1

    return row


def _export_cash_flow_excel(ws, start_row: int, data: CashFlowStatementResponse) -> int:
    """Write cash flow statement data to Excel worksheet."""
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

    normal_font = Font(name="微软雅黑", size=10)
    bold_font = Font(name="微软雅黑", size=10, bold=True)
    header_font = Font(name="微软雅黑", size=10, bold=True)
    right_align = Alignment(horizontal="right", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    center_align = Alignment(horizontal="center", vertical="center")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )
    header_fill = PatternFill(start_color="F0F0F0", end_color="F0F0F0", fill_type="solid")
    subtotal_fill = PatternFill(start_color="F5F5F5", end_color="F5F5F5", fill_type="solid")

    row = start_row

    for col, (text, width) in enumerate(
        [("项目", 40), ("本期金额", 18)], 1
    ):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[cell.column_letter].width = width
    row += 1

    def _fmt(v):
        try:
            return f"{float(v):,.2f}"
        except (ValueError, TypeError):
            return str(v) if v else ""

    for section in data.sections:
        cell = ws.cell(row=row, column=1, value=section.label)
        cell.font = bold_font
        cell.fill = subtotal_fill
        for c in (1, 2):
            ws.cell(row=row, column=c).border = thin_border
        row += 1

        for item in section.items:
            ws.cell(row=row, column=1, value=f"  {item.name}").font = normal_font
            ws.cell(row=row, column=1).alignment = left_align
            ws.cell(row=row, column=1).border = thin_border

            cell2 = ws.cell(row=row, column=2, value=_fmt(item.closing))
            cell2.font = normal_font
            cell2.alignment = right_align
            cell2.border = thin_border
            row += 1

        cell = ws.cell(row=row, column=1, value=f"  {section.label.replace('产生的现金流量', '现金流量净额')}")
        cell.font = bold_font
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(section.subtotal["closing"]))
        cell2.font = bold_font
        cell2.alignment = right_align
        cell2.border = thin_border
        row += 1

    # Net increase
    row += 1
    totals = data.totals
    if totals and "net_increase" in totals:
        cell = ws.cell(row=row, column=1, value="现金及现金等价物净增加额")
        cell.font = Font(name="微软雅黑", size=10, bold=True)
        cell.border = thin_border
        cell2 = ws.cell(row=row, column=2, value=_fmt(totals["net_increase"]["closing"]))
        cell2.font = Font(name="微软雅黑", size=10, bold=True)
        cell2.alignment = right_align
        cell2.border = thin_border
        row += 1

    return row


def _export_trial_balance_excel(ws, start_row: int, data: TrialBalanceResponse) -> int:
    """Write trial balance (科目余额表) tree to Excel worksheet."""
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

    normal_font = Font(name="微软雅黑", size=10)
    bold_font = Font(name="微软雅黑", size=10, bold=True)
    header_font = Font(name="微软雅黑", size=10, bold=True)
    right_align = Alignment(horizontal="right", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    center_align = Alignment(horizontal="center", vertical="center")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )
    header_fill = PatternFill(start_color="F0F0F0", end_color="F0F0F0", fill_type="solid")

    row = start_row

    # Two-tier header: group labels over paired 借/贷 columns
    columns = [
        ("科目编码", 12), ("科目名称", 24),
        ("期初借方", 15), ("期初贷方", 15),
        ("本期借方", 15), ("本期贷方", 15),
        ("期末借方", 15), ("期末贷方", 15),
    ]
    for col, (text, width) in enumerate(columns, 1):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[cell.column_letter].width = width
    row += 1

    def _fmt(v):
        try:
            f = float(v)
            return f"{f:,.2f}" if f else ""
        except (ValueError, TypeError):
            return str(v) if v else ""

    def _write_row(tb_row, depth: int) -> None:
        nonlocal row
        indent = "　" * depth  # full-width space for tree indent
        name_cell = ws.cell(row=row, column=2, value=f"{indent}{tb_row.name}")
        name_cell.font = bold_font if depth == 0 else normal_font
        name_cell.alignment = left_align
        code_cell = ws.cell(row=row, column=1, value=tb_row.code)
        code_cell.font = normal_font
        code_cell.alignment = left_align
        amounts = [
            tb_row.opening_debit, tb_row.opening_credit,
            tb_row.current_debit, tb_row.current_credit,
            tb_row.closing_debit, tb_row.closing_credit,
        ]
        for i, amt in enumerate(amounts, 3):
            c = ws.cell(row=row, column=i, value=_fmt(amt))
            c.font = bold_font if depth == 0 else normal_font
            c.alignment = right_align
            c.border = thin_border
        code_cell.border = thin_border
        name_cell.border = thin_border
        row += 1
        for child in tb_row.children:
            _write_row(child, depth + 1)

    for tb_row in data.rows:
        _write_row(tb_row, 0)

    # Totals
    s = data.summary
    total_cell = ws.cell(row=row, column=1, value="合计")
    total_cell.font = bold_font
    total_cell.border = thin_border
    ws.cell(row=row, column=2).border = thin_border
    totals = [
        s.total_opening_debit, s.total_opening_credit,
        s.total_current_debit, s.total_current_credit,
        s.total_closing_debit, s.total_closing_credit,
    ]
    for i, amt in enumerate(totals, 3):
        c = ws.cell(row=row, column=i, value=_fmt(amt))
        c.font = bold_font
        c.alignment = right_align
        c.border = thin_border
    row += 1

    return row
