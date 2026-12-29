"""Exercise the income statement after actual posting, carry and closing requests."""

from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import AccountBalance, CarryForward, Period
from app.models.voucher import Voucher


@pytest.fixture
async def accounts(async_session, test_accounts):
    cash, expense, _ = test_accounts
    revenue = Account(code="6001", name="主营业务收入", type="revenue", level=1, dc_type="C")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    async_session.add_all([revenue, profit])
    await async_session.commit()
    return cash, expense, revenue, profit


async def _post(client, maker, reviewer, period, lines):
    created = await client.post("/api/v1/vouchers", headers=maker, json={
        "period_id": str(period.id), "date": f"{period.year}-{period.month:02d}-15",
        "entries": [
            {"row_number": i, "account_id": str(account.id), "summary": account.name,
             "debit_amount": max(net, 0), "credit_amount": max(-net, 0), **(detail[0] if detail else {})}
            for i, (account, net, *detail) in enumerate(lines, 1)
        ],
    })
    assert created.status_code == 201, created.text
    await _audit_and_post(client, maker, reviewer, created.json()["id"])


async def _audit_and_post(client, maker, reviewer, voucher_id):
    url = f"/api/v1/vouchers/{voucher_id}"
    submitted = await client.post(f"{url}/submit", headers=maker)
    assert submitted.status_code == 200, submitted.text
    audited = await voucher_action(client, f"{url}/audit", headers=reviewer)
    assert audited.status_code == 200, audited.text
    posted = await voucher_action(client, f"{url}/post", headers=maker)
    assert posted.status_code == 200, posted.text


async def _income(client, headers, period):
    response = await client.get(
        "/api/v1/statements/income", headers=headers, params={"period_id": str(period.id)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _amounts(report, key):
    return {k: Decimal(v) for k, v in report["totals"][key].items()}


async def _close(client, headers, db, period):
    closed = await client.post(f"/api/v1/periods/{period.id}/close", headers=headers)
    assert closed.status_code == 200, closed.text
    return await db.scalar(select(Period).where(
        Period.year == period.year + (period.month == 12), Period.month == period.month % 12 + 1,
    ))


async def _carry(client, headers, period, sources, profit):
    template = await client.post("/api/v1/carry-forward/templates", headers=headers, json={
        "name": "结转损益",
        "rules": {"from_accounts": [str(account.id) for account in sources], "to_account": str(profit.id)},
    })
    assert template.status_code == 201, template.text
    result = await client.post("/api/v1/carry-forward/execute", headers=headers, json={
        "period_id": str(period.id), "template_ids": [template.json()["id"]],
    })
    assert result.status_code == 200 and result.json()["executed"] == 1, result.text


async def test_profit_survives_carry_and_next_month_comparison(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts,
):
    cash, expense, revenue, profit = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (cash, 700), (expense, 300), (revenue, -1000),
    ])
    before = await _income(client, auth_headers, test_period)
    assert _amounts(before, "revenue") == {"closing": 1000, "opening": 1000}
    assert _amounts(before, "net_profit") == {"closing": 700, "opening": 700}
    await _carry(client, auth_headers, test_period, [revenue, expense], profit)
    assert await async_session.scalar(select(AccountBalance.closing_credit).where(
        AccountBalance.period_id == test_period.id, AccountBalance.account_id == profit.id,
    )) == 700
    await async_session.commit()
    assert await _income(client, auth_headers, test_period) == before

    following = await _close(client, auth_headers, async_session, test_period)
    await async_session.commit()
    after = await _income(client, auth_headers, following)
    assert _amounts(after, "revenue") == {"closing": 0, "prior": 1000, "opening": 1000}
    assert _amounts(after, "net_profit") == {"closing": 0, "prior": 700, "opening": 700}


async def test_january_resets_year_to_date_but_compares_december(
    client, auth_headers, auth_headers_user2, async_session, accounts,
):
    cash, _, revenue, profit = accounts
    retained = Account(code="4104", name="利润分配", type="equity", level=1, dc_type="C")
    async_session.add(retained)
    december = Period(year=2026, month=12, status="open")
    async_session.add(december)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, december, [(cash, 100), (revenue, -100)])
    await _carry(client, auth_headers, december, [revenue], profit)
    await _post(client, auth_headers, auth_headers_user2, december, [(profit, 100), (retained, -100)])
    january = await _close(client, auth_headers, async_session, december)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, january, [(cash, 50), (revenue, -50)])
    report = await _income(client, auth_headers, january)
    for key in ("revenue", "operating_profit", "net_profit"):
        assert _amounts(report, key) == {"closing": 50, "prior": 100, "opening": 50}


async def test_expense_refund_increases_profit(
    client, auth_headers, auth_headers_user2, test_period, accounts,
):
    cash, expense, revenue, _ = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (cash, 1100), (expense, -100), (revenue, -1000),
    ])
    report = await _income(client, auth_headers, test_period)
    assert _amounts(report, "revenue") == {"closing": 1000, "opening": 1000}
    assert _amounts(report, "net_profit") == {"closing": 1100, "opening": 1100}


