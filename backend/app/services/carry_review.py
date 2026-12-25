"""Verify the amounts a carry would offset, both at preflight and at close."""

from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.period import AccountBalance, CarryForward, CarryTemplate, Period
from app.models.voucher import Voucher
from app.services.carry_forward import Allocation, _source_balances
from app.services.voucher_validation import VoucherValidationError


def carry_accounts(rules: dict) -> tuple[list[UUID], UUID]:
    sources = rules.get("from_accounts")
    target = rules.get("to_account")
    if not isinstance(sources, list) or not sources or not target:
        raise VoucherValidationError("缺少来源或目标科目")
    try:
        ids = list(dict.fromkeys(UUID(value) for value in sources))
        destination = UUID(target)
    except (ValueError, TypeError, AttributeError) as exc:
        raise VoucherValidationError("结转模板科目 ID 无效") from exc
    if destination in ids:
        raise VoucherValidationError("结转来源不能包含目标科目")
    return ids, destination


def remaining_amount(
    sources: list[UUID], totals: dict[UUID, dict[Allocation, Decimal]],
) -> Decimal:
    """Both sides still need offsetting even when different sources or allocations net to zero."""
    return sum((abs(v) for source in sources for v in totals[source].values()), Decimal("0"))


@dataclass
class CarryReview:
    required: list[str] = field(default_factory=list)
    optional: list[str] = field(default_factory=list)
    count: int = 0

    @property
    def issue(self) -> str | None:
        if self.required:
            return f"{len(self.required)} 项必做结转未完成，请核对并重新结转"
        return None

    def check(self) -> dict:
        detail = self.issue or ("本期无待结转余额" if self.count else "无结转模板")
        if self.optional:
            note = f"{len(self.optional)} 项选做模板待核对"
            detail = f"{detail}，另有 {note}" if self.required else note
        return {
            "id": 7, "name": "结转模板执行",
            "status": "fail" if self.required else "warn" if self.optional else "pass",
            "detail": detail, "items": self.required + self.optional,
        }


async def review_carry(db: AsyncSession, period: Period, *, show_amounts: bool) -> CarryReview:
    templates = (await db.scalars(
        select(CarryTemplate).where(CarryTemplate.is_enabled.is_(True))
        .order_by(CarryTemplate.sort_order, CarryTemplate.name, CarryTemplate.id)
    )).all()
    review = CarryReview(count=len(templates))
    if not templates:
        return review

    # Reversing a transfer restores the source balance. Keep the original
    # template in scope so the reversal cannot turn a requirement into a warning.
    history = (await db.execute(
        select(CarryForward.template_id, CarryForward.to_account_id, Voucher.status)
        .join(Voucher, Voucher.id == CarryForward.voucher_id)
        .where(CarryForward.period_id == period.id, Voucher.period_id == period.id, Voucher.in_ledger())
    )).all()
    used = {t for t, _, _ in history}
    posted = {t for t, _, status in history if status == "posted"}
    targets = {target for _, target, _ in history}

    parsed = {}
    for template in templates:
        rules = template.rules if isinstance(template.rules, dict) else {}
        try:
            parsed[template.id] = carry_accounts(rules)
        except VoucherValidationError:
            # Older descriptive templates have no executable account mappings.
            if rules.get("required_on_close", bool(rules) and template.id in used):
                review.required.append(f"{template.name} · 请修正结转规则")
            elif template.id not in posted:
                review.optional.append(template.name)

    if not parsed:
        return review
    source_ids = {s for sources, _ in parsed.values() for s in sources}
    account_ids = source_ids | {t for _, t in parsed.values()}
    accounts = {a.id: a for a in await db.scalars(select(Account).where(Account.id.in_(account_ids)))}
    balances = {b.account_id: b for b in await db.scalars(
        select(AccountBalance).where(AccountBalance.period_id == period.id, AccountBalance.account_id.in_(source_ids))
    )}
    try:
        totals = await _source_balances(db, period, list(source_ids), balances)
    except VoucherValidationError:
        # Isolate a malformed legacy allocation to the affected templates.
        totals = None

    for template in templates:
        if template.id not in parsed:
            continue
        sources, destination = parsed[template.id]
        target = accounts.get(destination)
        # A split revenue/expense closing is one P&L operation once started.
        # This default never enrolls material or cost templates by association.
        same_profit_close = (
            destination in targets and target is not None
            and target.type == "equity" and target.code.startswith("4103")
            and all(s in accounts and accounts[s].type in ("revenue", "expense") for s in sources)
        )
        required = template.rules.get("required_on_close", template.id in used or same_profit_close)
        pending = review.required if required else review.optional
        if not target or any(s not in accounts for s in sources):
            pending.append(f"{template.name} · 请核对结转科目")
            continue
        try:
            groups = totals if totals is not None else await _source_balances(db, period, sources, balances)
        except VoucherValidationError as exc:
            pending.append(f"{template.name} · {exc}")
            continue
        amount = remaining_amount(sources, groups)
        if amount:
            label = "必做" if required else "选做"
            detail = f"尚余 {amount:,.2f} 元" if show_amounts else "有余额待结转"
            pending.append(f"{template.name}（{label}）· {detail}")
    return review
