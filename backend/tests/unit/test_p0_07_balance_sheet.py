"""Signed accumulated depreciation in both columns of the balance sheet."""
from decimal import Decimal

import pytest

from app.models.account import Account
from app.models.period import AccountBalance


@pytest.mark.asyncio
@pytest.mark.parametrize("prior, charge", [(0, 100), (100, 50), (150, -50)])
async def test_depreciation_is_deducted_once(
    client, auth_headers, async_session, test_period, prior, charge
):
    # Debit-positive snapshots. The previous expense has not yet been transferred.
    for code, name, kind, dc, opening, movement in (
        ("1601", "固定资产", "asset", "D", 1000, 0),
        ("4001", "实收资本", "equity", "C", -1000, 0),
        ("1602", "累计折旧", "asset", "C", -prior, -charge),
        ("6602", "管理费用", "expense", "D", prior, charge),
    ):
        account = Account(code=code, name=name, type=kind, dc_type=dc, level=1)
        async_session.add(AccountBalance(
            account=account, period_id=test_period.id,
            opening_debit=max(opening, 0), opening_credit=max(-opening, 0),
            current_debit=max(movement, 0), current_credit=max(-movement, 0),
            closing_debit=max(opening + movement, 0),
            closing_credit=max(-opening - movement, 0),
        ))
    await async_session.commit()
    response = await client.get(
        "/api/v1/statements/balance-sheet",
        params={"period_id": str(test_period.id)}, headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    report = response.json()
    items = {i["name"]: i for s in report["sections"] for i in s["items"]}
    for key, depreciation in (("opening", prior), ("closing", prior + charge)):
        assert Decimal(items["累计折旧"][key]) == -depreciation
        assert Decimal(items["固定资产"][key]) == 1000
        for side in ("assets", "liabilities_equity"):
            assert Decimal(report["totals"][side][key]) == 1000 - depreciation
