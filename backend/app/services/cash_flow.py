"""Allocate posted cash movements from immutable counterpart codes and reversal links."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account


# Keep the standard six rows in their original order on empty statements.
OPERATING = ("operating", "销售商品、提供劳务收到的现金", "购买商品、接受劳务支付的现金")
INVESTING = ("investing", "收回投资收到的现金", "购建固定资产、无形资产支付的现金")
FINANCING = ("financing", "取得借款收到的现金", "偿还债务支付的现金")
SECTIONS = {
    "operating": "一、经营活动产生的现金流量",
    "investing": "二、投资活动产生的现金流量",
    "financing": "三、筹资活动产生的现金流量",
    "unclassified": "四、待核对收付（涉及多个项目，请核对凭证中的付款或收款分配）",
}
Item = tuple[str, str]  # Section, row
ZERO = Decimal("0")
SALES: Item = ("operating", OPERATING[1])
PURCHASES: Item = ("operating", OPERATING[2])
PAYROLL: Item = ("operating", "支付给职工以及为职工支付的现金")
TAX_PAYMENT: Item = ("operating", "支付的各项税费")
TAX_REFUND: Item = ("operating", "收到的税费返还")


async def account_groups(db: AsyncSession) -> dict[str, str]:
    """Follow immutable parent links so local detail codes inherit the same classification."""
    rows = (await db.execute(select(Account.id, Account.code, Account.parent_id))).all()
    accounts = {aid: (code, parent) for aid, code, parent in rows}
    groups = {}
    for aid, code, parent in rows:
        group = code
        seen = {aid}
        while parent in accounts and parent not in seen:
            seen.add(parent)
            ancestor, parent = accounts[parent]
            # Preserve a more detailed tax code (notably 222101, VAT)
            # below its standard parent. Never depend on mutable account names.
            if len(ancestor) >= 4 and ancestor[:4].isdecimal() and not group.startswith(ancestor[:4]):
                group = ancestor
        groups[code] = group
    return groups


class CashFlowError(ValueError):
    """The ledger and the attributed cash flows cannot be reconciled."""


class Line(NamedTuple):
    code: str
    kind: str
    cash: bool
    amount: Decimal  # Debit minus credit
    group: str | None = None

    @property
    def prefix(self) -> str:
        return (self.group or self.code)[:4]


@dataclass
class Posting:
    number: str
    period_id: UUID
    reversal_of: UUID | None = None
    lines: list[Line] = field(default_factory=list)


def _trade_item(line: Line, *, includes_vat: bool) -> Item | None:
    """Identify sale, purchase and capital transactions that can include VAT."""
    code = line.prefix
    if (
        (line.kind == "revenue" and code in {"6001", "6051"})
        or (line.kind == "asset" and code in {"1121", "1122"})
        or (line.kind == "liability" and code == "2203")
    ):
        return SALES
    if (
        (line.kind == "asset" and code in {"1123", "1401", "1402", "1403", "1405", "1406", "1407", "1408"})
        or (line.kind == "expense" and code in {"6401", "6402"})
        # A standalone credit might also be a deposit. Only infer a return
        # here when VAT is present. Linked reversals use the original posting.
        or (line.kind == "expense" and code in {"6601", "6602"} and includes_vat)
        or (line.kind == "liability" and code in {"2201", "2202"} and (line.amount > 0 or includes_vat))
    ):
        return PURCHASES
    if line.kind == "asset" and code in {"1601", "1604", "1605", "1606", "1701"}:
        return "investing", "处置固定资产、无形资产收到的现金" if line.amount < 0 else INVESTING[2]
    return None


def _other_item(line: Line) -> Item:
    """Classify the non-cash side. A credit funds a receipt, a debit a payment."""
    receipt = line.amount < 0
    code = line.prefix
    if line.kind == "liability" and code == "2211":
        return PAYROLL
    if (line.kind == "liability" and code == "2221") or (
        line.kind == "expense" and code in {"6403", "6801"}
    ):
        return TAX_REFUND if receipt else TAX_PAYMENT
    if line.kind == "liability" and code in {"2001", "2501", "2502"}:
        return FINANCING[0], FINANCING[1] if receipt else FINANCING[2]
    if line.kind == "equity" and code in {"4001", "4002"}:
        return "financing", "吸收投资收到的现金" if receipt else "退还投资支付的现金"
    if not receipt and (
        (line.kind == "liability" and code in {"2231", "2232"})
        or (line.kind == "equity" and code == "4104")
    ):
        return "financing", "分配股利、利润或偿付利息支付的现金"
    if line.kind == "asset" and code in {"1101", "1501", "1502", "1503", "1511", "1521"}:
        return "investing", INVESTING[1] if receipt else "投资支付的现金"
    if line.kind == "revenue" and code == "6111":
        return "investing", "取得投资收益收到的现金" if receipt else "投资支付的现金"
    return SALES if receipt else PURCHASES


def allocate(posting: Posting) -> dict[Item, Decimal]:
    """Match each direction separately so genuine receipts and payments survive."""
    if sum(line.amount for line in posting.lines) != 0:
        raise CashFlowError(f"凭证 {posting.number} 借贷不平，请核对分录")
    result: dict[Item, Decimal] = defaultdict(Decimal)
    for sign in (1, -1):
        # The common excess on the cash sides is internal. The common excess
        # on the non-cash sides represents an accrual or other non-cash offset.
        cash = ZERO
        counterpart: dict[Item, Decimal] = defaultdict(Decimal)
        noncash: list[Line] = []
        vat = ZERO
        trade: set[Item] = set()
        side = "收款" if sign > 0 else "付款"
        pending = ("unclassified", f"待核对{side}（凭证 {posting.number}）")
        for line in posting.lines:
            value = sign * line.amount
            if line.cash and value > 0:
                cash += value
            elif not line.cash and value < 0:
                code = line.group or line.code
                if line.kind == "liability" and (code == "2221" or code.startswith("222101")):
                    vat += -value
                else:
                    noncash.append(line)
        if not cash:
            continue
        for line in noncash:
            item = _trade_item(line, includes_vat=bool(vat))
            if item:
                trade.add(item)
            counterpart[item or _other_item(line)] += abs(line.amount)
        if vat:
            # A VAT line on an otherwise unambiguous trade is part of the
            # gross amount collected or paid, including ordinary returns.
            if len(trade) == 1 and len(counterpart) == 1:
                counterpart[next(iter(trade))] += vat
            elif trade:
                # Several projects share one tax line. Keep known amounts,
                # but do not invent a VAT split or assume a separate tax remittance.
                counterpart[pending] += vat
            else:
                counterpart[TAX_REFUND if sign > 0 else TAX_PAYMENT] += vat
        gross = sum(counterpart.values(), ZERO)
        if not gross:
            continue
        if cash >= gross:
            for item, amount in counterpart.items():
                result[item] += sign * amount
        elif len(counterpart) == 1:
            result[next(iter(counterpart))] += sign * cash
        else:
            # When only part of several different projects was paid in cash,
            # this schema has no allocation link. Never manufacture a split.
            result[pending] = sign * cash
    return dict(result)


def cash_items(
    postings: dict[UUID, Posting], period_id: UUID, net_cash: Decimal,
) -> dict[Item, Decimal]:
    items: dict[Item, Decimal] = defaultdict(Decimal)
    for section, receipt, payment in (OPERATING, INVESTING, FINANCING):
        items[section, receipt] = items[section, payment] = ZERO

    for vid, posting in postings.items():
        if posting.period_id != period_id:
            continue
        # Only the current posting contributes. An earlier period's original
        # determines the row, but is never itself added or retroactively removed.
        sign = 1
        visited = {vid}
        original = posting
        while original.reversal_of is not None:
            source = postings.get(original.reversal_of)
            if source is None or original.reversal_of in visited:
                raise CashFlowError(f"凭证 {posting.number} 冲销关系不完整，请核对原凭证")
            swapped = Counter(line._replace(amount=-line.amount) for line in source.lines)
            if swapped != Counter(original.lines):
                raise CashFlowError(f"凭证 {posting.number} 冲销分录或现金分类与原凭证不符，请核对")
            visited.add(original.reversal_of)
            original = source
            sign *= -1
        for item, amount in allocate(original).items():
            items[item] += sign * amount

    if sum(items.values(), ZERO) != net_cash:
        raise CashFlowError("现金流量明细与现金科目发生额不一致，请核对余额及已记账凭证")
    return items
