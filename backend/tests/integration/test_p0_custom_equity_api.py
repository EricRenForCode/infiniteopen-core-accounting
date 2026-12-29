"""Verify custom equity through posting, closing and Excel export."""

from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from tests.review import voucher_action
from app.models.account import Account
from app.models.period import AccountBalance


async def test_custom_equity_survives_close_and_export(
    client, auth_headers, auth_headers_user2, test_period, test_cash_account,
):
    async def equity(code, parent_id=None):
        response = await client.post("/api/v1/accounts", headers=auth_headers, json={
            "code": code, "name": f"权益 {code}", "type": "equity", "dc_type": "C",
            "level": 2 if parent_id else 1, "parent_id": parent_id,
        })
        assert response.status_code == 201, response.text
        return response.json()["id"]

    custom = await equity("4003")
    child = await equity("EQ-A", await equity("EQ"))
    capital = await equity("400101", await equity("4001"))
    period_id = str(test_period.id)
    cash = str(test_cash_account.id)
    opening = await client.put(
        f"/api/v1/periods/{period_id}/opening-balances", headers=auth_headers,
        json={"entries": [
            {"account_id": cash, "opening_debit": 240},
            {"account_id": capital, "opening_credit": 200},
            {"account_id": child, "opening_credit": 40},
        ]},
    )
    assert opening.status_code == 200, opening.text

    # 4003 contributes a credit of 1,000. The non-numeric child goes from
    # credit 40 to debit 20, while the standard child stays under 实收资本.
    created = await client.post("/api/v1/vouchers", headers=auth_headers, json={
        "period_id": period_id, "date": f"{test_period.year}-{test_period.month:02d}-15",
        "entries": [
            {"account_id": cash, "row_number": 1, "summary": "收款", "debit_amount": 940},
            {"account_id": child, "row_number": 2, "summary": "调整", "debit_amount": 60},
            {"account_id": custom, "row_number": 3, "summary": "新增权益", "credit_amount": 1000},
        ],
    })
    assert created.status_code == 201, created.text
    voucher = f"/api/v1/vouchers/{created.json()['id']}"
    for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
        result = await voucher_action(client, f"{voucher}/{action}", headers=headers)
        assert result.status_code == 200, result.text

    async def report(target):
        response = await client.get(
            "/api/v1/statements/balance-sheet", headers=auth_headers, params={"period_id": target},
        )
        assert response.status_code == 200, response.text
        return response.json()

    before = await report(period_id)
    for side in ("assets", "liabilities_equity"):
        totals = before["totals"][side]
        assert Decimal(totals["opening"]) == 240
        assert Decimal(totals["closing"]) == 1180
    section = next(s for s in before["sections"] if s["label"] == "所有者权益")
    assert section["subtotal"] == before["totals"]["liabilities_equity"]
    lines = {
        item["name"]: (Decimal(item["opening"]), Decimal(item["closing"]))
        for item in section["items"]
    }
    assert lines["其他权益"] == (40, 980)
    assert lines["实收资本"] == (200, 200)
    assert lines["未分配利润"] == (0, 0)

    closed = await client.post(f"/api/v1/periods/{period_id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    retired = await client.put(
        f"/api/v1/accounts/{custom}", headers=auth_headers, json={"is_enabled": False},
    )
    assert retired.status_code == 200, retired.text
    assert await report(period_id) == before
    current = await client.get("/api/v1/periods/current", headers=auth_headers)
    assert current.status_code == 200, current.text
    following = await report(current.json()["id"])
    for side in ("assets", "liabilities_equity"):
        assert Decimal(following["totals"][side]["opening"]) == 1180
    carried = next(
        item for section in following["sections"] for item in section["items"]
        if item["name"] == "其他权益"
    )
    assert Decimal(carried["opening"]) == Decimal(carried["closing"]) == 980

    exported = await client.post("/api/v1/statements/export", headers=auth_headers, json={
        "type": "balance_sheet", "period_id": period_id, "format": "excel",
    })
    assert exported.status_code == 200, exported.text
    sheet = load_workbook(BytesIO(exported.content), data_only=True).active
    rows = {r[0].strip(): r[1:3] for r in sheet.values if isinstance(r[0], str)}
    assert rows["其他权益"] == ("980.00", "40.00")
    assert rows["实收资本"] == ("200.00", "200.00")
    for title in ("所有者权益合计", "资产总计", "负债及所有者权益总计"):
        assert rows[title] == ("1,180.00", "240.00")


async def test_unmapped_legacy_balance_is_reported_instead_of_silently_omitted(
    client, auth_headers, async_session, test_period,
):
    # The API enforces five account types. Old or externally migrated charts may not.
    unknown = Account(code="X09", name="旧科目", level=1, type="legacy", dc_type="C")
    async_session.add(AccountBalance(
        account=unknown, period_id=test_period.id, opening_credit=50, current_debit=50,
    ))
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    report = await client.get("/api/v1/statements/balance-sheet", headers=auth_headers, params=params)
    export = await client.post("/api/v1/statements/export", headers=auth_headers, json={
        **params, "type": "balance_sheet", "format": "excel",
    })
    for response in (report, export):
        assert response.status_code == 409, response.text[:200]
        assert "X09" in response.text
