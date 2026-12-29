"""A legacy subledger must reconcile from cutover through receipt, carry and close."""

from decimal import Decimal as D
from uuid import uuid4

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session

from app.core.audit import install_audit_listeners
from app.core.security import create_access_token
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.auxiliary import Counterparty, Department, Individual, Project
from app.models.period import AccountBalance, CarryTemplate, OpeningDetail
from tests.integration.test_p0_06_income_api import _close, _post
from tests.integration.test_p1_05_inventory_api import _ledger as _inventory, _state
from tests.unit.test_p0_03_openings import _entries, _openings, _save, _snapshot


@pytest.fixture
async def customers(async_session):
    ar = Account(code="1122", name="应收账款", level=1, type="asset", dc_type="D", aux_types=["单位"])
    a = Counterparty(code="A", name="客户甲")
    b = Counterparty(code="B", name="客户乙")
    async_session.add_all([ar, a, b])
    await async_session.commit()
    return ar, a, b


def _lot(customer, amount=100, original="2025-01-15", **extra):
    return {
        "original_date": original, "auxiliaries": {"单位": str(customer.id)},
        "opening_debit": max(amount, 0), "opening_credit": max(-amount, 0), **extra,
    }


def _archive(customer):
    return f"/api/v1/auxiliaries/counterparties/{customer.id}"


async def _get(client, headers, path, **params):
    response = await client.get(path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _row(view, account):
    return next(r for r in view["rows"] if r["account_id"] == str(account.id))


async def test_receipt_clears_opening_by_customer_without_double_counting_or_losing_age(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts, customers,
):
    cash, _, payable = test_accounts
    ar, a, b = customers
    entries = _entries(ar, payable, "140")
    entries[0]["details"] = [_lot(a, 60), _lot(a, 40, "2026-05-25"), _lot(b, 40)]
    view = await _save(client, auth_headers, test_period.id, entries)
    assert _row(view, ar)["aux_types"] == ["单位"]
    assert len(_row(view, ar)["details"]) == 3

    async def aging(day):
        return await _get(client, auth_headers, f"{_archive(a)}/aging", as_of_date=day)

    async def ledger(customer, period):
        return await _get(client, auth_headers, f"{_archive(customer)}/ledger",
                          account_id=str(ar.id), period_id=str(period.id))

    assert D((await aging("2026-05-31"))["total_amount"]) == 0
    first = await aging("2026-06-01")
    assert first["total_count"] == 0 and not first["opening_warning"]
    assert [D(row["amount"]) for row in first["buckets"]] == [40, 0, 0, 0, 60]
    ref = {"auxiliaries": [{"aux_type": "单位", "counterparty_id": str(a.id)}]}
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 70), (ar, -70, ref)])
    assert [D(row["amount"]) for row in (await aging("2026-06-15"))["buckets"]] == [30, 0, 0, 0, 0]
    await _post(client, auth_headers, auth_headers_user2, test_period, [(cash, 30), (ar, -30, ref)])
    june = await ledger(a, test_period)
    assert D(june["opening_balance"]) == D(june["total_credit"]) == 100
    assert D(june["closing_balance"]) == D(june["accounts"][0]["closing_balance"]) == 0
    assert [D(row["balance"]) for row in june["rows"]] == [30, 0]
    assert D((await aging("2026-06-30"))["total_amount"]) == 0
    assert D((await ledger(b, test_period))["closing_balance"]) == 40
    assert (await _snapshot(async_session, test_period.id))[ar.id] == (140, 0, 100, 40)
    await async_session.commit()
    rejected = await client.put(_openings(test_period.id), headers=auth_headers, json={
        "entries": [], "confirm_clear_details": True,
    })
    assert rejected.status_code == 409
    july = await _close(client, auth_headers, async_session, test_period)
    assert D((await ledger(a, july))["opening_balance"]) == 0
    assert D((await ledger(b, july))["opening_balance"]) == 40
    carried = _row(await _get(client, auth_headers, _openings(july.id)), ar)
    assert not carried["details"] and not carried["opening_warning"]
    assert D(carried["opening_debit"]) == 40
    assert D((await aging("2026-07-30"))["total_amount"]) == 0


