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
from app.models.period import AccountBalance, OpeningDetail, Period
from app.models.voucher import Voucher, VoucherEntry
from app.services.opening_details import references
from app.services.voucher_validation import (
    AUXILIARIES,
    VoucherValidationError,
    load_accounts,
    validate_account,
    validate_voucher,
)

# One dimension tuple per entry. The order of the references is immaterial.
Allocation = tuple[tuple[str, UUID], ...]
Balances = dict[UUID, dict[Allocation, Decimal]]


async def _source_balances(
    db: AsyncSession, period: Period, source_ids: list[UUID], balances: dict[UUID, AccountBalance],
    *, quantities: Balances | None = None,
) -> Balances:
    """Separate actual allocations from any unallocated opening or activity."""
    totals = {source: defaultdict(Decimal) for source in source_ids}
    for source in source_ids:
        if source in balances:
            totals[source][()] = balances[source].net_debit

    # Split the single balance into its cutover lots and subsequent postings.
    quantity_ids = list(quantities or {})
    recorded = defaultdict(Decimal)

    def allocate(source: UUID, key: Allocation, amount: Decimal, qty: Decimal | None):
        if source not in balances:
            raise VoucherValidationError("来源科目缺少本期余额，请先核对辅助账与总账")
        if key:
            totals[source][key] += amount
            totals[source][()] -= amount
        if quantities is not None and source in quantities:
            if not qty or qty < 0:
                raise VoucherValidationError("历史分录缺少有效数量，请核对库存后手工结转")
            recorded[source] += amount
            quantities[source][key] += qty if amount > 0 else -qty

    lots = select(OpeningDetail).join(Period, Period.id == OpeningDetail.period_id).where(
        Period.year * 12 + Period.month <= period.year * 12 + period.month,
        OpeningDetail.account_id.in_(source_ids),
    )
    for lot in await db.scalars(lots):
        allocate(lot.account_id, tuple(sorted(references(lot).items())), lot.amount, lot.quantity)

    statement = (
        select(VoucherEntry)
        .join(Voucher, Voucher.id == VoucherEntry.voucher_id)
        .join(Period, Period.id == Voucher.period_id)
        .where(
            Voucher.in_ledger(),
            Period.year * 12 + Period.month <= period.year * 12 + period.month,
            VoucherEntry.account_id.in_(source_ids),
            VoucherEntry.auxiliaries.any() | VoucherEntry.account_id.in_(quantity_ids),
        )
        .options(selectinload(VoucherEntry.auxiliaries))
        .execution_options(yield_per=500)
    )
    async for entry in await db.stream_scalars(statement):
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
        allocate(entry.account_id, tuple(sorted(refs.items())), amount, entry.quantity)

    # An old opening amount may have no documented quantity. Do
    # not allocate that unknown inventory across the documented movements.
    for source in quantity_ids:
        if source in balances and recorded[source] != balances[source].net_debit:
            raise VoucherValidationError("数量科目余额与历史分录不符，请核对期初数量后手工结转")
    return totals


def _offset_entries(
    totals: Balances, target: Account, summary: str, *, quantities: Balances | None = None,
) -> list[VoucherEntry]:
    """Offset *each* group, even if the entire source account nets to zero."""
    entries = []
    destination = defaultdict(Decimal)
    destination_qty = defaultdict(Decimal)
    quantities = quantities or {}

    def append(account_id: UUID, key: Allocation, net: Decimal, qty: Decimal | None) -> None:
        if qty is not None and qty * net <= 0:
            raise VoucherValidationError("数量与金额的余额方向不一致，请核对库存后手工结转")
        entries.append(VoucherEntry(
            row_number=len(entries) + 1,
            account_id=account_id,
            summary=summary,
            debit_amount=max(net, Decimal("0")),
            credit_amount=max(-net, Decimal("0")),
            quantity=abs(qty) if qty is not None else None,
            price=(net / qty).quantize(Decimal("0.0001")) if qty else None,
            auxiliaries=[
                EntryAuxiliary(aux_type=kind, **{AUXILIARIES[kind][0] + "_id": ref})
                for kind, ref in key
            ],
        ))

    required = set(target.aux_types or [])
    for account_id, groups in totals.items():
        for key, amount in sorted(groups.items()):
            qty = quantities[account_id].get(key, Decimal("0")) if account_id in quantities else None
            if not amount and not qty:
                continue
            append(account_id, key, -amount, -qty if qty is not None else None)
            target_key = tuple((kind, ref) for kind, ref in key if kind in required)
            missing = required.difference(dict(target_key))
            if missing:
                raise VoucherValidationError(
                    f"目标科目 {target.code} 缺少{'、'.join(sorted(missing))}辅助核算，无法从来源分录分配"
                )
            destination[target_key] += amount
            if target.is_quantity:
                if qty is None:
                    raise VoucherValidationError(f"目标科目 {target.code} 需要数量，请手工结转")
                destination_qty[target_key] += qty
    for key, amount in destination.items():
        qty = destination_qty.get(key)
        if amount or qty:
            append(target.id, key, amount, qty)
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

    target = accounts[target_id][0]
    quantities: Balances = {
        source: defaultdict(Decimal) for source in source_ids if accounts[source][0].is_quantity
    }
    totals = await _source_balances(db, period, source_ids, balances, quantities=quantities)
    if target.is_quantity:
        for source in quantities:
            if any(totals[source].values()) and (
                not target.quantity_unit or accounts[source][0].quantity_unit != target.quantity_unit
            ):
                raise VoucherValidationError("来源与目标的数量单位缺失或不一致，请手工结转")
    entries = _offset_entries(totals, target, summary, quantities=quantities)
    if entries:
        # Use the same constraints as a manual posting, including archive status
        # and every mandatory dimension on any unallocated opening balance.
        await validate_voucher(db, period, voucher_date, entries)
        for entry in entries:
            entry.freeze_account(accounts[entry.account_id][0])
    return entries
