"""Closing a period freezes its reported amounts even if accounts are retired."""
from decimal import Decimal

import pytest

from tests.review import voucher_action
from app.models.account import Account


@pytest.mark.asyncio
async def test_closed_reports_include_retired_accounts_and_parents(
    async_session, client, auth_headers, auth_headers_user2, test_period
):
    bank = Account(code="1002", name="银行存款", level=1, type="asset", dc_type="D")
    revenue = Account(code="6001", name="主营业务收入", level=1, type="revenue", dc_type="C")
    async_session.add_all([bank, revenue])
    await async_session.flush()
    branch = Account(
        code="100201", name="银行存款明细", level=2, type="asset", dc_type="D",
        parent_id=bank.id, is_cash=True,
    )
    async_session.add(branch)
    await async_session.commit()

    params = {"period_id": str(test_period.id)}
    created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        **params, "date": "2026-06-15",
        "entries": [
            {"row_number": 1, "account_id": str(branch.id), "summary": "收款", "debit_amount": "100"},
            {"row_number": 2, "account_id": str(revenue.id), "summary": "收入", "credit_amount": "100"},
        ],
    })
    assert created.status_code == 201, created.text
    url = f"/api/v1/vouchers/{created.json()['id']}"
    for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
        response = await voucher_action(client, f"{url}/{action}", headers=headers)
        assert response.status_code == 200, response.text
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text

    async def read_reports():
        results = []
        for path, extra in (
            ("reports/trial-balance", {}), ("reports/trial-balance", {"level": 1}),
            ("statements/balance-sheet", {}), ("statements/income", {}),
            ("statements/cash-flow", {}), (f"reports/detail-ledger/{revenue.id}", {}),
        ):
            response = await client.get(f"/api/v1/{path}", headers=auth_headers, params={**params, **extra})
            assert response.status_code == 200, response.text
            results.append(response.json())
        return results

    before = await read_reports()
    trial, top, sheet, income, cash, detail = before
    assert trial["summary"] == top["summary"]
    assert all(not row["children"] for row in top["rows"])
    assert Decimal(top["summary"]["total_current_debit"]) == 100
    assert Decimal(top["summary"]["total_current_credit"]) == 100
    assert Decimal(sheet["totals"]["assets"]["closing"]) == 100
    assert Decimal(sheet["totals"]["liabilities_equity"]["closing"]) == 100
    assert Decimal(income["totals"]["net_profit"]["closing"]) == 100
    assert Decimal(cash["totals"]["net_increase"]["closing"]) == 100
    assert Decimal(detail["closing_balance"]) == 100

    for account in (revenue, branch, bank):
        response = await client.put(
            f"/api/v1/accounts/{account.id}", headers=auth_headers, json={"is_enabled": False},
        )
        assert response.status_code == 200, response.text
        assert not response.json()["is_enabled"]
        assert await read_reports() == before
