"""Keep the reviewed signatures, accounts and quantity units through closed periods."""

from io import BytesIO

import pytest
from alembic import command
from openpyxl import load_workbook
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.api.v1 import vouchers
from app.models.account import Account
from app.models.period import AccountBalance
from app.models.system_param import SystemParam
from app.models.voucher import Voucher
from tests.integration.test_p0_06_income_api import _audit_and_post, _carry, _post, accounts
from tests.integration.test_p0_10_migrations import _migrate
from tests.integration.test_p1_05_inventory_api import _ledger
from tests.review import review_headers, voucher_action
from tests.unit.test_p0_03_openings import _entries, _save

BASE = "/api/v1/vouchers"


@pytest.mark.parametrize("during_validation", [False, True])
async def test_old_account_preview_cannot_approve_renamed_account(
    client, auth_headers, auth_headers_user2, draft_voucher, monkeypatch, during_validation,
):
    url = f"{BASE}/{draft_voucher.id}"
    account_id = draft_voucher.entries[0].account_id
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    preview = await review_headers(client, url, auth_headers_user2)
    if during_validation:
        validate = vouchers.validate_voucher

        async def rename_before_lock(db, *args, **kwargs):
            # Simulate a committed update between the initial read and the account lock.
            await db.execute(update(Account).where(Account.id == account_id)
                             .values(name="更正科目").execution_options(synchronize_session=False))
            await validate(db, *args, **kwargs)

        monkeypatch.setattr(vouchers, "validate_voucher", rename_before_lock)
    else:
        result = await client.put(f"/api/v1/accounts/{account_id}", headers=auth_headers,
                                  json={"name": "更正科目"})
        assert result.status_code == 200, result.text
    stale = await client.post(url + "/audit", headers=preview)
    assert stale.status_code == 412, stale.text
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "submitted"
    if not during_validation:
        approved = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
        assert approved.status_code == 200
        assert approved.json()["entries"][0]["account"]["name"] == "更正科目"


async def test_signature_names_are_the_ones_used_to_submit_and_approve(
    client, auth_headers, auth_headers_user2, draft_voucher, test_user, test_user2, async_session,
):
    url = f"{BASE}/{draft_voucher.id}"
    submitted = await client.post(url + "/submit", headers=auth_headers)
    assert submitted.status_code == 200
    original = submitted.json()["creator_name"]
    test_user.display_name = "制单新姓名"
    await async_session.commit()
    preview = await client.get(url, headers=auth_headers_user2)
    assert preview.json()["creator_name"] == original
    approved = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
    assert approved.status_code == 200, approved.text
    account_id = draft_voucher.entries[0].account_id
    edit = f"/api/v1/accounts/{account_id}"
    assert (await client.put(edit, headers=auth_headers, json={"name": "新名称"})).status_code == 409
    test_user2.display_name = "审核新姓名"
    await async_session.commit()
    posted = await voucher_action(client, url + "/post", headers=auth_headers)
    assert posted.status_code == 200, posted.text
    closed = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers)
    assert closed.status_code == 200
    for data in ({"name": "其他用途"}, {"aux_types": ["单位"]}, {"is_quantity": True}):
        assert (await client.put(edit, headers=auth_headers, json=data)).status_code == 409
    assert (await client.put(edit, headers=auth_headers, json={"is_enabled": False})).status_code == 200
    # Even an out-of-band rename must not change a voucher's archived labels.
    await async_session.execute(update(Account).where(Account.id == account_id).values(name="历史外改名"))
    await async_session.commit()
    printed = (await client.get(url + "/print", headers=auth_headers)).json()
    listing = (await client.get(BASE, headers=auth_headers)).json()["items"][0]
    sheet = load_workbook(BytesIO((await client.get(BASE + "/export", headers=auth_headers)).content)).active
    for item in (approved.json(), posted.json(), printed, listing):
        assert item["creator_name"] == sheet["N2"].value == "Test User"
        assert item["auditor_name"] == sheet["O2"].value == "Test User 2"
        assert item["entries"][0]["account"]["name"] == sheet["E2"].value == "管理费用-差旅费"


async def test_out_of_band_rename_between_audit_and_post_cannot_write_new_balance(
    client, auth_headers, auth_headers_user2, async_session, draft_voucher,
):
    url = f"{BASE}/{draft_voucher.id}"
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    assert (await voucher_action(client, url + "/audit", headers=auth_headers_user2)).status_code == 200
    preview = await review_headers(client, url, auth_headers)
    draft_voucher.entries[0].account.name = "历史外改名"
    await async_session.commit()
    stale = await client.post(url + "/post", headers=preview)
    assert stale.status_code == 412
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "audited"
    assert await async_session.scalar(select(AccountBalance)) is None


