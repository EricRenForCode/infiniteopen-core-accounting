"""Posted subledger openings, period activity and reproducible aging cutoffs."""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.auxiliary import Counterparty
from app.models.period import Period


async def test_auxiliary_opening_and_historical_cutoff(
    client, async_session, auth_headers, auth_headers_user2, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    receivable = Account(code="1122", name="应收账款", level=1, type="asset", dc_type="D",
                         aux_types=["单位"])
    payable.aux_types = ["单位"]
    customer, other = [Counterparty(code=f"C{i}", name=f"客户{i}") for i in (1, 2)]
    async_session.add_all([receivable, customer, other])
    await async_session.commit()
    base = f"/api/v1/auxiliaries/counterparties/{customer.id}"
    ar = {"account_id": str(receivable.id)}

    async def query(endpoint, **params):
        result = await client.get(f"{base}/{endpoint}", headers=auth_headers, params=params)
        assert result.status_code == 200, result.text
        return result.json()

    async def approve(vid):
        for action, headers in [("submit", auth_headers), ("audit", auth_headers_user2),
                                ("post", auth_headers)]:
            response = await voucher_action(client, f"/api/v1/vouchers/{vid}/{action}", headers=headers)
            assert response.status_code == 200, response.text

    async def post(period, day, amount, account=receivable, party=customer, draft=False):
        result = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            "period_id": str(period.id), "date": day, "entries": [
                {"row_number": 1, "account_id": str(account.id), "summary": "往来",
                 "debit_amount": max(amount, 0), "credit_amount": max(-amount, 0),
                 "auxiliaries": [{"aux_type": "单位", "counterparty_id": str(party.id)}]},
                {"row_number": 2, "account_id": str(cash.id), "summary": "收付",
                 "debit_amount": max(-amount, 0), "credit_amount": max(amount, 0)},
            ],
        })
        assert result.status_code == 201, result.text
        vid = result.json()["id"]
        if not draft:
            await approve(vid)
        return vid

    await post(test_period, "2026-06-01", 1000)
    await post(test_period, "2026-06-02", 800, party=other)
    await post(test_period, "2026-06-03", -270, account=payable)
    result = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert result.status_code == 200, result.text
    july = await async_session.scalar(select(Period).where(Period.year == 2026, Period.month == 7))
    previous = await query("aging", as_of_date="2026-06-30", **ar)
    assert Decimal(previous["total_amount"]) == 1000
    await post(july, "2026-07-10", -400)
    await post(july, "2026-07-11", 30, draft=True)
    assert await query("aging", as_of_date="2026-06-30", **ar) == previous
    today = await query("aging", as_of_date="2026-07-10", **ar)
    assert "先进先出" in today["basis"]
    assert today["total_count"] == 2 and Decimal(today["total_amount"]) == 600
    assert [Decimal(b["amount"]) for b in today["buckets"]] == [0, 600, 0, 0, 0]

    ledger = await query("ledger", period_id=str(july.id), **ar)
    assert [Decimal(ledger[f]) for f in ("opening_balance", "total_debit", "total_credit",
                                         "closing_balance")] == [1000, 0, 400, 600]
    row, = ledger["rows"]
    assert Decimal(row["balance"]) == Decimal(row["account_balance"]) == 600
    combined = await query("ledger", period_id=str(july.id))
    assert Decimal(combined["closing_balance"]) == 330
    assert [Decimal(a["closing_balance"]) for a in combined["accounts"]] == [600, -270]
    assert Decimal(combined["rows"][0]["account_balance"]) == 600

    invoice_id = await post(july, "2026-07-12", 200)
    reversal = await client.post(
        f"/api/v1/vouchers/{invoice_id}/reverse", headers=auth_headers,
    )
    assert reversal.status_code == 201, reversal.text
    assert Decimal((await query("aging", as_of_date="2026-07-12", **ar))["total_amount"]) == 800
    await approve(reversal.json()["id"])
    after = await query("aging", as_of_date="2026-07-12", **ar)
    assert [Decimal(b["amount"]) for b in after["buckets"]] == [0, 600, 0, 0, 0]
    assert after["total_count"] == 4

    for endpoint, params, code in [
        ("ledger", {"period_id": str(uuid4())}, 404),
        ("aging", {"as_of_date": "2026-02-31"}, 400),
    ]:
        failure = await client.get(f"{base}/{endpoint}", params=params, headers=auth_headers)
        assert failure.status_code == code
