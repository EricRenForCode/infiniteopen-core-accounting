"""Protect detail account categories from setup through reporting and closing."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.account import Account
from tests.integration.test_p0_06_income_api import _amounts, _income, _post
from tests.unit.test_p0_03_openings import _entries, _save


@pytest.fixture
async def revenue(async_session):
    parent = Account(code="6001", name="主营业务收入", type="revenue", dc_type="C", level=1)
    async_session.add(parent)
    await async_session.commit()
    return parent


async def _add(client, headers, parent, **overrides):
    return await client.post("/api/v1/accounts", headers=headers, json={
        "parent_id": str(parent.id), "code": parent.code + "01", "level": parent.level + 1,
        "name": "明细", "type": parent.type, "dc_type": parent.dc_type, **overrides,
    })


async def test_revenue_detail_is_included_in_both_statements(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_cash_account, revenue,
):
    wrong = await _add(client, auth_headers, revenue, type="asset", dc_type="D")
    assert wrong.status_code == 400 and "上级" in wrong.text
    response = await _add(client, auth_headers, revenue)
    assert response.status_code == 201, response.text
    detail = await async_session.scalar(select(Account).where(Account.code == "600101"))
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, test_period, [(test_cash_account, 100), (detail, -100)])
    income = await _income(client, auth_headers, test_period)
    for key in ("revenue", "net_profit"):
        assert _amounts(income, key)["closing"] == 100
    sheet = await client.get("/api/v1/statements/balance-sheet", headers=auth_headers,
                             params={"period_id": str(test_period.id)})
    assert sheet.status_code == 200, sheet.text
    for key in ("assets", "liabilities_equity"):
        assert Decimal(sheet.json()["totals"][key]["closing"]) == 100
    assert (await _add(client, auth_headers, detail)).status_code == 409


async def test_opening_or_draft_cannot_be_stranded_on_a_parent(
    client, auth_headers, test_period, test_accounts, draft_voucher,
):
    cash, _, liability = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, liability))
    assert (await _add(client, auth_headers, liability)).status_code == 409
    await _save(client, auth_headers, test_period.id, [])
    assert (await _add(client, auth_headers, liability)).status_code == 201
    assert (await _add(client, auth_headers, cash)).status_code == 409


async def test_disabled_parent_can_be_found_and_reenabled(client, auth_headers, revenue):
    url = f"/api/v1/accounts/{revenue.id}"
    assert (await client.put(url, headers=auth_headers, json={"is_enabled": False})).status_code == 200
    assert (await _add(client, auth_headers, revenue)).status_code == 409
    tree = "/api/v1/accounts/tree"
    assert (await client.get(tree, headers=auth_headers)).json()["accounts"] == []
    response = await client.get(tree, headers=auth_headers, params={"include_disabled": "true"})
    assert response.json()["accounts"][0]["is_enabled"] is False
    assert (await client.put(url, headers=auth_headers, json={"is_enabled": True})).status_code == 200
    assert (await _add(client, auth_headers, revenue)).status_code == 201


async def test_inherited_legacy_error_blocks_misleading_reports_and_close(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_cash_account, revenue,
):
    branch = Account(parent_id=revenue.id, code="600101", name="服务", type="revenue", dc_type="C", level=2)
    async_session.add(branch)
    await async_session.flush()
    leaf = Account(parent_id=branch.id, code="60010101", name="咨询", type="revenue", dc_type="C", level=3)
    async_session.add(leaf)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, test_period, [(test_cash_account, 100), (leaf, -100)])
    # Simulate pre-upgrade data without changing financial history through the API.
    branch.type = leaf.type = "asset"
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    for report in ("income", "balance-sheet"):
        r = await client.get(f"/api/v1/statements/{report}", headers=auth_headers, params=params)
        assert r.status_code == 409 and leaf.code in r.text, r.text
    check = await client.get("/api/v1/carry-forward/check", headers=auth_headers, params=params)
    assert check.json()["can_close"] is False
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 409, closed.text


async def test_legacy_mismatch_cannot_receive_openings_or_new_entries(
    client, auth_headers, async_session, test_period, test_cash_account, revenue,
):
    wrong = Account(parent_id=revenue.id, code="600101", name="服务", type="asset", dc_type="D", level=2)
    async_session.add(wrong)
    await async_session.commit()
    opening = await client.put(
        f"/api/v1/periods/{test_period.id}/opening-balances", headers=auth_headers,
        json={"entries": _entries(test_cash_account, wrong)},
    )
    assert opening.status_code == 409 and wrong.code in opening.text
    voucher = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        "period_id": str(test_period.id), "date": "2026-06-15", "entries": [
            {"row_number": 1, "summary": "销售", "account_id": str(test_cash_account.id), "debit_amount": 100},
            {"row_number": 2, "summary": "销售", "account_id": str(wrong.id), "credit_amount": 100},
        ],
    })
    assert voucher.status_code == 400 and wrong.code in voucher.text, voucher.text