@pytest.mark.parametrize("action", ["audit", "post"])
async def test_legacy_labels_must_still_match_preview(
    client, auth_headers, auth_headers_user2, async_session, draft_voucher, test_user, test_user2, action,
):
    # Old/imported rows without a snapshot still include the displayed names in If-Match.
    url = f"{BASE}/{draft_voucher.id}"
    if action == "audit":
        draft_voucher.status = "submitted"
        signer = test_user
    else:
        draft_voucher.status = "audited"
        draft_voucher.auditor_id = test_user2.id
        signer = test_user2
    await async_session.commit()
    preview = await review_headers(client, url, auth_headers_user2)
    signer.display_name = "变更姓名"
    await async_session.commit()
    stale = await client.post(f"{url}/{action}", headers=preview)
    assert stale.status_code == 412
    assert await async_session.scalar(select(AccountBalance)) is None


async def test_unaudit_and_resubmission_take_new_signatures_and_account(
    client, auth_headers, auth_headers_user2, async_session, draft_voucher, test_user, test_user2,
):
    url = f"{BASE}/{draft_voucher.id}"
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    assert (await voucher_action(client, url + "/audit", headers=auth_headers_user2)).status_code == 200
    undone = await client.post(url + "/unaudit", headers=auth_headers_user2)
    assert undone.status_code == 200 and undone.json()["auditor_name"] is None
    test_user.display_name = "制单甲"
    test_user2.display_name = "审核乙"
    await async_session.commit()
    result = await client.put(f"/api/v1/accounts/{draft_voucher.entries[0].account_id}",
                              headers=auth_headers, json={"name": "更正科目"})
    assert result.status_code == 200
    sent = await client.put(url, headers=auth_headers, json={"submit_for_review": True})
    assert sent.status_code == 200
    approved = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
    assert approved.status_code == 200
    row = approved.json()
    assert (row["creator_name"], row["auditor_name"]) == ("制单甲", "审核乙")
    assert row["entries"][0]["account"]["name"] == "更正科目"


async def test_unit_preview_and_closed_inventory_cannot_be_reinterpreted(
    client, auth_headers, auth_headers_user2, test_quantity_account, test_accounts, test_period,
):
    stock = test_quantity_account
    path = f"/api/v1/accounts/{stock.id}"
    created = await client.post(BASE, headers=auth_headers, json={
        "period_id": str(test_period.id), "date": "2026-06-15", "submit_for_review": True,
        "entries": [
            dict(row_number=1, summary="采购", account_id=str(stock.id), debit_amount=100, quantity=10, price=10),
            dict(row_number=2, summary="应付", account_id=str(test_accounts[2].id), credit_amount=100),
        ],
    })
    assert created.status_code == 201
    url = f"{BASE}/{created.json()['id']}"
    preview = await review_headers(client, url, auth_headers_user2)
    assert (await client.put(path, headers=auth_headers, json={"quantity_unit": "千克"})).status_code == 200
    assert (await client.post(url + "/audit", headers=preview)).status_code == 412
    assert (await voucher_action(client, url + "/audit", headers=auth_headers_user2)).status_code == 200
    assert (await voucher_action(client, url + "/post", headers=auth_headers)).status_code == 200
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200
    for data in ({"quantity_unit": "吨"}, {"quantity_unit": None}, {"is_quantity": False}):
        assert (await client.put(path, headers=auth_headers, json=data)).status_code == 409
    ledger = await _ledger(client, auth_headers, test_period, stock)
    assert ledger["unit"] == "千克" and ledger["closing_quantity"] == "10.0000"
    printed = (await client.get(url + "/print", headers=auth_headers)).json()
    assert printed["entries"][0]["account"]["quantity_unit"] == "千克"
    sheet = load_workbook(BytesIO((await client.get(BASE + "/export", headers=auth_headers)).content)).active
    assert sheet["Q1"].value == "计量单位" and sheet["Q2"].value == "千克"


