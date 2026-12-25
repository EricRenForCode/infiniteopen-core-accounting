"""Build and validate closing entries from signed balances and posted allocations."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.account import Account
from app.models.auxiliary import EntryAuxiliary
from app.models.period import AccountBalance, Period
from app.models.voucher import Voucher, VoucherEntry
from app.services.voucher_validation import (
    AUXILIARIES,
    VoucherValidationError,
    load_accounts,
    validate_account,
    validate_voucher,
)

# One dimension tuple per entry. The order of the references is immaterial.
Allocation = tuple[tuple[str, UUID], ...]


async def _source_balances(
    db: AsyncSession, period: Period, source_ids: list[UUID], balances: dict[UUID, AccountBalance],
) -> dict[UUID, dict[Allocation, Decimal]]:
    """Separate actual allocations from any unallocated opening or activity."""
    totals = {source: defaultdict(Decimal) for source in source_ids}
    for source in source_ids:
        if source in balances:
            totals[source][()] = balances[source].net_debit

    # Period openings only store the account total. Recover each allocation from
    # prior and current postings, including offsets, never drafts or future months.
    statement = (
        select(VoucherEntry)
        .join(Voucher, Voucher.id == VoucherEntry.voucher_id)
        .join(Period, Period.id == Voucher.period_id)
        .where(
            Voucher.in_ledger(),
            Period.year * 12 + Period.month <= period.year * 12 + period.month,
            VoucherEntry.account_id.in_(source_ids),
            VoucherEntry.auxiliaries.any(),
        )
        .options(selectinload(VoucherEntry.auxiliaries))
        .execution_options(yield_per=500)
    )
    async for entry in await db.stream_scalars(statement):
        if entry.account_id not in balances:
            raise VoucherValidationError("来源科目缺少本期余额，请先核对辅助账与总账")
        refs = {}
        for aux in entry.auxiliaries:
            if aux.aux_type not in AUXILIARIES or aux.aux_type in refs:
                raise VoucherValidationError("来源分录辅助核算类型无效或重复")
            attr, _ = AUXILIARIES[aux.aux_type]
            archive_id = getattr(aux, attr + "_id")
            if archive_id is None:
                raise VoucherValidationError("来源分录辅助核算类型与档案不符")
            refs[aux.aux_type] = archive_id
        amount = entry.debit_amount - entry.credit_amount
        groups = totals[entry.account_id]
        groups[tuple(sorted(refs.items()))] += amount
        groups[()] -= amount
    return totals


def _offset_entries(
    totals: dict[UUID, dict[Allocation, Decimal]], target: Account, summary: str,
) -> list[VoucherEntry]:
    """Offset *each* group, even if the entire source account nets to zero."""
    entries = []
    destination = defaultdict(Decimal)

    def append(account_id: UUID, key: Allocation, net: Decimal) -> None:
        entries.append(VoucherEntry(
            row_number=len(entries) + 1,
            account_id=account_id,
            summary=summary,
            debit_amount=max(net, Decimal("0")),
            credit_amount=max(-net, Decimal("0")),
            auxiliaries=[
                EntryAuxiliary(aux_type=kind, **{AUXILIARIES[kind][0] + "_id": ref})
                for kind, ref in key
            ],
        ))

    required = set(target.aux_types or [])
    for account_id, groups in totals.items():
        for key, amount in sorted(groups.items()):
            if not amount:
                continue
            append(account_id, key, -amount)
            target_key = tuple((kind, ref) for kind, ref in key if kind in required)
            missing = required.difference(dict(target_key))
            if missing:
                raise VoucherValidationError(
                    f"目标科目 {target.code} 缺少{'、'.join(sorted(missing))}辅助核算，无法从来源分录分配"
                )
            destination[target_key] += amount
    for key, amount in destination.items():
        if amount:
            append(target.id, key, amount)
    return entries


async def build_carry_entries(
    db: AsyncSession, period: Period, voucher_date: date, summary: str, source_ids: list[UUID],
    target_id: UUID, balances: dict[UUID, AccountBalance],
) -> list[VoucherEntry]:
    """Check all configured accounts, even if no line is needed for one of them."""
    ids = [*source_ids, target_id]
    accounts = {a.id: (a, parent) for a, parent in await load_accounts(db, Account.id.in_(ids))}
    for account_id in ids:
        if account_id not in accounts:
            raise VoucherValidationError(f"结转科目不存在: {account_id}")
        validate_account(*accounts[account_id])

    totals = await _source_balances(db, period, source_ids, balances)
    entries = _offset_entries(totals, accounts[target_id][0], summary)
    if entries:
        # Use the same constraints as a manual posting, including archive status
        # and every mandatory dimension on any unallocated opening balance.
        await validate_voucher(db, period, voucher_date, entries)
    return entries
