"""Guard legacy books against mixing account categories within one branch."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.account import Account
from app.models.period import AccountBalance


def has_activity():
    # Clearing an opening leaves an all-zero snapshot for roll-forward.
    return or_(
        AccountBalance.opening_debit != 0, AccountBalance.opening_credit != 0,
        AccountBalance.current_debit != 0, AccountBalance.current_credit != 0,
        AccountBalance.closing_debit != 0, AccountBalance.closing_credit != 0,
    )


def inconsistent_accounts():
    parent = aliased(Account)
    bad = (
        select(Account.id)
        .join(parent, Account.parent_id == parent.id)
        .where(Account.type != parent.type)
        .cte(recursive=True)
    )
    # A leaf can inherit a wrong category from an intermediate account.
    bad = bad.union(select(Account.id).join(bad, Account.parent_id == bad.c.id))
    return select(Account.code).where(Account.id.in_(select(bad.c.id))).order_by(Account.code)


def type_mismatch(code: str) -> str:
    return f"科目 {code} 与上级科目类别不一致，请先核对科目层级和历史数据"


async def statement_type_issue(db: AsyncSession, period_ids: set[UUID]) -> str | None:
    code = await db.scalar(
        inconsistent_accounts()
        .join(AccountBalance, AccountBalance.account_id == Account.id)
        .where(AccountBalance.period_id.in_(period_ids), has_activity()).limit(1)
    )
    return type_mismatch(code) if code is not None else None


async def ensure_statement_types(db: AsyncSession, period_ids: set[UUID]) -> None:
    issue = await statement_type_issue(db, period_ids)
    if issue:
        raise HTTPException(409, issue)
