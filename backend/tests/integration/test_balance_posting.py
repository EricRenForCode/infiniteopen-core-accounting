"""Posting and roll-forward must preserve the actual side of each balance."""

from decimal import Decimal

import pytest

from tests.review import voucher_action


async def _set_openings(client, headers, period, entries):
    response = await client.put(
        f"/api/v1/periods/{period.id}/opening-balances",
        headers=headers,
        json={"entries": entries},
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_balanced"]


async def _trial_balance(client, headers, period):
    response = await client.get(
        "/api/v1/reports/trial-balance",
        headers=headers,
        params={"period_id": str(period.id), "include_zero": True},
    )
    assert response.status_code == 200, response.text
    report = response.json()
    totals = report["summary"]
    for prefix in ("opening", "current", "closing"):
        assert Decimal(totals[f"total_{prefix}_debit"]) == Decimal(totals[f"total_{prefix}_credit"])
    return {row["account_id"]: row for row in report["rows"]}


def _sides(row, prefix):
    return Decimal(row[f"{prefix}_debit"]), Decimal(row[f"{prefix}_credit"])


@pytest.mark.parametrize("amounts,debit,credit", [
    (["30.00"], 0, 70),                       # still on the reverse side
    (["30.00", "70.00"], 0, 0),              # exactly settled
    (["99.98", "0.03"], Decimal("0.01"), 0), # crossed zero by one cent
])
async def test_post_through_reverse_openings_and_close_period(
    client, auth_headers, auth_headers_user2, test_period, test_accounts,
    amounts, debit, credit,
):
    asset, _, liability = test_accounts
    asset_id, liability_id = str(asset.id), str(liability.id)
    await _set_openings(client, auth_headers, test_period, [
        {"account_id": asset_id, "opening_credit": "100.00"},
        {"account_id": liability_id, "opening_debit": "100.00"},
    ])

    for amount in amounts:
        created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            "date": "2026-06-15",
            "period_id": str(test_period.id),
            "entries": [
                {"row_number": 1, "account_id": asset_id, "summary": "冲抵", "debit_amount": amount},
                {"row_number": 2, "account_id": liability_id, "summary": "冲抵", "credit_amount": amount},
            ],
        })
        assert created.status_code == 201, created.text
        url = f"/api/v1/vouchers/{created.json()['id']}"
        submitted = await client.post(f"{url}/submit", headers=auth_headers)
        assert submitted.status_code == 200, submitted.text
        audited = await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)
        assert audited.status_code == 200, audited.text
        posted = await voucher_action(client, f"{url}/post", headers=auth_headers)
        assert posted.status_code == 200, posted.text

    rows = await _trial_balance(client, auth_headers, test_period)
    assert _sides(rows[asset_id], "closing") == (debit, credit)
    assert _sides(rows[liability_id], "closing") == (credit, debit)
    assert Decimal(rows[asset_id]["closing_balance"]) == debit - credit
    assert Decimal(rows[liability_id]["closing_balance"]) == debit - credit

    check = await client.get(
        "/api/v1/carry-forward/check", params={"period_id": str(test_period.id)}, headers=auth_headers,
    )
    assert check.status_code == 200, check.text
    direction = next(item for item in check.json()["checks"] if item["id"] == 5)
    assert direction["status"] == ("warn" if credit else "pass")

    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    current = await client.get("/api/v1/periods/current", headers=auth_headers)
    assert current.status_code == 200, current.text
    assert current.json()["month"] == 7
    opening = await client.get(
        f"/api/v1/periods/{current.json()['id']}/opening-balances", headers=auth_headers,
    )
    assert opening.status_code == 200, opening.text
    carried = {row["account_id"]: row for row in opening.json()["rows"]}
    for account_id in (asset_id, liability_id):
        assert _sides(carried[account_id], "opening") == _sides(rows[account_id], "closing")


@pytest.mark.parametrize("source_amount", [10, 40, 50])
async def test_carry_forward_applies_each_entry_to_its_own_balance(
    client, auth_headers, test_period, test_accounts, source_amount,
):
    cash_id, expense_id, payable_id = [str(account.id) for account in test_accounts]
    # Test a reverse, zero, and normal opening on the destination.
    diff = 40 - source_amount
    openings = [
        {"account_id": cash_id, "opening_credit": 40},
        {"account_id": expense_id, "opening_debit": source_amount},
    ]
    if diff:
        openings.append({
            "account_id": payable_id, "opening_debit": max(diff, 0), "opening_credit": max(-diff, 0),
        })
    await _set_openings(client, auth_headers, test_period, openings)
    created = await client.post("/api/v1/carry-forward/templates", headers=auth_headers, json={
        "name": "结转反向余额",
        "rules": {"from_accounts": [cash_id, expense_id], "to_account": payable_id},
    })
    assert created.status_code == 201, created.text
    payload = {"period_id": str(test_period.id), "template_ids": [created.json()["id"]]}
    result = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["executed"] == 1

    rows = await _trial_balance(client, auth_headers, test_period)
    assert _sides(rows[cash_id], "current") == (40, 0)
    assert _sides(rows[expense_id], "current") == (0, source_amount)
    assert _sides(rows[payable_id], "current") == (max(-diff, 0), max(diff, 0))
    for account_id in (cash_id, expense_id, payable_id):
        assert _sides(rows[account_id], "closing") == (0, 0)

    vouchers = await client.get("/api/v1/vouchers", headers=auth_headers)
    assert vouchers.status_code == 200, vouchers.text
    voucher, = vouchers.json()["items"]
    assert voucher["date"] == "2026-06-30"
    assert len(voucher["entries"]) == (3 if diff else 2)
    for entry in voucher["entries"]:
        amounts = Decimal(entry["debit_amount"]), Decimal(entry["credit_amount"])
        assert amounts == _sides(rows[entry["account_id"]], "current")

    repeated = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json=payload)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["executed"] == 0


async def test_carry_forward_creates_missing_target_balance(
    client, auth_headers, test_period, test_accounts,
):
    cash_id, expense_id, payable_id = [str(account.id) for account in test_accounts]
    await _set_openings(client, auth_headers, test_period, [
        {"account_id": cash_id, "opening_credit": 40},
        {"account_id": expense_id, "opening_debit": 40},
    ])
    template = await client.post("/api/v1/carry-forward/templates", headers=auth_headers, json={
        "name": "结转至无期初科目",
        "rules": {"from_accounts": [cash_id], "to_account": payable_id},
    })
    assert template.status_code == 201, template.text
    result = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
        "period_id": str(test_period.id), "template_ids": [template.json()["id"]],
    })
    assert result.status_code == 200, result.text
    assert result.json()["executed"] == 1
    rows = await _trial_balance(client, auth_headers, test_period)
    assert _sides(rows[cash_id], "closing") == (0, 0)
    assert _sides(rows[expense_id], "closing") == (40, 0)
    assert _sides(rows[payable_id], "opening") == (0, 0)
    assert _sides(rows[payable_id], "current") == (0, 40)
    assert _sides(rows[payable_id], "closing") == (0, 40)
