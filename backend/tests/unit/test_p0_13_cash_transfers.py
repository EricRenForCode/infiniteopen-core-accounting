from decimal import Decimal

import pytest

from tests.review import voucher_action
from app.models.account import Account


@pytest.mark.asyncio
async def test_cash_only_voucher_is_excluded_without_netting_external_flows(
    async_session, client, auth_headers, auth_headers_user2, test_period, test_accounts
):
    cash, expense, liability = test_accounts
    bank = Account(code="1002", name="银行存款", type="asset", dc_type="D", level=1, is_cash=True)
    async_session.add(bank)
    await async_session.commit()
    params = {"period_id": str(test_period.id)}

    async def post(debit, credit, amount, summary):
        create = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            **params, "date": "2026-06-17", "entries": [
                {"row_number": 1, "account_id": str(debit.id), "summary": summary, "debit_amount": amount},
                {"row_number": 2, "account_id": str(credit.id), "summary": summary, "credit_amount": amount},
            ],
        })
        assert create.status_code == 201, create.text
        path = f"/api/v1/vouchers/{create.json()['id']}"
        for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
            response = await voucher_action(client, f"{path}/{action}", headers=headers)
            assert response.status_code == 200, response.text

    async def check(inflow, outflow):
        report = await client.get("/api/v1/statements/cash-flow", headers=auth_headers, params=params)
        assert report.status_code == 200, report.text
        data = report.json()
        items = [Decimal(item["closing"]) for section in data["sections"] for item in section["items"]]
        assert items == [inflow, -outflow, 0, 0, 0, 0]
        assert Decimal(data["totals"]["net_increase"]["closing"]) == sum(items)

    await post(cash, bank, 300, "银行取现")
    await check(0, 0)
    await post(bank, cash, 50, "存现")
    await post(bank, liability, 70, "收到押金")
    await post(expense, cash, 100, "采购")
    await check(70, 100)