async def test_reversing_a_carry_does_not_create_new_business_income(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts,
):
    cash, _, revenue, profit = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 100), (revenue, -100)])
    await _carry(client, auth_headers, test_period, [revenue], profit)
    voucher_id = await async_session.scalar(select(CarryForward.voucher_id))
    await async_session.commit()

    # Undo the carry, then reverse that undo. Neither changes the original sale.
    for _ in range(2):
        reversal = await client.post(f"/api/v1/vouchers/{voucher_id}/reverse", headers=auth_headers)
        assert reversal.status_code == 201, reversal.text
        voucher_id = reversal.json()["id"]
        await _audit_and_post(client, auth_headers, auth_headers_user2, voucher_id)
        report = await _income(client, auth_headers, test_period)
        assert _amounts(report, "revenue") == {"closing": 100, "opening": 100}
        assert _amounts(report, "net_profit") == {"closing": 100, "opening": 100}


async def _exported_profit(client, headers, period):
    response = await client.post("/api/v1/statements/export", headers=headers, json={
        "period_id": str(period.id), "type": "income", "format": "excel",
    })
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content), data_only=True).active
    row = next(row for row in sheet.values if row[0] == "四、净利润")
    return tuple(Decimal(str(value).replace(",", "")) for value in row[1:3])


async def test_cost_transfer_is_business_activity_before_and_after_closing(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts,
    test_quantity_account, test_accounts,
):
    cash, _, revenue, profit = accounts
    _, _, payable = test_accounts
    cost = Account(code="6401", name="主营业务成本", type="expense", level=1, dc_type="D")
    async_session.add(cost)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (test_quantity_account, 600, {"quantity": 6, "price": 100}), (payable, -600),
    ])
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 1000), (revenue, -1000)])

    # Both templates have the same name, but only the second closes P&L.
    await _carry(client, auth_headers, test_period, [test_quantity_account], cost)
    before = await _income(client, auth_headers, test_period)
    assert _amounts(before, "net_profit") == {"closing": 400, "opening": 400}
    await _carry(client, auth_headers, test_period, [revenue, cost], profit)
    following = await _close(client, auth_headers, async_session, test_period)
    assert await async_session.scalar(select(AccountBalance.closing_credit).where(
        AccountBalance.period_id == test_period.id, AccountBalance.account_id == profit.id,
    )) == 400
    await async_session.commit()
    assert await _income(client, auth_headers, test_period) == before
    assert await _exported_profit(client, auth_headers, test_period) == (400, 400)
    after = await _income(client, auth_headers, following)
    assert _amounts(after, "net_profit") == {"closing": 0, "prior": 400, "opening": 400}


@pytest.mark.parametrize("source", ["manual", "import"])
async def test_unlinked_profit_transfer_preserves_income(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts, source,
):
    cash, _, revenue, profit = accounts
    if source == "manual":
        await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 900), (revenue, -900)])
        await _post(client, auth_headers, auth_headers_user2, test_period, [(revenue, 900), (profit, -900)])
    else:
        book = Workbook()
        book.active.append(["voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount"])
        for no, code, debit, credit in [
            ("01", "1001", 900, 0), ("01", "6001", 0, 900),
            ("02", "6001", 900, 0), ("02", "4103", 0, 900),
        ]:
            book.active.append([no, "2026-06-30", code, "历史导入", debit, credit])
        data = BytesIO()
        book.save(data)
        result = await client.post(
            "/api/v1/vouchers/import", params={"period_id": str(test_period.id)}, headers=auth_headers,
            files={"file": ("vouchers.xlsx", data.getvalue())},
        )
        assert result.status_code == 200 and result.json()["imported"] == 2, result.text
        ids = (await async_session.scalars(select(Voucher.id).order_by(Voucher.voucher_no))).all()
        await async_session.commit()
        for vid in ids:
            await _audit_and_post(client, auth_headers, auth_headers_user2, vid)

    await _close(client, auth_headers, async_session, test_period)
    await async_session.commit()
    report = await _income(client, auth_headers, test_period)
    for key in ("revenue", "net_profit"):
        assert _amounts(report, key) == {"closing": 900, "opening": 900}
    assert await _exported_profit(client, auth_headers, test_period) == (900, 900)


async def test_break_even_template_and_reversals_preserve_gross_activity(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts,
):
    cash, expense, revenue, profit = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 500), (revenue, -500)])
    await _post(client, auth_headers, auth_headers_user2, test_period, [(expense, 500), (cash, -500)])
    before = await _income(client, auth_headers, test_period)
    assert _amounts(before, "revenue") == {"closing": 500, "opening": 500}
    await _carry(client, auth_headers, test_period, [revenue, expense], profit)
    carry = await async_session.scalar(select(CarryForward))
    assert carry.amount == 0
    await async_session.commit()
    assert await _income(client, auth_headers, test_period) == before
    reversal = await client.post(f"/api/v1/vouchers/{carry.voucher_id}/reverse", headers=auth_headers)
    assert reversal.status_code == 201, reversal.text
    await _audit_and_post(client, auth_headers, auth_headers_user2, reversal.json()["id"])
    assert await _income(client, auth_headers, test_period) == before
