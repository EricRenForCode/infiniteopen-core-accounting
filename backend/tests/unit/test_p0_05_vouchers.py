"""P0-05: a bad row may never turn a complete voucher into a smaller one."""

from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError

from tests.review import voucher_action
from app.models.account import Account
from app.models.auxiliary import Counterparty, Department, EntryAuxiliary, Individual, Project
from app.models.period import AccountBalance
from app.models.voucher import Voucher, VoucherEntry


URL = "/api/v1/vouchers"
COLUMNS = ("voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount")
DAY = "2026-06-15"


def pair(number, amount="100", day=DAY):
    return [
        [number, day, "6602", "差旅费", amount, None],
        [number, day, "1001", "差旅费", None, amount],
    ]


async def upload(client, headers, period_id, rows, columns=COLUMNS):
    book = Workbook()
    sheet = book.active
    sheet.append(columns)
    for row in rows:
        sheet.append(row)
    buf = BytesIO()
    book.save(buf)
    response = await client.post(
        f"{URL}/import", headers=headers, params={"period_id": str(period_id)},
        files={"file": ("vouchers.xlsx", buf.getvalue())},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_mixed_import_rejects_wrong_month_and_incomplete_vouchers_before_posting(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
):
    result = await upload(client, auth_headers, test_period.id, [
        *pair("wrong", "250", "2026-05-01"),
        *pair("partial"),
        ["partial", DAY, "unknown", "无效借方", 30, None],
        *pair("valid", "12.34", date(2026, 6, 3)),
        ["partial", DAY, "unknown", "无效贷方", None, 30],
        ["broken", "bad-date", "6602", "首行异常", 5, None],
        *pair("broken"),
        ["all-bad", DAY, "unknown", "全错", None, 1],
    ])
    assert (result["imported"], result["skipped"]) == (1, 4)
    assert {(e["voucher_no"], e["row"]) for e in result["errors"]} == {
        ("wrong", 2), ("wrong", 3), ("partial", 6), ("partial", 9),
        ("broken", 10), ("all-bad", 13),
    }
    voucher, = (await async_session.scalars(select(Voucher))).all()
    assert (voucher.voucher_no, voucher.date, voucher.status, voucher.source) == (
        "valid", date(2026, 6, 3), "draft", "import",
    )
    assert await async_session.scalar(select(func.count()).select_from(VoucherEntry)) == 2
    url = f"{URL}/{voucher.id}"
    await async_session.commit()

    for action, headers in (("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)):
        response = await voucher_action(client, f"{url}/{action}", headers=headers)
        assert response.status_code == 200, response.text
    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert len(balances) == 2
    assert sum(b.current_debit for b in balances) == Decimal("12.34")
    assert sum(b.current_credit for b in balances) == Decimal("12.34")


async def test_invalid_amounts_and_dates_never_get_rounded_or_dropped(
    client, auth_headers, async_session, test_period, test_accounts,
):
    rows = []
    for no, amount in (
        ("precision", "1.001"), ("negative", "-5"), ("overflow", "10000000000000000"),
        ("zero", 0), ("nan", "NaN"), ("inf", "Infinity"), ("text", "abc"),
    ):
        rows.extend(pair(no, amount))
    rows.extend([
        ["cent", DAY, "6602", "差一分", 10, 0],
        ["cent", DAY, "1001", "差一分", 0, 9.99],
        ["mixed", DAY, "6602", "不同日期", 10, None],
        ["mixed", "20260616", "1001", "不同日期", None, 10],
        *pair("wrong-year", 10, "2025-06-15"),
        ["both", DAY, "6602", "两边均有值", 50, 50],
        *pair("both"),
        ["blank", DAY, "6602", "   ", 10, None],
        *pair("blank"),
        ["formula", DAY, "1001", "未计算的公式", "=1+2", 10],
        ["formula", DAY, "6602", "未计算的公式", 10, 0],
        ["one-row", DAY, "6602", "单行", 10, None],
        *pair("too-long-number-12345"),
        *pair("ok", "0.01", 20260615),
    ])
    result = await upload(client, auth_headers, test_period.id, rows)
    bad = {r[0] for r in rows} - {"ok"}
    assert result["imported"] == 1 and result["skipped"] == len(bad)
    assert {e["voucher_no"] for e in result["errors"]} == bad
    for error in result["errors"]:
        assert rows[error["row"] - 2][0] == error["voucher_no"]
    assert (await async_session.scalars(select(Voucher.voucher_no))).all() == ["ok"]


async def test_duplicate_and_database_failure_only_roll_back_their_own_groups(
    client, auth_headers, async_session, test_period, draft_voucher,
):
    def reject_entry(_mapper, _connection, entry):
        if entry.summary == "插入失败":
            raise IntegrityError("INSERT", {}, Exception("entry rejected"))

    await async_session.commit()
    event.listen(VoucherEntry, "before_insert", reject_entry)
    try:
        result = await upload(client, auth_headers, test_period.id, [
            *pair("before"),
            *pair(draft_voucher.voucher_no),
            ["failure", DAY, "6602", "插入失败", 3, 0],
            ["failure", DAY, "1001", "付款", 0, 3],
            *pair("after"),
        ])
    finally:
        event.remove(VoucherEntry, "before_insert", reject_entry)
    assert (result["imported"], result["skipped"]) == (2, 2)
    duplicate, failure = result["errors"]
    assert duplicate["voucher_no"] == draft_voucher.voucher_no and duplicate["row"] == 4
    assert "已存在" in duplicate["error"]
    assert failure["voucher_no"] == "failure" and failure["row"] == 6
    assert set(await async_session.scalars(select(Voucher.voucher_no))) == {
        "before", draft_voucher.voucher_no, "after",
    }
    assert await async_session.scalar(select(func.count()).select_from(VoucherEntry)) == 6


async def test_import_requires_enabled_leaf_accounts_and_all_required_archives(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
):
    cash, expense, liability = test_accounts
    liability.is_enabled = False
    expense.aux_types = ["部门", "个人", "单位", "项目"]
    parent = Account(code="6000", name="上级", type="expense", level=1, dc_type="D")
    expense.parent = parent
    department = Department(code="D", name="销售部")
    async_session.add_all([
        parent, department, Department(code="X", name="停用", is_enabled=False),
        Individual(code="I", name="员工"), Counterparty(code="C", name="供应商"),
        Project(code="P", name="项目"),
    ])
    await async_session.commit()
    columns = (*COLUMNS, "department_code", "individual_code", "counterparty_code", "project_code")
    rows = []
    for number, account, refs in (
        ("parent", parent.code, []), ("disabled", liability.code, []),
        ("missing", expense.code, ["D", "I", "C"]),
        ("unknown", expense.code, ["?", "I", "C", "P"]),
        ("inactive", expense.code, ["X", "I", "C", "P"]),
        ("ok", expense.code, ["D", "I", "C", "P"]),
    ):
        rows.append([number, DAY, account, "费用", 10, None, *refs])
        rows.append([number, DAY, cash.code, "付款", None, 10])
    result = await upload(client, auth_headers, test_period.id, rows, columns)
    assert (result["imported"], result["skipped"]) == (1, 5)
    assert {e["voucher_no"] for e in result["errors"]} == {
        "parent", "disabled", "missing", "unknown", "inactive",
    }
    voucher, = (await async_session.scalars(select(Voucher))).all()
    assert voucher.voucher_no == "ok"
    url = f"{URL}/{voucher.id}"
    await async_session.commit()
    submitted = await client.post(f"{url}/submit", headers=auth_headers)
    assert submitted.status_code == 200, submitted.text
    audited = await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)
    assert audited.status_code == 200, audited.text
    refs = audited.json()["entries"][0]["auxiliaries"]
    assert {r["aux_type"] for r in refs} == set(expense.aux_types)

    department.is_enabled = False
    await async_session.commit()
    blocked = await voucher_action(client, f"{url}/post", headers=auth_headers)
    assert blocked.status_code == 409 and "部门" in blocked.json()["error"]["message"]
    assert await async_session.scalar(select(AccountBalance)) is None


@pytest.mark.parametrize("action", ["audit", "post"])
@pytest.mark.parametrize("defect", ["date", "empty", "cent", "disabled", "missing-aux", "wrong-aux"])
async def test_historical_defects_block_both_transitions_without_side_effects(
    client, auth_headers_user2, async_session, draft_voucher, test_user2, action, defect,
):
    voucher = draft_voucher
    voucher.source = "import"
    voucher.status = "submitted"
    if action == "post":
        voucher.status = "audited"
        voucher.auditor_id = test_user2.id
    if defect == "date":
        voucher.date = date(2026, 5, 15)
    elif defect == "empty":
        voucher.entries = []
    elif defect == "cent":
        voucher.entries[0].debit_amount -= Decimal("0.01")
    elif defect == "disabled":
        voucher.entries[0].account.is_enabled = False
    elif defect == "missing-aux":
        voucher.entries[0].account.aux_types = ["部门"]
    elif defect == "wrong-aux":
        voucher.entries[0].auxiliaries = [
            EntryAuxiliary(aux_type="部门", project=Project(code="P", name="项目"))
        ]
    await async_session.commit()

    original = voucher.status, voucher.auditor_id
    response = await voucher_action(client, f"{URL}/{voucher.id}/{action}", headers=auth_headers_user2)
    assert response.status_code == 409, response.text
    await async_session.refresh(voucher)
    assert (voucher.status, voucher.auditor_id) == original
    assert voucher.posted_at is None
    assert await async_session.scalar(select(AccountBalance)) is None


async def test_closed_period_rejects_import_and_draft_edits(
    client, auth_headers, async_session, test_period, draft_voucher,
):
    test_period.status = "closed"
    await async_session.commit()
    for period_id in (test_period.id, uuid4()):
        result = await upload(client, auth_headers, period_id, pair("closed"))
        assert (result["imported"], result["skipped"]) == (0, 1)
        assert result["errors"][0]["voucher_no"] == "closed"
    response = await client.put(f"{URL}/{draft_voucher.id}", headers=auth_headers, json={"attachments": 7})
    assert response.status_code == 409
    assert (await async_session.scalars(select(Voucher.attachments))).all() == [0]


async def test_create_and_edit_validate_complete_draft_and_preserve_optional_fields(
    client, auth_headers, async_session, test_period, test_accounts,
):
    cash, expense, _ = test_accounts
    expense.aux_types = ["部门"]
    first = Department(code="D1", name="部门一")
    second = Department(code="D2", name="部门二")
    async_session.add_all([first, second])
    await async_session.commit()

    debit = {
        "row_number": 1, "account_id": str(expense.id), "summary": "差旅费",
        "debit_amount": "2.50", "quantity": "2", "price": "1.25",
    }
    credit = {
        "row_number": 2, "account_id": str(cash.id), "summary": "付款", "credit_amount": "2.50",
    }
    payload = {"period_id": str(test_period.id), "date": DAY, "entries": [debit, credit]}
    rejected = await client.post(URL, headers=auth_headers, json=payload)
    assert rejected.status_code == 400 and "部门" in rejected.json()["error"]["message"]

    ref = {"aux_type": "部门", "department_id": str(first.id)}
    debit["auxiliaries"] = [ref]
    created = await client.post(URL, headers=auth_headers, json=payload)
    assert created.status_code == 201, created.text
    original = created.json()
    url = f"{URL}/{original['id']}"
    assert original["entries"][0]["auxiliaries"][0]["department"]["id"] == str(first.id)

    for changes in (
        {"date": "2026-07-01"},
        {"entries": []},
        {"entries": [debit]},
        {"entries": [debit, dict(credit, credit_amount="2.49")]},
        {"entries": [debit, dict(credit, row_number=1)]},
        {"entries": [dict(debit, auxiliaries=[]), credit]},
        {"entries": [dict(debit, auxiliaries=[ref, ref]), credit]},
        {"entries": [dict(debit, auxiliaries=[dict(ref, aux_type="项目")]), credit]},
        {"entries": [dict(debit, auxiliaries=[dict(ref, department_id=str(uuid4()))]), credit]},
    ):
        response = await client.put(url, headers=auth_headers, json={"attachments": 7, **changes})
        assert response.status_code == 400, response.text
    unchanged = (await client.get(url, headers=auth_headers)).json()
    assert unchanged["entries"] == original["entries"]
    assert unchanged["attachments"] == 0 and unchanged["date"] == DAY

    partial = await client.put(url, headers=auth_headers, json={"date": "2026-06-16", "attachments": 1})
    assert partial.status_code == 200 and partial.json()["entries"] == original["entries"]
    assert partial.json()["date"] == "2026-06-16"
    debit["auxiliaries"] = [dict(ref, department_id=str(second.id))]
    edited = await client.put(url, headers=auth_headers, json={"entries": [debit, credit]})
    assert edited.status_code == 200, edited.text
    entry = edited.json()["entries"][0]
    assert entry["auxiliaries"][0]["department"]["id"] == str(second.id)
    assert Decimal(entry["quantity"]) == 2 and Decimal(entry["price"]) == Decimal("1.25")
    assert await async_session.scalar(select(func.count()).select_from(VoucherEntry)) == 2
    assert (await async_session.scalars(select(EntryAuxiliary.department_id))).all() == [second.id]