async def test_net_zero_lots_are_real_references_and_only_clear_after_confirmation(
    client, auth_headers, async_session, test_period, customers,
):
    install_audit_listeners()
    ar, a, b = customers
    entries = [{"account_id": str(ar.id), "opening_debit": 0, "opening_credit": 0,
                "details": [_lot(a), _lot(b, -100)]}]
    url = _openings(test_period.id)
    saved = await _save(client, auth_headers, test_period.id, entries)
    assert not D(saved["total_debit"]) and len(_row(saved, ar)["details"]) == 2
    params = {"period_id": str(test_period.id)}
    earlier = {"year": 2026, "month": 5}
    assert (await client.post("/api/v1/periods", headers=auth_headers, json=earlier)).status_code == 409
    assert (await client.delete(_archive(a), headers=auth_headers)).status_code == 409
    account_url = f"/api/v1/accounts/{ar.id}"
    assert (await client.delete(account_url, headers=auth_headers)).status_code == 409
    assert (await client.put(account_url, headers=auth_headers, json={"aux_types": []})).status_code == 409
    child = await client.post("/api/v1/accounts", headers=auth_headers, json={
        "code": "112201", "name": "子科目", "parent_id": str(ar.id), "level": 2, "type": "asset", "dc_type": "D",
    })
    assert child.status_code == 409, child.text
    assert (await client.put(url, headers=auth_headers, json={
        "entries": [], "opening_version": saved["opening_version"],
    })).status_code == 409
    assert (await client.put(url, headers=auth_headers, json={
        "entries": [], "confirm_clear_details": "1",
    })).status_code == 422
    assert D((await _get(client, auth_headers, f"{_archive(b)}/ledger", **params))["opening_balance"]) == -100
    disabled = await client.put(_archive(b), headers=auth_headers, json={"is_enabled": False})
    assert disabled.status_code == 200
    historical = await _get(client, auth_headers, url)
    assert _row(historical, ar)["auxiliary_labels"][str(b.id)] == "B - 客户乙（已停用）"
    assert D((await _get(client, auth_headers, f"{_archive(b)}/ledger", **params))["closing_balance"]) == -100
    token = historical["opening_version"]
    assert (await client.put(url, headers=auth_headers, json={
        "entries": entries, "opening_version": token,
    })).status_code == 400
    cleared = await client.put(url, headers=auth_headers, json={
        "entries": [], "confirm_clear_details": True, "opening_version": token,
    })
    assert cleared.status_code == 200, cleared.text
    assert not _row(cleared.json(), ar)["details"]
    assert D((await _get(client, auth_headers, f"{_archive(a)}/ledger", **params))["closing_balance"]) == 0
    actions = list(await async_session.scalars(select(AuditLog).where(
        AuditLog.resource_type == "opening_details",
    ).order_by(AuditLog.id)))
    assert [log.action for log in actions] == ["INSERT", "INSERT", "DELETE", "DELETE"]
    assert all(log.user_id is not None for log in actions)
    assert {log.old_values["counterparty_id"]: D(log.old_values["amount"]) for log in actions[2:]} == {
        str(a.id): 100, str(b.id): -100,
    }


async def test_invalid_lots_or_mismatch_after_flush_roll_back_full_replacement(
    client, auth_headers, async_session, test_period, test_accounts, customers, test_quantity_account,
):
    cash, _, payable = test_accounts
    ar, a, b = customers
    stock = test_quantity_account
    entries = _entries(ar, payable)
    entries[0]["details"] = [_lot(a)]
    url = _openings(test_period.id)
    original = await _save(client, auth_headers, test_period.id, entries)
    version = original["opening_version"]
    for lot in (
        {}, _lot(b, 99), _lot(b, 100, None), _lot(b, 100, "2026-06-01"), _lot(b, 100, quantity=1),
        _lot(b, 110, opening_credit=10), _lot(b, auxiliaries={"部门": str(a.id)}),
        _lot(b, auxiliaries={"单位": str(uuid4())}), _lot(b, auxiliaries={}),
        _lot(b, auxiliaries={"单位": str(b.id), "项目": str(a.id)}),
    ):
        entries[0]["details"] = [lot]
        result = await client.put(url, headers=auth_headers, json={"entries": entries, "opening_version": version})
        assert result.status_code == 400, result.text
    for debit, extra, expected in (
        (cash, {}, 400), (stock, {}, 400), (stock, {"quantity": "1.00001"}, 422),
        (stock, {"quantity": "0"}, 422), (stock, {"quantity": "1", "original_date": "2026-06-02"}, 400),
    ):
        invalid = _entries(debit, payable)
        invalid[0]["details"] = [{"opening_debit": 100, **extra}]
        result = await client.put(url, headers=auth_headers, json={
            "entries": invalid, "confirm_clear_details": True, "opening_version": version,
        })
        assert result.status_code == expected, result.text

    def change_stored_archive(session, context):
        session.connection().execute(update(OpeningDetail).where(
            OpeningDetail.period_id == test_period.id,
        ).values(counterparty_id=a.id))

    entries = _entries(ar, payable, "200")
    entries[0]["details"] = [_lot(b, 200)]
    event.listen(Session, "after_flush_postexec", change_stored_archive)
    try:
        result = await client.put(url, headers=auth_headers, json={"entries": entries, "opening_version": version})
    finally:
        event.remove(Session, "after_flush_postexec", change_stored_archive)
    assert result.status_code == 409 and "保存后核对失败" in result.text
    assert (await _get(client, auth_headers, url))["rows"] == original["rows"]
    response = await client.put(url, headers=auth_headers, json={"entries": entries, "opening_version": version})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert _row(updated, ar)["details"][0]["auxiliaries"] == {"单位": str(b.id)}
    assert D((await _get(client, auth_headers, f"{_archive(a)}/aging", as_of_date="2026-06-01"))["total_amount"]) == 0


