"""Inventory quantities must travel with amounts across all posting paths."""

from decimal import Decimal as D
from io import BytesIO
from uuid import UUID

from openpyxl import Workbook
from sqlalchemy import select

from app.models.auxiliary import Counterparty
from app.models.period import AccountBalance, CarryForward, CarryTemplate, Period
from app.models.voucher import Voucher, VoucherEntry
from tests.integration.test_p0_06_income_api import _audit_and_post, _post


async def _ledger(client, headers, period, stock):
    res = await client.get(f"/api/v1/reports/quantity-ledger/{stock.id}",
                           params={"period_id": str(period.id)}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _state(data):
    return tuple(D(data[k]) for k in ("opening_quantity", "opening_amount", "closing_quantity", "closing_amount"))


async def test_inventory_openings_cross_year_with_reversal_and_quiet_month(
    client, async_session, auth_headers, auth_headers_user2, test_accounts, test_quantity_account,
):
    stock = test_quantity_account
    _, expense, payable = test_accounts
    december = Period(year=2026, month=12, status="open")
    async_session.add(december)
    await async_session.commit()

    async def close(month):
        res = await client.post(f"/api/v1/periods/{month.id}/close", headers=auth_headers)
        assert res.status_code == 200, res.text
        result = await async_session.scalar(select(Period).where(Period.status == "open"))
        await async_session.commit()
        return result

    await _post(client, auth_headers, auth_headers_user2, december, [
        (stock, 1000, {"quantity": "10", "price": 100}), (payable, -1000),
    ])
    january = await close(december)
    assert _state(await _ledger(client, auth_headers, january, stock)) == (10, 1000, 10, 1000)
    await _post(client, auth_headers, auth_headers_user2, january, [
        (expense, 300), (stock, -300, {"quantity": 3, "price": 100}),
    ])
    ledger = await _ledger(client, auth_headers, january, stock)
    assert _state(ledger) == (10, 1000, 7, 700)
    assert D(ledger["rows"][0]["quantity_balance"]) == 7
    assert D(ledger["total_quantity_out"]) == 3
    assert ledger["quantity_warning"] is None
    assert _state(await _ledger(client, auth_headers, december, stock)) == (0, 0, 10, 1000)
    vid = await async_session.scalar(select(Voucher.id).where(Voucher.period_id == january.id))
    await async_session.commit()
    reverse = await client.post(f"/api/v1/vouchers/{vid}/reverse", headers=auth_headers)
    assert reverse.status_code == 201
    assert _state(await _ledger(client, auth_headers, january, stock)) == (10, 1000, 7, 700)
    await _audit_and_post(client, auth_headers, auth_headers_user2, reverse.json()["id"])
    february = await close(january)
    assert _state(await _ledger(client, auth_headers, february, stock)) == (10, 1000, 10, 1000)


async def test_carry_transfers_quantities_by_customer_then_reverses(
    client, async_session, auth_headers, auth_headers_user2, test_accounts, test_quantity_account, test_period,
):
    stock = test_quantity_account
    stock.aux_types = ["单位"]
    _, expense, payable = test_accounts
    customers = [Counterparty(code=f"C{i}", name=f"客户{i}") for i in range(2)]
    template = CarryTemplate(name="结转成本", rules={
        "from_accounts": [str(stock.id)], "to_account": str(expense.id),
    })
    async_session.add_all([template, *customers])
    await async_session.commit()

    for customer, qty in zip(customers, (2, 4), strict=True):
        await _post(client, auth_headers, auth_headers_user2, test_period, [
            (stock, qty * 100, {"quantity": qty, "price": 100, "auxiliaries": [
                {"aux_type": "单位", "counterparty_id": str(customer.id)}
            ]}), (payable, -qty * 100),
        ])
    for count in (1, 0):
        res = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
            "period_id": str(test_period.id), "template_ids": [str(template.id)],
        })
        assert res.status_code == 200 and res.json()["executed"] == count, res.text
        assert _state(await _ledger(client, auth_headers, test_period, stock)) == (0, 0, 0, 0)
    vid = await async_session.scalar(select(CarryForward.voucher_id))
    await async_session.commit()
    voucher = (await client.get(f"/api/v1/vouchers/{vid}", headers=auth_headers)).json()
    assert {
        UUID(e["auxiliaries"][0]["counterparty"]["id"]): (D(e["quantity"]), D(e["price"]))
        for e in voucher["entries"] if e["account_id"] == str(stock.id)
    } == {customers[0].id: (2, 100), customers[1].id: (4, 100)}
    reverse = await client.post(f"/api/v1/vouchers/{vid}/reverse", headers=auth_headers)
    assert reverse.status_code == 201
    await _audit_and_post(client, auth_headers, auth_headers_user2, reverse.json()["id"])
    assert _state(await _ledger(client, auth_headers, test_period, stock)) == (0, 0, 6, 600)


async def test_excel_quantity_price_are_preserved_and_invalid_groups_are_skipped(
    client, async_session, auth_headers, auth_headers_user2, test_accounts, test_quantity_account, test_period,
):
    book = Workbook()
    book.active.append(["voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount",
                        "quantity", "price"])
    for no, qty, price in [("01", 10, 10), ("02", None, 10), ("03", 0, None), ("04", 1, "=50+50")]:
        book.active.append([no, "2026-06-10", "1405", "购入", 100, 0, qty, price])
        book.active.append([no, "2026-06-10", "2202", "应付", 0, 100])
    buf = BytesIO()
    book.save(buf)
    res = await client.post("/api/v1/vouchers/import", headers=auth_headers, params={"period_id": str(test_period.id)},
                            files={"file": ("inventory.xlsx", buf.getvalue())})
    assert res.status_code == 200, res.text
    assert (res.json()["imported"], res.json()["skipped"]) == (1, 3)
    assert [e["row"] for e in res.json()["errors"]] == [4, 6, 8]
    assert "quantity" in res.json()["errors"][0]["error"]
    entry, = (await async_session.scalars(select(VoucherEntry).where(
        VoucherEntry.account_id == test_quantity_account.id))).all()
    assert (entry.quantity, entry.price) == (10, 10)
    await async_session.commit()
    await _audit_and_post(client, auth_headers, auth_headers_user2, entry.voucher_id)
    assert _state(await _ledger(client, auth_headers, test_period, test_quantity_account)) == (0, 0, 10, 100)


async def test_amount_only_opening_is_visible_and_automatic_carry_refuses_to_guess_units(
    client, async_session, auth_headers, test_accounts, test_quantity_account, test_period,
):
    _, expense, payable = test_accounts
    stock = test_quantity_account
    template = CarryTemplate(name="结转成本", rules={"from_accounts": [str(stock.id)], "to_account": str(expense.id)})
    async_session.add_all([
        template,
        AccountBalance(period_id=test_period.id, account_id=stock.id, opening_debit=300, closing_debit=300),
        AccountBalance(period_id=test_period.id, account_id=payable.id, opening_credit=300, closing_credit=300),
    ])
    await async_session.commit()
    ledger = await _ledger(client, auth_headers, test_period, stock)
    assert _state(ledger) == (0, 300, 0, 300)
    assert ledger["quantity_warning"]
    res = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
        "period_id": str(test_period.id), "template_ids": [str(template.id)],
    })
    assert res.status_code == 400 and "期初数量" in res.text
    assert await async_session.scalar(select(CarryForward.id)) is None
