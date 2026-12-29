"""Keep the original opening month and verify year-end closing without templates."""

import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import insert, select, text

from app.core.security import create_access_token
from app.models.account import Account
from app.models.period import AccountBalance, Period
from tests.integration.test_p0_06_income_api import _carry, _post


async def _month(client, headers, year, month, status=201):
    response = await client.post("/api/v1/periods", headers=headers, json={"year": year, "month": month})
    assert response.status_code == status, response.text
    return response.json()


async def test_prepend_preserves_editable_opening_and_allows_gap_fill(
    client, auth_headers, test_accounts, test_period,
):
    cash, _, payable = test_accounts
    path = f"/api/v1/periods/{test_period.id}/opening-balances"
    saved = await client.put(path, headers=auth_headers, json={"entries": [
        {"account_id": str(cash.id), "opening_debit": "125.19"},
        {"account_id": str(payable.id), "opening_credit": "125.19"},
    ]})
    assert saved.status_code == 200 and saved.json()["editable"]
    for year, month in [(2026, 5), (2025, 12)]:
        refused = await _month(client, auth_headers, year, month, 409)
        assert "首期 2026 年 6 月" in refused["error"]["message"]
    assert (await client.get(path, headers=auth_headers)).json() == saved.json()
    await _month(client, auth_headers, 2026, 8)
    july = await _month(client, auth_headers, 2026, 7)
    carried = await client.get(f"/api/v1/periods/{july['id']}/opening-balances", headers=auth_headers)
    assert Decimal(carried.json()["total_debit"]) == Decimal("125.19")
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text


@pytest.mark.parametrize("status", ["posted", "reversed"])
async def test_cannot_prepend_after_posting_even_without_snapshot(
    client, auth_headers, posted_voucher, async_session, status,
):
    posted_voucher.status = status
    await async_session.commit()
    result = await _month(client, auth_headers, 2026, 5, 409)
    assert "记账记录" in result["error"]["message"]


