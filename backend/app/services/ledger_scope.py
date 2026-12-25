"""Ledger scope follows actual parent links, including historical disabled accounts."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.period import AccountBalance


def balance_direction(net_debit: Decimal, dc_type: str) -> str:
    if not net_debit:
        return "借" if dc_type == "D" else "贷"
    return "借" if net_debit > 0 else "贷"


async def ledger_scope(
    db: AsyncSession, account_id: UUID, period_id: UUID,
) -> tuple[dict[UUID, str], Decimal]:
    # UNION (not UNION ALL) counts a historical posting only once and
    # terminates even for a malformed cycle. No code-prefix assumptions.
    tree = select(Account.id, Account.code).where(Account.id == account_id).cte(recursive=True)
    tree = tree.union(select(Account.id, Account.code).join(tree, Account.parent_id == tree.c.id))
    codes = dict((await db.execute(select(tree.c.id, tree.c.code))).all())
    opening = await db.scalar(
        select(func.sum(AccountBalance.opening_debit - AccountBalance.opening_credit))
        .where(AccountBalance.period_id == period_id, AccountBalance.account_id.in_(codes.keys()))
    )
    return codes, opening or Decimal("0")
