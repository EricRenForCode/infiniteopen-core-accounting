"""Estimate open balances per auxiliary entity, independently for each account."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Iterable, NamedTuple
from uuid import UUID

from app.schemas.period import AgingBucket


class AgingLine(NamedTuple):
    account_id: UUID
    voucher_id: UUID
    reversed_voucher_id: UUID | None
    date: date
    amount: Decimal  # Debit minus credit
    is_opening: bool = False


_RANGES = ((30, "0-30天"), (90, "31-90天"), (180, "91-180天"), (365, "181-365天"), (None, ">365天"))


def age_balances(lines: Iterable[AgingLine], as_of: date) -> list[AgingBucket]:
    """FIFO within one entity/account. Counts and movement amounts remain gross activity.

    There are no invoice-to-payment links. Offsetting the oldest lots first leaves
    the most recent same-side amounts outstanding, up to the account's net balance.
    An explicit reversal must cancel its own source before applying this rule.
    """
    buckets = [
        AgingBucket(label=label, count=0, amount=0, debit=0, credit=0, movement_amount=0)
        for _, label in _RANGES
    ]
    postings: dict[tuple[UUID, UUID], Decimal] = defaultdict(Decimal)
    ages: dict[tuple[UUID, UUID], int] = {}
    for line in lines:
        days = (as_of - line.date).days
        if days < 0:
            continue
        age = next(i for i, (limit, _) in enumerate(_RANGES) if limit is None or days <= limit)
        if not line.is_opening:
            buckets[age].count += 1
            buckets[age].movement_amount += line.amount
        # Group a posted reversal with its source even if the voucher numbers
        # sort in the opposite order. Unposted reversals are absent from lines.
        key = (line.account_id, line.reversed_voucher_id or line.voucher_id)
        postings[key] += line.amount
        if not line.reversed_voucher_id or key not in ages:
            ages[key] = age

    # Compute each account independently, so a payable never settles a receivable.
    accounts = defaultdict(lambda: [[Decimal(0), Decimal(0)] for _ in buckets])
    for key, amount in postings.items():
        account_id, _ = key
        side = 0 if amount > 0 else 1
        accounts[account_id][ages[key]][side] += abs(amount)

    for amounts in accounts.values():
        net = sum(debit - credit for debit, credit in amounts)
        remaining = abs(net)
        for bucket, (debit, credit) in zip(buckets, amounts, strict=True):
            if not remaining:
                break
            outstanding = min(remaining, debit if net > 0 else credit)
            if net > 0:
                bucket.debit += outstanding
            else:
                bucket.credit += outstanding
            bucket.amount = bucket.debit - bucket.credit
            remaining -= outstanding
    return buckets
