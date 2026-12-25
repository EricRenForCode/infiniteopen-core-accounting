from datetime import date

import pytest

from app.core.security import create_access_token
from app.models.asset import FixedAsset, FixedAssetDepreciation
from app.models.period import AccountBalance, CarryForward, CarryTemplate
from app.models.voucher import Voucher


@pytest.mark.asyncio
async def test_period_details_scoped_to_month_and_token(
    client, auth_headers, test_user, test_period, test_accounts, async_session,
):
    assets = [
        FixedAsset(
            code=f"FA-{n}", name=f"设备{n}", category="设备",
            purchase_date=date(2026, 7 if n == 7 else 6, 1),
            purchase_amount=1200, useful_life_months=12,
            net_value=0 if n == 8 else 1200, status="disposed" if n == 9 else "in_use",
        )
        for n in range(1, 10)
    ]
    async_session.add_all(assets)
    await async_session.flush()
    async_session.add(FixedAssetDepreciation(
        asset_id=assets[5].id, period_id=test_period.id, recorded_by=test_user.id,
        amount=100, accumulated_depreciation=100, net_value=1100,
    ))
    cash, _, liability = test_accounts
    async_session.add_all([
        AccountBalance(period_id=test_period.id, account_id=cash.id, opening_credit=1234, closing_credit=1234),
        AccountBalance(period_id=test_period.id, account_id=liability.id, opening_debit=1234, closing_debit=1234),
    ])
    await async_session.commit()

    limited = create_access_token(
        user_id=str(test_user.id), username=test_user.username, role="viewer", permissions=["ai:use"],
    )
    for method, path in [("GET", "/carry-forward/check"), ("POST", "/ai/period/check")]:
        async def check(headers):
            res = await client.request(
                method, "/api/v1" + path, params={"period_id": str(test_period.id)}, headers=headers,
            )
            assert res.status_code == 200, res.text
            data = res.json()
            assert data["summary"] == {"pass": 6, "warn": 4, "fail": 0}
            assert data["can_close"] is True
            return {item["id"]: item for item in data["checks"]}

        full = await check(auth_headers)
        assert full[3]["items"] == [f"FA-{n} 设备{n}" for n in range(1, 6)]
        assert full[5]["items"] == [
            f"{cash.code} {cash.name} · 贷 1,234.00 元",
            f"{liability.code} {liability.name} · 借 1,234.00 元",
        ]
        redacted = await check({"Authorization": f"Bearer {limited}"})
        assert redacted[3]["items"] == redacted[5]["items"] == []
        assert "5 项" in redacted[3]["detail"]


@pytest.mark.asyncio
async def test_repeated_or_reversed_vouchers_do_not_cover_another_template(
    client, auth_headers, test_user, test_period, test_accounts, async_session,
):
    expense, revenue = CarryTemplate(name="费用"), CarryTemplate(name="收入")
    async_session.add_all([expense, revenue, CarryTemplate(name="停用", is_enabled=False)])
    await async_session.flush()
    cash, _, liability = test_accounts

    for index, (template, status) in enumerate([
        (expense, "posted"), (expense, "posted"), (revenue, "reversed"), (None, "draft"),
    ]):
        voucher = Voucher(
            voucher_no=f"JZ-00{index}", date=date(2026, 6, 30), status=status,
            period_id=test_period.id, creator_id=test_user.id,
        )
        async_session.add(voucher)
        await async_session.flush()
        if template:
            async_session.add(CarryForward(
                period_id=test_period.id, template_id=template.id, voucher_id=voucher.id,
                from_account_id=cash.id, to_account_id=liability.id, amount=100,
            ))
    await async_session.commit()

    res = await client.get(
        "/api/v1/carry-forward/check", params={"period_id": str(test_period.id)}, headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    checks = {item["id"]: item for item in res.json()["checks"]}
    assert checks[7]["status"] == "warn" and checks[7]["items"] == ["收入"]
    assert checks[1]["status"] == "fail" and checks[1]["items"] == ["JZ-003"]
    assert res.json()["can_close"] is False
