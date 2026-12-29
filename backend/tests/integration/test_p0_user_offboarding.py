"""A change of access must leave an administrator and a maker for pending work."""

import asyncio

import pytest
from sqlalchemy import func, select, text

from app.core.security import ROLE_PERMISSIONS
from app.models.user import Role, User
from tests.review import voucher_action


USERS = "/api/v1/admin/users"


@pytest.fixture
async def roles(async_session, test_user):
    test_user.role = Role(name="admin", permissions={p: True for p in ROLE_PERMISSIONS["admin"]})
    staff = Role(name="finance_staff", permissions={"voucher:create": True})
    reader = Role(name="read_only", permissions={"ledger:read": True})
    async_session.add_all([staff, reader])
    await async_session.commit()
    return staff, reader


async def test_last_admin_cannot_disable_or_demote_self(
    client, async_session, roles, test_user, auth_headers,
):
    url = f"{USERS}/{test_user.id}"
    staff, _ = roles
    for change in [{"is_enabled": False}, {"role_id": str(staff.id)}]:
        response = await client.put(url, headers=auth_headers, json=change)
        assert response.status_code == 409
        assert "管理员" in response.json()["error"]["message"]
        assert (await client.get(USERS, headers=auth_headers)).status_code == 200
    await async_session.refresh(test_user)
    assert test_user.is_enabled and test_user.role_id != staff.id
    assert (await client.put(url, headers=auth_headers, json={"display_name": "管理员甲"})).status_code == 200


async def test_role_change_returns_new_role_and_requires_a_live_admin(
    client, async_session, roles, test_user, test_user2, auth_headers, auth_headers_user2,
):
    staff, _ = roles
    test_user2.role_id = test_user.role_id
    await async_session.commit()
    change = await client.put(f"{USERS}/{test_user.id}", headers=auth_headers_user2,
                              json={"role_id": str(staff.id)})
    assert change.status_code == 200
    assert change.json()["role_name"] == "finance_staff"
    assert change.json()["role_id"] == str(staff.id)
    # A previously issued token must not authorize another change.
    refused = await client.put(f"{USERS}/{test_user.id}", headers=auth_headers,
                               json={"role_id": str(test_user2.role_id)})
    assert refused.status_code == 401
    assert refused.json()["error"]["code"] == "SESSION_REVOKED"


async def test_disabled_admin_and_delegated_user_do_not_replace_admin(
    client, async_session, roles, test_user, test_user2, auth_headers_user2,
):
    delegate = Role(name="delegate", permissions={"admin:users": True})
    test_user2.role = delegate
    async_session.add(User(username="former", display_name="已停用", password_hash="unused",
                           role_id=test_user.role_id, is_enabled=False))
    await async_session.commit()
    response = await client.delete(f"{USERS}/{test_user.id}", headers=auth_headers_user2)
    assert response.status_code == 409
    await async_session.refresh(test_user)
    assert test_user.is_enabled


@pytest.mark.parametrize("state", ["draft", "submitted", "rejected", "audited"])
async def test_outstanding_vouchers_block_both_disable_paths_and_loss_of_maker_access(
    client, async_session, roles, draft_voucher, test_user, auth_headers_user2, state,
):
    staff, reader = roles
    test_user.role_id = staff.id
    draft_voucher.status = state
    await async_session.commit()
    url = f"{USERS}/{test_user.id}"
    for method, body in [("DELETE", None), ("PUT", {"is_enabled": False}), ("PUT", {"role_id": str(reader.id)})]:
        response = await client.request(method, url, headers=auth_headers_user2, json=body)
        assert response.status_code == 409
        message = response.json()["error"]["message"]
        assert "未记账" in message and draft_voucher.voucher_no in message
    await async_session.refresh(test_user)
    assert test_user.is_enabled and test_user.role_id == staff.id


async def test_offboarding_after_cleanup_preserves_history_and_allows_close(
    client, async_session, roles, draft_voucher, audited_voucher, test_user, test_user2,
    auth_headers, auth_headers_user2,
):
    url = f"{USERS}/{test_user.id}"
    test_user2.role_id = test_user.role_id
    await async_session.commit()
    posted = await voucher_action(client, f"/api/v1/vouchers/{audited_voucher.id}/post", headers=auth_headers_user2)
    assert posted.status_code == 200, posted.text
    assert (await client.delete(url, headers=auth_headers_user2)).status_code == 409
    assert (await client.delete(f"/api/v1/vouchers/{draft_voucher.id}", headers=auth_headers)).status_code == 200
    assert (await client.delete(url, headers=auth_headers_user2)).status_code == 200
    assert (await client.get(USERS, headers=auth_headers)).status_code == 401
    await async_session.refresh(audited_voucher)
    assert audited_voucher.status == "posted" and audited_voucher.creator_id == test_user.id
    close = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers_user2)
    assert close.status_code == 200, close.text


async def test_concurrent_admin_disables_leave_one_active(
    engine, client, roles, test_user, test_user2, auth_headers, auth_headers_user2, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL user locks")
    test_user2.role_id = test_user.role_id
    await async_session.commit()
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        requests = [
            tasks.create_task(client.put(f"{USERS}/{user.id}", headers=headers, json={"is_enabled": False}))
            for user, headers in [(test_user, auth_headers), (test_user2, auth_headers_user2)]
        ]
    assert sorted(task.result().status_code for task in requests) == [200, 409]
    assert await async_session.scalar(select(func.count()).select_from(User).where(User.is_enabled)) == 1


async def test_in_flight_draft_rechecks_maker_after_disable(
    engine, client, test_user, auth_headers, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL user locks")
    cash, expense, _ = test_accounts
    body = {"date": "2026-06-10", "period_id": str(test_period.id), "entries": [
        {"row_number": 1, "account_id": str(expense.id), "summary": "办公", "debit_amount": 20},
        {"row_number": 2, "account_id": str(cash.id), "summary": "办公", "credit_amount": 20},
    ]}
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(User.__table__.update().where(User.id == test_user.id).values(is_enabled=False))
            request = tasks.create_task(client.post("/api/v1/vouchers", headers=auth_headers, json=body))
            while not request.done() and not await gate.scalar(text("""
                SELECT EXISTS(SELECT FROM pg_locks WHERE relation = 'users'::regclass
                    AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
                    AND cardinality(pg_blocking_pids(pid)) > 0)
            """)):
                await asyncio.sleep(0.01)
    assert request.result().status_code == 401, request.result().text
    assert request.result().json()["error"]["code"] == "SESSION_REVOKED"
