import pytest

from tests.review import voucher_action
from app.models.account import Account


@pytest.mark.asyncio
async def test_month_end_flags_unmatched_bank_activity_until_statement_arrives(
    client, auth_headers, auth_headers_user2, test_period, async_session, test_accounts,
):
    _, _, liability = test_accounts
    bank = Account(code="100201", name="银行存款", type="asset", dc_type="D", level=1, is_cash=True)
    async_session.add(bank)
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        **params, "date": "2026-06-10", "entries": [
            {"row_number": 1, "account_id": str(bank.id), "summary": "收款", "debit_amount": 500},
            {"row_number": 2, "account_id": str(liability.id), "summary": "押金", "credit_amount": 500},
        ],
    })
    assert created.status_code == 201, created.text
    path = f"/api/v1/vouchers/{created.json()['id']}"
    for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
        result = await voucher_action(client, f"{path}/{action}", headers=headers)
        assert result.status_code == 200, result.text

    async def bank_check():
        check = await client.get("/api/v1/carry-forward/check", headers=auth_headers, params=params)
        assert check.status_code == 200, check.text
        checks = {item["id"]: item for item in check.json()["checks"]}
        assert checks[9]["status"] == "warn"  # no automated provisional-entry check
        return checks[6]

    mismatch = await bank_check()
    assert mismatch["status"] == "warn"
    assert "500" in mismatch["detail"]
    imported = await client.post("/api/v1/bank-journals/import", headers=auth_headers, json={
        **params, "account_id": str(bank.id),
        "rows": [{"date": "2026-06-10", "summary": "收款", "debit": "500.00"}],
    })
    assert imported.status_code == 200, imported.text
    assert (await bank_check())["status"] == "pass"