async def test_stale_or_unversioned_full_save_cannot_undo_a_customer_change(
    client, auth_headers, auth_headers_user2, test_period, test_accounts, customers,
):
    ar, a, b = customers
    url = _openings(test_period.id)
    entries = _entries(ar, test_accounts[2])
    entries[0]["details"] = [_lot(a)]
    initial = await _save(client, auth_headers, test_period.id, entries)
    version = initial["opening_version"]
    assert version == (await _get(client, auth_headers_user2, url))["opening_version"]
    entries[0]["details"] = [_lot(b)]
    replacement = await client.put(url, headers=auth_headers, json={"entries": entries, "opening_version": version})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["opening_version"] != version
    entries[0]["details"] = [_lot(a)]
    for extra, status in [({"opening_version": version}, 412), ({}, 428)]:
        result = await client.put(url, headers=auth_headers_user2, json={"entries": entries, **extra})
        assert result.status_code == status, result.text
    assert (await _get(client, auth_headers, url))["rows"] == replacement.json()["rows"]


async def test_inventory_opening_plus_movement_rolls_forward_once_and_can_be_carried(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
    customers, test_quantity_account,
):
    _, expense, payable = test_accounts
    _, a, b = customers
    stock = test_quantity_account
    stock.aux_types = ["单位"]
    stock.quantity_unit = "千克"
    template = CarryTemplate(name="结转成本", rules={
        "from_accounts": [str(stock.id)], "to_account": str(expense.id),
    })
    async_session.add(template)
    await async_session.commit()
    entries = _entries(stock, payable, "1200")
    entries[0]["details"] = [_lot(a, 1000, quantity=10), _lot(b, 200, quantity=2)]
    stored = await _save(client, auth_headers, test_period.id, entries)
    assert _row(stored, stock)["quantity_unit"] == "千克"
    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (payable, 300), (stock, -300, {"quantity": 3, "price": 100, "auxiliaries": [
            {"aux_type": "单位", "counterparty_id": str(a.id)},
        ]}),
    ])
    june = await _inventory(client, auth_headers, test_period, stock)
    assert _state(june) == (12, 1200, 9, 900) and not june["quantity_warning"]
    july = await _close(client, auth_headers, async_session, test_period)
    quiet = await _inventory(client, auth_headers, july, stock)
    assert _state(quiet) == (9, 900, 9, 900) and not quiet["quantity_warning"]
    august = await _close(client, auth_headers, async_session, july)
    result = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
        "period_id": str(august.id), "template_ids": [str(template.id)],
    })
    assert result.status_code == 200 and result.json()["executed"] == 1, result.text
    assert _state(await _inventory(client, auth_headers, august, stock)) == (9, 900, 0, 0)
    for customer, due in ((a, 700), (b, 200)):
        ledger = await _get(client, auth_headers, f"{_archive(customer)}/ledger", period_id=str(august.id))
        assert D(ledger["opening_balance"]) == due and D(ledger["closing_balance"]) == 0


