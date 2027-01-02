from decimal import Decimal

import pytest

from tests.review import voucher_action


@pytest.mark.asyncio
async def test_date_range_carries_earlier_movements_on_both_sides(
    client, auth_headers, auth_headers_user2, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    params = {"period_id": str(test_period.id)}
    voucher_ids = {}
    for day, amount in ((5, 100), (16, 50), (28, 25)):
        result = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            **params, "date": f"2026-06-{day:02d}", "entries": [
                {"row_number": 1, "account_id": str(cash.id), "summary": "收款", "debit_amount": amount},
                {"row_number": 2, "account_id": str(payable.id), "summary": "应付", "credit_amount": amount},
            ],
        })
        assert result.status_code == 201, result.text
        voucher_ids[day] = result.json()["id"]
        url = f"/api/v1/vouchers/{voucher_ids[day]}"
        for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
            response = await voucher_action(client, f"{url}/{action}", headers=headers)
            assert response.status_code == 200, response.text

    for account, direction, column in ((cash, "借", "current_debit"), (payable, "贷", "current_credit")):
        path = f"/api/v1/reports/detail-ledger/{account.id}"
        response = await client.get(path, headers=auth_headers, params={
            **params, "date_from": "2026-06-16", "date_to": "2026-06-20",
        })
        assert response.status_code == 200, response.text
        data = response.json()
        assert [row["voucher_id"] for row in data["rows"]] == [voucher_ids[16]]
        assert data["opening_direction"] == data["closing_direction"] == direction
        assert Decimal(data["opening_balance"]) == 100
        assert Decimal(data[column]) == 50
        assert Decimal(data["rows"][0]["balance"]) == Decimal(data["closing_balance"]) == 150
        empty = await client.get(path, headers=auth_headers, params={
            **params, "date_from": "2026-06-17", "date_to": "2026-06-19",
        })
        assert empty.json()["rows"] == []
        assert Decimal(empty.json()["closing_balance"]) == 150
        invalid = await client.get(path, headers=auth_headers, params={
            **params, "date_from": "2026-06-17", "date_to": "2026-06-15",
        })
        assert invalid.status_code == 400