async def test_opening_without_lots_blocks_new_dimensions_until_cleared(
    client, auth_headers, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    await _save(client, auth_headers, test_period.id, _entries(cash, payable))
    path = f"/api/v1/accounts/{payable.id}"
    change = {"aux_types": ["单位"]}
    assert (await client.put(path, headers=auth_headers, json=change)).status_code == 409
    await _save(client, auth_headers, test_period.id, [])
    assert (await client.put(path, headers=auth_headers, json=change)).status_code == 200


async def test_existing_receivable_cannot_gain_required_auxiliaries_and_can_be_reversed(
    client, auth_headers, auth_headers_user2, test_period, test_accounts, async_session,
):
    ar = Account(code="1122", name="应收账款", level=1, type="asset", dc_type="D")
    async_session.add(ar)
    await async_session.commit()
    await _post(client, auth_headers, auth_headers_user2, test_period, [(ar, 100), (test_accounts[2], -100)])
    original, = (await client.get(BASE, headers=auth_headers)).json()["items"]
    path = f"/api/v1/accounts/{ar.id}"
    assert (await client.put(path, headers=auth_headers, json={"aux_types": ["单位"]})).status_code == 409
    unchanged = await client.put(path, headers=auth_headers, json={"aux_types": [], "name": ar.name})
    assert unchanged.status_code == 200 and unchanged.json()["aux_types"] == []
    url = f"{BASE}/{original['id']}"
    reversal = await client.post(url + "/reverse", headers=auth_headers)
    assert reversal.status_code == 201, reversal.text
    await _audit_and_post(client, auth_headers, auth_headers_user2, reversal.json()["id"])
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "reversed"
    assert (await client.put(path, headers=auth_headers, json={"aux_types": ["单位"]})).status_code == 409
    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert len(balances) == 2 and all(b.net_debit == 0 for b in balances)


async def _set_header(client, headers, company, currency):
    result = await client.put("/api/v1/admin/params", headers=headers, json={
        "params": {"company_name": company, "base_currency": currency},
    })
    assert result.status_code == 200, result.text


async def _printed_header(client, headers, url):
    result = await client.get(url + "/print", headers=headers)
    assert result.status_code == 200, result.text
    data = result.json()
    return data["company_name"], data["currency"]


async def test_print_header_survives_rename_and_close_but_resubmission_captures_new_header(
    client, auth_headers, auth_headers_user2, draft_voucher,
):
    url = f"{BASE}/{draft_voucher.id}"
    await _set_header(client, auth_headers, "", "")
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    preview = await review_headers(client, url, auth_headers_user2)
    await _set_header(client, auth_headers, "甲公司", "USD")
    assert await _printed_header(client, auth_headers, url) == (None, "CNY")
    assert (await client.post(url + "/audit", headers=preview)).status_code == 200
    assert await _printed_header(client, auth_headers, url) == (None, "CNY")
    assert (await client.post(url + "/unaudit", headers=auth_headers_user2)).status_code == 200
    assert await _printed_header(client, auth_headers, url) == ("甲公司", "USD")
    edited = await client.put(url, headers=auth_headers, json={"submit_for_review": True})
    assert edited.status_code == 200, edited.text
    assert (await client.post(url + "/audit", headers=preview)).status_code == 412
    assert (await voucher_action(client, url + "/audit", headers=auth_headers_user2)).status_code == 200
    await _set_header(client, auth_headers, "乙公司", "EUR")
    assert (await voucher_action(client, url + "/post", headers=auth_headers)).status_code == 200
    closed = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers)
    assert closed.status_code == 200
    await _set_header(client, auth_headers, "丙公司", "CNY")
    assert await _printed_header(client, auth_headers, url) == ("甲公司", "USD")


async def test_changed_print_header_invalidates_review_even_if_timestamp_is_unchanged(
    client, auth_headers, auth_headers_user2, draft_voucher, async_session,
):
    url = f"{BASE}/{draft_voucher.id}"
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    preview = await review_headers(client, url, auth_headers_user2)
    await async_session.execute(update(Voucher).where(Voucher.id == draft_voucher.id)
                                .values(currency_snapshot="EUR", updated_at=Voucher.updated_at))
    await async_session.commit()
    assert (await client.post(url + "/audit", headers=preview)).status_code == 412


async def test_automatic_carry_freezes_both_signatures(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts, test_user,
):
    cash, _, revenue, profit = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 20), (revenue, -20)])
    await _set_header(client, auth_headers, "甲公司", "CNY")
    await _carry(client, auth_headers, test_period, [revenue], profit)
    await _set_header(client, auth_headers, "乙公司", "USD")
    test_user.display_name = "新姓名"
    await async_session.commit()
    rows = (await client.get(BASE, headers=auth_headers)).json()["items"]
    carry = next(row for row in rows if row["source"] == "template")
    assert carry["creator_name"] == carry["auditor_name"] == "Test User"
    assert await _printed_header(client, auth_headers, f"{BASE}/{carry['id']}") == ("甲公司", "CNY")


async def test_017_freezes_names_and_units_visible_at_upgrade(
    engine, async_session, posted_voucher, test_user, test_user2,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL snapshot migration")
    await async_session.commit()
    async with engine.begin() as conn:
        await conn.run_sync(_migrate, command.downgrade, "016")
        await conn.execute(update(Account).where(Account.id == posted_voucher.entries[0].account_id)
                           .values(quantity_unit="件"))
        await conn.execute(update(SystemParam).where(SystemParam.key == "company_name").values(value="升级前单位"))
        await conn.execute(update(SystemParam).where(SystemParam.key == "base_currency").values(value="USD"))
        await conn.run_sync(_migrate, command.upgrade, "head")
    stored = await async_session.scalar(
        select(Voucher).where(Voucher.id == posted_voucher.id).execution_options(populate_existing=True)
    )
    assert stored.company_name_snapshot == "升级前单位" and stored.currency_snapshot == "USD"
    assert stored.creator_name_snapshot == test_user.display_name
    assert stored.auditor_name_snapshot == test_user2.display_name
    await async_session.refresh(stored, ["entries"])
    assert stored.entries[0].account_name_snapshot == "管理费用-差旅费"
    assert stored.entries[0].quantity_unit_snapshot == "件"
    await async_session.commit()
    with pytest.raises(DBAPIError, match="Cannot downgrade 017"):
        async with engine.begin() as conn:
            await conn.run_sync(_migrate, command.downgrade, "016")
