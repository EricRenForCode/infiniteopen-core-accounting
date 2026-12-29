"""Voucher list, workbook, and print view share the same real voucher data."""

from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from app.core.security import create_access_token
from app.models.auxiliary import Department
from app.services.voucher_export import XLSX, _cell

BASE = "/api/v1/vouchers"


async def _create(client, headers, period, accounts, summary, *, day=15, submit=False, dept=None):
    cash, expense, _ = accounts
    debit = {"row_number": 1, "account_id": str(expense.id), "summary": summary, "debit_amount": "1200.05"}
    if dept:
        debit["auxiliaries"] = [{"aux_type": "部门", "department_id": str(dept.id)}]
    response = await client.post(BASE, headers=headers, json={
        "date": f"2026-06-{day:02d}", "period_id": str(period.id), "attachments": 3,
        "submit_for_review": submit,
        "entries": [
            debit,
            {"row_number": 2, "account_id": str(cash.id), "summary": "支付", "credit_amount": "1200.05"},
        ],
    })
    assert response.status_code == 201, response.text
    return response.json()


async def test_workbook_exports_all_matching_vouchers_in_list_order_with_full_entries(
    client, async_session, test_period, test_accounts, auth_headers,
):
    async def create(summary, **options):
        return await _create(client, auth_headers, test_period, test_accounts, summary, **options)

    test_accounts[1].name = "=2+2"
    await async_session.commit()
    first = await create('=HYPERLINK("100%_差旅")')
    second = await create("100%_差旅")
    await create("100%_差旅", day=14)
    await create("100%_差旅", submit=True)
    await create("100元差旅")
    removed = await create("100%_差旅")
    deleted = await client.delete(f"{BASE}/{removed['id']}", headers=auth_headers)
    assert deleted.is_success, deleted.text
    params = {
        "period_id": str(test_period.id), "status": "draft", "date_from": "2026-06-15",
        "date_to": "2026-06-15", "keyword": "100%_差旅", "sort": "voucher_no", "order": "desc",
        "page_size": 1,
    }
    listed = (await client.get(BASE, params=params, headers=auth_headers)).json()
    assert listed["total"] == 2 and listed["items"][0]["id"] == second["id"]
    result = await client.get(BASE + "/export", params=params, headers=auth_headers)
    assert result.status_code == 200, result.text[:200]
    assert result.headers["content-type"] == XLSX and ".xlsx" in result.headers["content-disposition"]
    sheet = load_workbook(BytesIO(result.content)).active
    assert sheet["G1"].value == "借方金额" and sheet["H1"].value == "贷方金额"
    assert [cell.value for cell in sheet["A"][1:]] == [second["voucher_no"]] * 2 + [first["voucher_no"]] * 2
    assert sheet["B2"].value.date() == date(2026, 6, 15) and sheet["B2"].number_format == "yyyy-mm-dd"
    assert sheet["C2"].value == "草稿" and sheet["D2"].value == "6602"
    assert sheet["E2"].value == "=2+2" and sheet["E2"].data_type == "s"
    assert sheet["F4"].value == first["entries"][0]["summary"] and sheet["F4"].data_type == "s"
    assert sheet["F5"].value == "支付"
    assert sheet["G2"].value == sheet["H3"].value == 1200.05
    assert sheet["G2"].number_format == "#,##0.00" and sheet["G2"].data_type == "n"
    for extra in ({"period_id": str(uuid4())}, {"keyword": "不存在"}, {"reversed_voucher_id": str(uuid4())}):
        empty = await client.get(BASE + "/export", params=extra, headers=auth_headers)
        assert load_workbook(BytesIO(empty.content)).active.max_row == 1
    assert (await client.get(f"{BASE}/{removed['id']}/print", headers=auth_headers)).status_code == 404
    assert (await client.get(BASE + "/export?format=pdf", headers=auth_headers)).status_code == 422


async def test_print_and_export_show_reviewed_auxiliaries_signatures_and_amounts(
    client, async_session, test_period, test_accounts, auth_headers, auth_headers_user2,
):
    test_accounts[1].aux_types = ["部门"]
    dept = Department(code="001", name="市场部")
    async_session.add(dept)
    await async_session.commit()
    # Migration 002 sets defaults on PostgreSQL. The API upserts on both engines.
    settings = await client.put("/api/v1/admin/params", headers=auth_headers, json={
        "params": {"company_name": "甲公司", "base_currency": "USD"},
    })
    assert settings.status_code == 200, settings.text
    created = await _create(client, auth_headers, test_period, test_accounts, "推广", submit=True, dept=dept)
    url = f"{BASE}/{created['id']}"
    audit = await client.post(url + "/audit", headers={
        **auth_headers_user2, "If-Match": f'"{created["review_version"]}"',
    })
    assert audit.status_code == 200, audit.text
    result = await client.get(url + "/print", headers=auth_headers)
    assert result.status_code == 200, result.text
    print_data = result.json()
    assert print_data["company_name"] == "甲公司" and print_data["currency"] == "USD"
    assert print_data["review_version"] == audit.json()["review_version"]
    assert print_data["status"] == "audited" and print_data["attachments"] == 3
    assert print_data["entries"][0]["auxiliaries"][0]["department"]["name"] == "市场部"
    assert Decimal(print_data["total_debit"]) == Decimal(print_data["total_credit"]) == Decimal("1200.05")
    result = await client.get(BASE + "/export", headers=auth_headers, params={"keyword": created["voucher_no"]})
    sheet = load_workbook(BytesIO(result.content)).active
    assert sheet["C2"].value == "已审核" and "001 市场部" in sheet["J2"].value
    assert sheet["N2"].value == print_data["creator_name"] == "Test User"
    assert sheet["O2"].value == print_data["auditor_name"] == "Test User 2"


async def test_print_and_export_require_export_permission(client, test_user, draft_voucher):
    token = create_access_token(
        user_id=str(test_user.id), username=test_user.username, role="finance_staff", permissions=["report:read"],
    )
    headers = {"Authorization": "Bearer " + token}
    for url in (BASE + "/export", f"{BASE}/{draft_voucher.id}/print"):
        assert (await client.get(url)).status_code in (401, 403)
        assert (await client.get(url, headers=headers)).status_code == 403


def test_large_amounts_retain_every_cent_as_text():
    from openpyxl import Workbook

    cell = _cell(Workbook().active, Decimal("1234567890123456.78"), 7)
    assert cell.data_type == "s" and cell.value == "1234567890123456.78"
