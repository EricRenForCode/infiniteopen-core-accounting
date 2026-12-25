"""Fixed asset schedules and calendar checks shared by cards and closing."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import FixedAsset, FixedAssetDepreciation, FixedAssetDisposal
from app.models.period import Period

CENT = D("0.01")


def monthly_charge(
    purchase_amount: D,
    salvage_value: D,
    useful_life_months: int,
    method: str,
    accumulated: D = D("0"),
    month_number: int = 1,
) -> D:
    """Return a cent-accurate charge within the remaining life and residual floor."""
    life = useful_life_months
    book = purchase_amount - accumulated
    remaining = book - salvage_value
    if not 1 <= month_number <= life or remaining <= 0:
        return D("0")
    months_left = life - month_number + 1
    if months_left == 1:
        return remaining

    if method == "straight" or (method == "double_declining" and life <= 2):
        amount = (purchase_amount - salvage_value) / life
    elif method == "double_declining":
        # Switch to straight-line when it would consume more of the remaining basis.
        amount = max(book * 2 / life, remaining / months_left)
    elif method == "sum_of_years":
        # Each month carries its service year's weight. A partial final year
        # contributes only its actual months, including lives under one year.
        years = (life + 11) // 12
        weight = years - (month_number - 1) // 12
        weight_sum = 12 * years * (years + 1) // 2 - (years * 12 - life)
        amount = (purchase_amount - salvage_value) * weight / weight_sum
    else:
        raise ValueError("Unsupported depreciation method")

    # Charges must be positive, even for sub-cent monthly allocations.
    return min(remaining, max(CENT, amount.quantize(CENT, rounding=ROUND_HALF_UP)))


def month_index(day: date | Period) -> int:
    return day.year * 12 + day.month


def month_label(index: int) -> str:
    year, month = divmod(index - 1, 12)
    return f"{year}年{month + 1}月"


@dataclass
class ChargeHistory:
    months: list[int] = field(default_factory=list)
    legacy_months: int | None = None
    legacy_start: int | None = None
    future: D = D("0")

    @property
    def latest_month(self) -> int:
        return self.months[-1] if self.months else 0

    @property
    def elapsed(self) -> int:
        return len(self.months) + (self.legacy_months or 0)

    def next_due(self, purchase: date, calendar_start: int) -> int:
        # An explicitly confirmed legacy opening covers the months preceding
        # the first recorded charge. Never infer months from the amount.
        due = self.legacy_start or max(month_index(purchase), calendar_start)
        for month in self.months:
            if month > due:
                break
            if month == due:
                due += 1
        return due


async def charge_histories(
    db: AsyncSession, period: Period, asset_ids: list[UUID] | None = None,
) -> dict[UUID, ChargeHistory]:
    charge = FixedAssetDepreciation
    month = Period.year * 12 + Period.month
    query = (
        select(charge.asset_id, month, charge.amount,
               charge.confirmed_legacy_accumulated, charge.confirmed_legacy_months)
        .join(Period, Period.id == charge.period_id)
        .order_by(charge.asset_id, month)
    )
    if asset_ids is not None:
        query = query.where(charge.asset_id.in_(asset_ids))
    histories: dict[UUID, ChargeHistory] = {}
    for aid, index, amount, balance, months in await db.execute(query):
        if aid not in histories:
            histories[aid] = ChargeHistory()
        history = histories[aid]
        history.months.append(index)
        if balance is not None and history.legacy_start is None:
            history.legacy_start = index
        if months is not None:
            history.legacy_months = months
        if index > month_index(period):
            history.future += amount
    return histories


def status_at(end: date):
    # An undated legacy disposal stays visible as such. Never invent a date.
    return case(
        (FixedAssetDisposal.disposal_date > end, "in_use"),
        else_=FixedAsset.status,
    )


def charge_summary(period: Period):
    charge = FixedAssetDepreciation
    later = Period.year * 12 + Period.month > month_index(period)
    return (
        select(
            charge.asset_id,
            func.sum(charge.amount).filter(later).label("future"),
            func.max(charge.confirmed_legacy_accumulated).filter(later).label("legacy"),
        )
        .join(Period, Period.id == charge.period_id)
        .group_by(charge.asset_id)
        .subquery()
    )
