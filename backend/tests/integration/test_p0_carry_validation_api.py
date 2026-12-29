"""Carry templates use the same account and allocation checks as manual posting."""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.auxiliary import Counterparty, EntryAuxiliary
from app.models.period import AccountBalance, CarryForward, CarryTemplate
from app.models.voucher import Voucher, VoucherEntry


def _template(source, target, **kwargs):
    return CarryTemplate(name="费用结转", rules={
        "from_accounts": [str(source.id)], "to_account": str(target.id),
    }, **kwargs)


async def _execute(client, headers, period_id, *templates):
    return await client.post("/api/v1/carry-forward/execute", headers=headers, json={
        "period_id": str(period_id), "template_ids": [str(t.id) for t in templates],
    })


async def _approve(client, maker, reviewer, vid):
    for action, headers in [("submit", maker), ("audit", reviewer), ("post", maker)]:
        response = await voucher_action(client, f"/api/v1/vouchers/{vid}/{action}", headers=headers)
        assert response.status_code == 200, response.text


async def _post_cost(
    client, auth_headers, auth_headers_user2, period_id, day, expense, cash, customer, amount,
):
    created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        "period_id": str(period_id), "date": day, "entries": [
            {"row_number": 1, "account_id": str(expense.id), "summary": "费用",
             "debit_amount": max(amount, 0), "credit_amount": max(-amount, 0),
             "auxiliaries": [{"aux_type": "单位", "counterparty_id": str(customer.id)}]},
            {"row_number": 2, "account_id": str(cash.id), "summary": "付款",
             "debit_amount": max(-amount, 0), "credit_amount": max(amount, 0)},
        ],
    })
    assert created.status_code == 201, created.text
    await _approve(client, auth_headers, auth_headers_user2, created.json()["id"])


@pytest.mark.parametrize("invalid,reason", [
    ("template", "已停用"), ("disabled", "已禁用"), ("parent", "非末级"),
    ("missing", "不存在"), ("target_aux", "缺少单位"), ("opening_aux", "缺少单位"),
])
async def test_invalid_second_template_rolls_back_entire_batch(
    client, async_session, auth_headers, test_period, test_accounts, invalid, reason,
):
    cash, expense, payable = test_accounts
    first = _template(cash, payable)
    target = Account(id=uuid4(), code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    second = _template(expense, target, is_enabled=invalid != "template")
    if invalid == "parent":
        async_session.add(Account(
            code="410301", name="利润明细", type="equity", level=2, dc_type="C", parent=target,
        ))
    if invalid == "disabled":
        target.is_enabled = False
    if invalid == "target_aux":
        target.aux_types = ["单位"]
    if invalid == "opening_aux":
        expense.aux_types = ["单位"]
    if invalid != "missing":
        async_session.add(target)
    async_session.add_all([first, second,
        AccountBalance(period_id=test_period.id, account_id=cash.id, opening_credit=70, closing_credit=70),
        AccountBalance(period_id=test_period.id, account_id=expense.id, opening_debit=70, closing_debit=70),
    ])
    await async_session.commit()

    result = await _execute(client, auth_headers, test_period.id, first, second)
    assert result.status_code in (400, 409), result.text
    assert reason in result.json()["error"]["message"]
    for model in (Voucher, VoucherEntry, EntryAuxiliary, CarryForward):
        assert await async_session.scalar(select(model.id)) is None
    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert len(balances) == 2
    assert all(b.current_debit == b.current_credit == 0 for b in balances)


@pytest.mark.parametrize("second_amount", [-500, -100])
async def test_real_allocations_survive_carry_retry_and_posted_reversal(
    client, async_session, auth_headers, auth_headers_user2, test_period, test_accounts, second_amount,
):
    cash, expense, payable = test_accounts
    expense.aux_types = ["单位"]
    customers = [Counterparty(code=f"C{i}", name=f"客户{i}") for i in range(2)]
    template = _template(expense, payable)
    async_session.add_all([template, *customers])
    await async_session.commit()
    for customer, amount in zip(customers, [500, second_amount], strict=True):
        await _post_cost(
            client, auth_headers, auth_headers_user2, test_period.id, "2026-06-11",
            expense, cash, customer, amount,
        )

    async def ledgers():
        amounts = []
        for cp in customers:
            ledger = await client.get(
                f"/api/v1/auxiliaries/counterparties/{cp.id}/ledger",
                headers=auth_headers, params={"period_id": str(test_period.id)},
            )
            amounts.append(Decimal(ledger.json()["closing_balance"]))
        return amounts

    assert await ledgers() == [500, second_amount]
    customers[0].is_enabled = False
    await async_session.commit()
    refused = await _execute(client, auth_headers, test_period.id, template)
    assert refused.status_code == 400 and "已禁用" in refused.json()["error"]["message"]
    customers[0].is_enabled = True
    await async_session.commit()
    for count in (1, 0):
        response = await _execute(client, auth_headers, test_period.id, template)
        assert response.status_code == 200 and response.json()["executed"] == count, response.text
        assert await ledgers() == [0, 0]

    carry, = (await async_session.scalars(select(CarryForward))).all()
    balance = await async_session.scalar(select(AccountBalance).where(AccountBalance.account_id == expense.id))
    assert balance.net_debit == 0
    assert balance.current_debit == balance.current_credit == 500 - second_amount
    await async_session.commit()

    original_id = carry.voucher_id
    for expected in ([500, second_amount], [0, 0]):
        reverse = await client.post(f"/api/v1/vouchers/{original_id}/reverse", headers=auth_headers)
        assert reverse.status_code == 201, reverse.text
        original_id = reverse.json()["id"]
        await _approve(client, auth_headers, auth_headers_user2, original_id)
        assert await ledgers() == expected


async def test_target_can_inherit_a_customer_from_previous_postings_but_not_future_ones(
    client, async_session, auth_headers, auth_headers_user2, test_period, test_accounts,
):
    cash, expense, payable = test_accounts
    expense.aux_types = ["单位"]
    payable.aux_types = ["单位"]
    cp = Counterparty(code="CP", name="供应商")
    template = _template(expense, payable)
    async_session.add_all([cp, template])
    await async_session.commit()

    async def cost(period, day, amount):
        await _post_cost(
            client, auth_headers, auth_headers_user2, period, day, expense, cash, cp, amount,
        )

    await cost(test_period.id, "2026-06-08", 100)
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    july = (await client.get("/api/v1/periods/current", headers=auth_headers)).json()["id"]
    await cost(july, "2026-07-02", -20)
    august = await client.post("/api/v1/periods", json={"year": 2026, "month": 8}, headers=auth_headers)
    await cost(august.json()["id"], "2026-08-12", 50)
    result = await _execute(client, auth_headers, july, template)
    assert result.status_code == 200 and result.json()["executed"] == 1, result.text

    entries = (await async_session.execute(
        select(VoucherEntry.account_id, VoucherEntry.debit_amount, VoucherEntry.credit_amount,
               EntryAuxiliary.counterparty_id)
        .join(EntryAuxiliary, EntryAuxiliary.entry_id == VoucherEntry.id)
        .join(CarryForward, CarryForward.voucher_id == VoucherEntry.voucher_id)
        .where(CarryForward.period_id == UUID(july))
        .order_by(VoucherEntry.row_number)
    )).all()
    assert entries == [(expense.id, 0, 80, cp.id), (payable.id, 80, 0, cp.id)]
