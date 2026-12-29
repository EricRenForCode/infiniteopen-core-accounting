"""Check payroll and tax lines through real posting, closing, JSON and Excel."""

from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from app.models.account import Account
from tests.integration.test_p0_06_income_api import _post


async def test_cash_flow_custom_payroll_and_tax_details_in_report_and_excel(
    client, auth_headers, auth_headers_user2, async_session, test_cash_account, test_period,
):
    def account(code, name, parent=None, kind="liability"):
        return Account(code=code, name=name, type=kind, dc_type="C",
                       level=parent.level + 1 if parent else 1, parent=parent)

    wages = account("2211", "应付职工薪酬")
    salary = account("WAGE", "工资", wages)
    benefits = account("BENEFITS", "职工福利", wages)
    insurance = account("LOCAL", "社会保险", benefits)
    taxes = account("2221", "应交税费")
    vat = account("222101", "增值税", taxes)
    detail = account("VAT", "增值税明细", vat)
    income = account("6001", "主营业务收入", kind="revenue")
    async_session.add_all([salary, insurance, detail, income])
    await async_session.commit()

    async def post(*lines):
        await _post(client, auth_headers, auth_headers_user2, test_period, lines)

    cash = test_cash_account
    await post((salary, 1800), (insurance, 200), (detail, 100), (cash, -2100))
    await post((cash, 113), (income, -100), (detail, -13))
    await post((cash, 7), (detail, -7))
    params = {"period_id": str(test_period.id)}
    expected = {
        "支付给职工以及为职工支付的现金": -2000,
        "支付的各项税费": -100,
        "收到的税费返还": 7,
        "销售商品、提供劳务收到的现金": 113,
        "购买商品、接受劳务支付的现金": 0,
    }

    async def statement():
        response = await client.get("/api/v1/statements/cash-flow", headers=auth_headers, params=params)
        assert response.status_code == 200, response.text
        data = response.json()
        items = {i["name"]: Decimal(i["closing"]) for i in data["sections"][0]["items"]}
        assert items == expected
        for key in ("operating", "net_increase"):
            assert Decimal(data["totals"][key]["closing"]) == sum(expected.values())
        return data

    before = await statement()
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    insurance.name, wages.is_enabled = "更名", False
    await async_session.commit()
    assert await statement() == before
    export = await client.post("/api/v1/statements/export", headers=auth_headers, json={
        **params, "type": "cash_flow", "format": "excel",
    })
    assert export.status_code == 200
    worksheet = load_workbook(BytesIO(export.content), data_only=True).active
    rows = {str(row[0]).strip(): Decimal(str(row[1]).replace(",", ""))
            for row in worksheet.values if str(row[0]).strip() in {*expected, "现金及现金等价物净增加额"}}
    assert {name: rows[name] for name in expected} == expected
    assert rows["现金及现金等价物净增加额"] == sum(expected.values())