async def test_legacy_missing_details_are_visible_but_never_guessed(
    client, auth_headers, async_session, test_period, test_accounts, customers, test_quantity_account,
):
    cash, _, _ = test_accounts
    ar, a, _ = customers
    stock = test_quantity_account
    for account, amount in ((ar, 100), (stock, -100)):
        async_session.add(AccountBalance(
            account_id=account.id, period_id=test_period.id, opening_debit=max(amount, 0),
            opening_credit=max(-amount, 0), closing_debit=max(amount, 0), closing_credit=max(-amount, 0),
        ))
    await async_session.commit()
    url = _openings(test_period.id)
    existing = await _get(client, auth_headers, url)
    assert _row(existing, ar)["opening_warning"] and _row(existing, stock)["opening_warning"]
    params = {"period_id": str(test_period.id)}
    ledger = await _get(client, auth_headers, f"{_archive(a)}/ledger", **params)
    assert not D(ledger["opening_balance"]) and "1122" in ledger["opening_warning"]
    assert (await _get(client, auth_headers, f"{_archive(a)}/aging", as_of_date="2026-06-30"))["opening_warning"]
    assert not (await _get(client, auth_headers, f"{_archive(a)}/ledger", account_id=str(cash.id), **params))["opening_warning"]
    assert (await _inventory(client, auth_headers, test_period, stock))["quantity_warning"]
    entries = _entries(ar, stock)
    assert (await client.put(url, headers=auth_headers, json={"entries": entries})).status_code == 400
    entries[0]["details"] = [_lot(a)]
    entries[1]["details"] = [{"opening_credit": 100, "quantity": "2.0045"}]
    fixed = await _save(client, auth_headers, test_period.id, entries)
    assert not _row(fixed, ar)["opening_warning"] and not _row(fixed, stock)["opening_warning"]
    qty = await _inventory(client, auth_headers, test_period, stock)
    assert not qty["quantity_warning"] and D(qty["opening_quantity"]) == D("-2.0045")


async def test_all_dimensions_use_enabled_archives_under_existing_permissions(
    client, test_user, async_session, customers, test_period, test_accounts,
):
    ar, a, _ = customers
    _, _, payable = test_accounts
    refs = [("单位", "counterparties", a), ("个人", "individuals", Individual(code="I", name="小王")),
            ("项目", "projects", Project(code="P", name="项目一")), ("部门", "departments", Department(code="D", name="销售"))]
    ar.aux_types = [kind for kind, _, _ in refs]
    async_session.add_all([obj for _, _, obj in refs])
    await async_session.commit()

    def token(*permissions):
        jwt = create_access_token(user_id=str(test_user.id), username=test_user.username, role="staff",
                                  permissions=list(permissions))
        return {"Authorization": "Bearer " + jwt}

    manager = token("account:manage")
    reader = token("report:read", "ledger:read")
    entries = _entries(ar, payable)
    entries[0]["details"] = [_lot(a, auxiliaries={kind: str(obj.id) for kind, _, obj in refs})]
    assert (await client.put(_openings(test_period.id), headers=reader, json={"entries": entries})).status_code == 403
    await _save(client, manager, test_period.id, entries)
    view = await _get(client, reader, _openings(test_period.id))
    assert _row(view, ar)["auxiliary_labels"] == {str(obj.id): f"{obj.code} - {obj.name}" for _, _, obj in refs}
    assert not _row(view, payable)["auxiliary_labels"]
    for _, path, obj in refs:
        base = f"/api/v1/auxiliaries/{path}"
        options = await _get(client, manager, base + "/options")
        assert any(item["id"] == str(obj.id) for item in options["items"])
        assert (await client.get(base, headers=manager)).status_code == 403
        ledger = base + f"/{obj.id}/ledger"
        params = {"period_id": str(test_period.id)}
        assert (await client.get(ledger, headers=manager, params=params)).status_code == 403
        assert D((await _get(client, reader, ledger, **params))["opening_balance"]) == 100


async def test_migration_keeps_legacy_amounts_and_refuses_destructive_downgrade(
    engine, client, auth_headers, async_session, customers, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL migration test")
    from alembic import command
    from sqlalchemy.exc import DBAPIError
    from tests.integration.test_p0_10_migrations import _migrate

    async def migrate(operation, revision):
        async with engine.begin() as connection:
            await connection.run_sync(_migrate, operation, revision)

    ar, customer, _ = customers
    _, _, payable = test_accounts
    await migrate(command.downgrade, "013")
    async_session.add_all([
        AccountBalance(period_id=test_period.id, account_id=ar.id, opening_debit=100, closing_debit=100),
        AccountBalance(period_id=test_period.id, account_id=payable.id, opening_credit=100, closing_credit=100),
    ])
    await async_session.commit()
    await migrate(command.upgrade, "head")
    original = await _get(client, auth_headers, _openings(test_period.id))
    assert _row(original, ar)["opening_warning"] and D(original["total_debit"]) == 100
    entries = _entries(ar, payable)
    entries[0]["details"] = [_lot(customer)]
    saved = await _save(client, auth_headers, test_period.id, entries)
    with pytest.raises(DBAPIError, match="Cannot downgrade 014"):
        await migrate(command.downgrade, "013")
    assert await _get(client, auth_headers, _openings(test_period.id)) == saved