async def test_opening_waits_for_parent_lock_then_checks_new_child(
    engine, client, auth_headers, async_session, test_accounts, test_period,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL row locks")
    cash, _, payable = test_accounts
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        async with engine.begin() as gate:
            await gate.execute(select(Account.id).where(Account.id == cash.id).with_for_update())
            await gate.execute(insert(Account).values(
                code="100101", name="备用金", parent_id=cash.id, level=2,
                type="asset", dc_type="D", is_cash=True,
            ))
            pending = requests.create_task(client.put(
                f"/api/v1/periods/{test_period.id}/opening-balances", headers=auth_headers,
                json={"entries": [
                    {"account_id": str(cash.id), "opening_debit": "100"},
                    {"account_id": str(payable.id), "opening_credit": "100"},
                ]},
            ))
            waiting = text("""
                SELECT EXISTS (
                    SELECT FROM pg_locks
                    WHERE relation = 'accounts'::regclass AND mode = 'RowShareLock'
                      AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                )
            """)
            while not await gate.scalar(waiting):
                assert not pending.done(), "opening bypassed the parent lock"
                await asyncio.sleep(0.01)
    assert pending.result().status_code == 400 and "非末级科目" in pending.result().text
    assert await async_session.scalar(select(AccountBalance.id)) is None


async def _review(client, headers, period, expected):
    result = await client.get(
        "/api/v1/carry-forward/check", headers=headers, params={"period_id": str(period.id)},
    )
    assert result.status_code == 200, result.text
    report = result.json()
    item = next(c for c in report["checks"] if c["id"] == 7)
    assert item["name"] == "年末结转" and item["status"] == expected, item
    assert report["can_close"] is (expected == "pass")
    closed = await client.post(f"/api/v1/periods/{period.id}/close", headers=headers)
    if expected == "fail":
        assert closed.status_code == 409 and item["detail"] in closed.text, closed.text
    else:
        assert closed.status_code == 200, closed.text
    return item["items"]


@pytest.mark.parametrize("sales", [120, 40, 100])
async def test_december_manual_profit_loss_or_break_even_without_templates(
    client, auth_headers, auth_headers_user2, test_accounts, async_session, sales,
):
    cash, expense, _ = test_accounts
    december = Period(year=2026, month=12, status="open")
    revenue = Account(code="6001", name="主营业务收入", type="revenue", level=1, dc_type="C")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    retained = Account(code="4104", name="利润分配", type="equity", level=1, dc_type="C")
    async_session.add_all([december, revenue, profit, retained])
    await async_session.commit()

    async def post(debit, credit, amount):
        await _post(client, auth_headers, auth_headers_user2, december, [(debit, amount), (credit, -amount)])

    await post(cash, revenue, sales)
    await post(expense, cash, 100)
    items = await _review(client, auth_headers, december, "fail")
    assert [item.split()[0] for item in items] == ["6001", "6602"]
    assert await async_session.scalar(select(Period.id).where(Period.year == 2027)) is None
    await async_session.commit()
    # Use separate entries even at break-even, so the income report can
    # distinguish transfers to 4103 from ordinary revenue and expense activity.
    await post(revenue, profit, sales)
    await post(profit, expense, 100)
    result = sales - 100
    if result:
        item, = await _review(client, auth_headers, december, "fail")
        assert "4103 本年利润" in item and ("贷" if result > 0 else "借") in item
        if result > 0:
            await post(profit, retained, result)
        else:
            await post(retained, profit, -result)
    assert await _review(client, auth_headers, december, "pass") == []
    january = await async_session.scalar(select(Period).where(Period.year == 2027, Period.month == 1))
    openings = {b.account_id: b.opening_credit - b.opening_debit for b in await async_session.scalars(
        select(AccountBalance).where(AccountBalance.period_id == january.id)
    )}
    assert all(openings[a.id] == 0 for a in (expense, revenue, profit))
    assert openings.get(retained.id, 0) == result
    income = await client.get(
        "/api/v1/statements/income", headers=auth_headers, params={"period_id": str(december.id)},
    )
    assert Decimal(income.json()["totals"]["revenue"]["closing"]) == sales
    assert Decimal(income.json()["totals"]["net_profit"]["closing"]) == result


async def test_december_checks_offsetting_profit_children_and_hides_restricted_amounts(
    client, auth_headers, test_user, async_session,
):
    december = Period(year=2026, month=12, status="open")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    async_session.add_all([december, profit])
    await async_session.flush()
    for code, debit, credit in [("410301", 0, 725), ("CUSTOM", 725, 0)]:
        account = Account(
            code=code, name=code, type="equity", level=2, dc_type="C",
            parent_id=profit.id, is_enabled=code != "CUSTOM",
        )
        async_session.add(AccountBalance(
            period_id=december.id, account=account, opening_debit=debit, closing_debit=debit,
            opening_credit=credit, closing_credit=credit,
        ))
    await async_session.commit()
    items = await _review(client, auth_headers, december, "fail")
    assert [item.split()[0] for item in items] == ["410301", "CUSTOM"]
    assert all("725.00" in item for item in items)
    token = create_access_token(
        user_id=str(test_user.id), username=test_user.username, role="viewer", permissions=["ai:use"],
    )
    response = await client.get(
        "/api/v1/carry-forward/check", headers={"Authorization": f"Bearer {token}"},
        params={"period_id": str(december.id)},
    )
    assert response.status_code == 200
    assert not response.json()["can_close"] and "725.00" not in response.text and "CUSTOM" not in response.text


@pytest.mark.parametrize("manual", [True, False])
async def test_custom_profit_subtree_keeps_income_and_retained_earnings_through_both_transfers(
    client, auth_headers, auth_headers_user2, test_cash_account, async_session, manual,
):
    december = Period(year=2026, month=12, status="open")
    income = Account(code="6001", name="主营业务收入", type="revenue", level=1, dc_type="C")
    profit = Account(code="4103", name="本年利润", type="equity", level=1, dc_type="C")
    branch = Account(code="REGION", name="区域", type="equity", level=2, dc_type="C", parent=profit)
    child = Account(code="CUSTOM", name="区域利润", type="equity", level=3, dc_type="C", parent=branch)
    distribution = Account(code="4104", name="利润分配", type="equity", level=1, dc_type="C")
    retained = Account(code="RETAINED", name="未分配利润", type="equity", level=2, dc_type="C", parent=distribution)
    async_session.add_all([december, income, child, retained])
    await async_session.commit()

    async def verify(period_id, *, opening=False):
        async def statement(path):
            result = await client.get(
                f"/api/v1/statements/{path}", headers=auth_headers, params={"period_id": str(period_id)},
            )
            assert result.status_code == 200, result.text
            return result.json()

        sheet = await statement("balance-sheet")
        values = {item["name"]: item for section in sheet["sections"] for item in section["items"]}
        column = "opening" if opening else "closing"
        assert Decimal(values["未分配利润"][column]) == 915
        assert Decimal(values["其他权益"][column]) == 0
        report = await statement("income")
        for key in ("revenue", "net_profit"):
            total = report["totals"][key]
            assert Decimal(total["closing"]) == (0 if opening else 915)
            if opening:
                assert Decimal(total["prior"]) == 915

    await _post(client, auth_headers, auth_headers_user2, december, [(test_cash_account, 915), (income, -915)])
    await verify(december.id)
    if manual:
        await _post(client, auth_headers, auth_headers_user2, december, [(income, 915), (child, -915)])
    else:
        await _carry(client, auth_headers, december, [income], child)
    item, = await _review(client, auth_headers, december, "fail")
    assert "CUSTOM" in item
    await verify(december.id)
    await _post(client, auth_headers, auth_headers_user2, december, [(child, 915), (retained, -915)])
    assert await _review(client, auth_headers, december, "pass") == []
    await verify(december.id)
    january = await async_session.scalar(select(Period.id).where(Period.year == 2027, Period.month == 1))
    await verify(january, opening=True)
