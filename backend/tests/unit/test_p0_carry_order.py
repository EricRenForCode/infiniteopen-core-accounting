"""Period continuity must be checked before automatic posting."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.periods import execute_carry_forward
from app.models.period import AccountBalance, CarryForward, CarryTemplate, Period
from app.models.voucher import Voucher
from app.schemas.period import CarryForwardRequest


@pytest.mark.parametrize("month, status, message", [
    (12, "open", "请先结账"),
    (11, "closed", "上月期间缺失"),
    (12, "closed", "期初与上月已结期末余额不一致"),
])
async def test_carry_requires_final_opening_across_year_boundary(
    async_session, test_user, test_accounts, month, status, message,
):
    cash, expense, payable = test_accounts
    previous = Period(year=2026, month=month, status=status)
    january = Period(year=2027, month=1, status="open")
    template = CarryTemplate(name="费用结转", rules={
        "from_accounts": [str(expense.id)], "to_account": str(payable.id),
    })
    async_session.add_all([previous, january, template])
    await async_session.flush()
    # Both periods balance, but the January opening is not the prior closing.
    for period, amount in [(previous, 100), (january, 120)]:
        async_session.add_all([
            AccountBalance(period_id=period.id, account_id=expense.id, opening_debit=amount, closing_debit=amount),
            AccountBalance(period_id=period.id, account_id=cash.id, opening_credit=amount, closing_credit=amount),
        ])
    await async_session.commit()

    request = CarryForwardRequest(period_id=january.id, template_ids=[template.id])
    with pytest.raises(HTTPException) as error:
        await execute_carry_forward(request, db=async_session, current_user=test_user)
    assert error.value.status_code == 409
    assert message in error.value.detail
    assert await async_session.scalar(select(Voucher.id)) is None
    assert await async_session.scalar(select(CarryForward.id)) is None
    rows = await async_session.scalars(select(AccountBalance).where(AccountBalance.period_id == january.id))
    assert {b.account_id: b.net_debit for b in rows} == {expense.id: 120, cash.id: -120}
