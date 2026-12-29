"""All request guards must use current grants. Access changes revoke both tokens on every device."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from alembic import command
from jose import jwt
from sqlalchemy import null, select, text

from app.core.audit import install_audit_listeners
from app.core.security import ROLE_PERMISSIONS, create_access_token, decode_token, settings
from app.models.audit import AuditLog
from app.models.cashier import BankJournal
from app.models.user import RefreshToken, Role, User
from tests.integration.test_p0_10_migrations import _migrate
from tests.review import review_headers
from tests.unit.test_p0_09_journals import bank_account


AUTH = "/api/v1/auth"
USERS = "/api/v1/admin/users"


async def login(client, user, password="testpass123"):
    response = await client.post(f"{AUTH}/login", json={"username": user.username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["tokens"]


def headers(tokens):
    return {"Authorization": "Bearer " + tokens["access_token"]}


async def refresh(client, tokens):
    return await client.post(f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]})


def assert_revoked(response):
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "SESSION_REVOKED"


async def assert_signed_out(client, tokens):
    assert_revoked(await client.get(f"{AUTH}/me", headers=headers(tokens)))
    assert_revoked(await refresh(client, tokens))


async def test_demotion_revokes_all_devices_and_relogin_uses_new_grants(
    client, async_session, test_user2, auth_headers, draft_voucher, test_period,
):
    staff = Role(name="finance_staff", permissions={"voucher:create": True, "report:read": True})
    async_session.add(staff)
    await async_session.commit()
    devices = [await login(client, test_user2) for _ in range(2)]
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
    preview = await review_headers(client, url, headers(devices[0]))
    change = await client.put(f"{USERS}/{test_user2.id}", headers=auth_headers, json={"role_id": str(staff.id)})
    assert change.status_code == 200, change.text
    assert "X-Session-Revoked" not in change.headers
    for tokens in devices:
        await assert_signed_out(client, tokens)
    revoked = (await async_session.scalars(
        select(RefreshToken.revoked_at).where(RefreshToken.user_id == test_user2.id)
    )).all()
    assert len(revoked) == 2 and all(revoked)
    for endpoint in (f"{url}/audit", f"{url}/post", f"/api/v1/periods/{test_period.id}/close"):
        assert_revoked(await client.post(endpoint, headers=preview))
    fresh = await login(client, test_user2)
    me = await client.get(f"{AUTH}/me", headers=headers(fresh))
    assert me.status_code == 200 and me.json()["role"] == "finance_staff"
    assert set(me.json()["permissions"]) == set(staff.permissions)
    assert (await client.post(f"{url}/audit", headers=headers(fresh))).status_code == 403
    rotated = await refresh(client, fresh)
    assert rotated.status_code == 200
    assert (await client.post(f"{url}/audit", headers=headers(rotated.json()))).status_code == 403
    assert (await client.get(USERS, headers=auth_headers)).status_code == 200
    await async_session.refresh(draft_voucher)
    await async_session.refresh(test_period)
    assert draft_voucher.status == "submitted" and test_period.status == "open"


async def test_profile_changes_preserve_session_password_change_revokes_it(
    client, test_user,
):
    tokens = await login(client, test_user)
    url = f"{USERS}/{test_user.id}"
    edit = await client.put(url, headers=headers(tokens), json={
        "display_name": "新名称", "role_id": str(test_user.role_id), "is_enabled": True,
    })
    assert edit.status_code == 200 and "X-Session-Revoked" not in edit.headers
    me = await client.get(f"{AUTH}/me", headers=headers(tokens))
    assert me.json()["display_name"] == "新名称"
    changed = await client.put(url, headers=headers(tokens), json={"password": "newpass123"})
    assert changed.status_code == 200 and changed.headers["X-Session-Revoked"] == "true"
    await assert_signed_out(client, tokens)
    assert (await client.post(f"{AUTH}/login", json={
        "username": test_user.username, "password": "testpass123",
    })).status_code == 401
    fresh = await login(client, test_user, password="newpass123")
    assert (await client.get(f"{AUTH}/me", headers=headers(fresh))).status_code == 200


async def test_self_role_change_revokes_session(client, async_session, test_user):
    staff = Role(name="finance_staff", permissions={"voucher:create": True})
    async_session.add(staff)
    await async_session.commit()
    tokens = await login(client, test_user)
    changed = await client.put(f"{USERS}/{test_user.id}", headers=headers(tokens), json={"role_id": str(staff.id)})
    assert changed.status_code == 200 and changed.headers["X-Session-Revoked"] == "true"
    await assert_signed_out(client, tokens)


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_reenabling_user_does_not_restore_sessions(client, auth_headers, test_user2, method):
    tokens = await login(client, test_user2)
    url = f"{USERS}/{test_user2.id}"
    payload = {"is_enabled": False} if method == "PUT" else None
    assert (await client.request(method, url, headers=auth_headers, json=payload)).status_code == 200
    await assert_signed_out(client, tokens)
    assert (await client.put(url, headers=auth_headers, json={"is_enabled": True})).status_code == 200
    await assert_signed_out(client, tokens)
    fresh = await login(client, test_user2)
    assert (await client.get(f"{AUTH}/me", headers=headers(fresh))).status_code == 200


async def test_live_grants_override_issued_claims_across_guards_and_redactions(
    client, auth_headers, test_role, test_period, async_session,
):
    bank = await bank_account(async_session)
    async_session.add(BankJournal(
        account_id=bank.id, period_id=test_period.id, date=date(2026, 6, 12),
        summary="收款", debit=321, balance=321,
    ))
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    check = "/api/v1/carry-forward/check"
    assert "321.00" in (await client.get(check, headers=auth_headers, params=params)).text
    # Alter the permission map directly without changing auth_version. Old claims
    # cannot grant access even if an administrative session reset was missed.
    test_role.permissions = {"ai:use": True, "voucher:create": False}
    await async_session.commit()
    for endpoint in (USERS, "/api/v1/auxiliaries/projects/options", "/api/v1/original-documents"):
        response = await client.get(endpoint, headers=auth_headers)
        assert response.status_code == 403, response.text
    assert (await client.get(f"{AUTH}/me", headers=auth_headers)).json()["permissions"] == ["ai:use"]
    for method, path in [("GET", check), ("POST", "/api/v1/ai/period/check")]:
        redacted = await client.request(method, path, headers=auth_headers, params=params)
        assert redacted.status_code == 200 and "321.00" not in redacted.text
        item = next(row for row in redacted.json()["checks"] if row["id"] == 6)
        assert item["status"] == "warn" and bank.code not in item["detail"]


async def test_legacy_session_requires_login_but_normal_expiration_can_refresh(client, test_user):
    tokens = await login(client, test_user)
    legacy = {}
    for key in ("access_token", "refresh_token"):
        payload = decode_token(tokens[key])
        assert payload.pop("auth_version") == test_user.auth_version
        legacy[key] = jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    await assert_signed_out(client, legacy)
    expired = create_access_token(
        str(test_user.id), test_user.username, "finance_manager", [], timedelta(seconds=-10),
        auth_version=test_user.auth_version,
    )
    response = await client.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401 and response.json()["error"]["code"] == "UNAUTHORIZED"
    rotated = await refresh(client, tokens)
    assert rotated.status_code == 200
    assert (await refresh(client, tokens)).status_code == 401
    assert (await client.get(f"{AUTH}/me", headers=headers(rotated.json()))).status_code == 200


async def test_concurrent_refresh_can_only_rotate_once(client, engine, test_user):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent database transactions")
    tokens = await login(client, test_user)
    async with asyncio.timeout(10):
        responses = await asyncio.gather(refresh(client, tokens), refresh(client, tokens))
    assert sorted(r.status_code for r in responses) == [200, 401]
    winner = next(r.json() for r in responses if r.status_code == 200)
    assert (await refresh(client, winner)).status_code == 200


async def test_in_flight_audit_and_refresh_recheck_after_reassignment(
    client, engine, async_session, auth_headers, test_user2, draft_voucher,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL user locks")
    staff = Role(name="finance_staff", permissions={"voucher:create": True})
    async_session.add(staff)
    await async_session.commit()
    tokens = await login(client, test_user2)
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
    preview = await review_headers(client, url, headers(tokens))
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(User.__table__.update().where(User.id == test_user2.id).values(
                role_id=staff.id, auth_version=User.auth_version + 1,
            ))
            audit = tasks.create_task(client.post(f"{url}/audit", headers=preview))
            rotation = tasks.create_task(refresh(client, tokens))
            while not audit.done() and not rotation.done() and not await gate.scalar(text("""
                SELECT count(DISTINCT pid) >= 2 FROM pg_locks WHERE relation = 'users'::regclass
                    AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
                    AND cardinality(pg_blocking_pids(pid)) > 0
            """)):
                await asyncio.sleep(0.01)
    assert_revoked(audit.result())
    assert_revoked(rotation.result())
    await async_session.refresh(draft_voucher)
    assert draft_voucher.status == "submitted"


async def test_explicit_empty_builtin_role_does_not_restore_default_grants(
    client, async_session, auth_headers, test_user, test_role,
):
    test_role.name = "admin"
    test_role.permissions = {}
    await async_session.commit()
    me = await client.get(f"{AUTH}/me", headers=auth_headers)
    assert me.status_code == 200 and me.json()["permissions"] == []
    assert (await client.get(USERS, headers=auth_headers)).status_code == 403
    changed = await client.put(
        f"{USERS}/{test_user.id}", headers=auth_headers, json={"display_name": "不得修改"},
    )
    assert changed.status_code == 403
    await async_session.refresh(test_user)
    assert test_user.display_name != "不得修改"


async def test_016_preserves_legacy_grants_and_revokes_refresh_tokens(
    engine, async_session, test_user,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL migrations")
    users, roles, tokens = User.__table__, Role.__table__, RefreshToken.__table__
    explicit = {"admin:users": False, "report:read": True}
    await async_session.commit()
    async with engine.begin() as conn:
        await conn.run_sync(_migrate, command.downgrade, "015")
        await conn.execute(roles.update().where(roles.c.name == "finance_manager").values(permissions={}))
        await conn.execute(roles.insert().values(name="finance_staff", permissions=null()))
        await conn.execute(roles.insert().values(name="admin", permissions=explicit))
        await conn.execute(roles.insert().values(name="custom", permissions={}))
        await conn.execute(tokens.insert().values(
            user_id=test_user.id, token_hash="legacy", expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        ))
        await conn.run_sync(_migrate, command.upgrade, "016")
        stored = dict((await conn.execute(select(roles.c.name, roles.c.permissions))).all())
        for builtin in ("finance_staff", "finance_manager"):
            assert stored[builtin] == {perm: True for perm in ROLE_PERMISSIONS[builtin]}
        assert stored["admin"] == explicit and stored["custom"] == {}
        assert await conn.scalar(select(users.c.auth_version)) == 1
        assert await conn.scalar(select(tokens.c.revoked_at)) is not None
        # Rolling back cannot revive the legacy role-name grants on an emptied role.
        await conn.execute(roles.update().where(roles.c.name == "finance_manager").values(permissions={}))
        await conn.run_sync(_migrate, command.downgrade, "015")
        denied = await conn.scalar(select(roles.c.permissions).where(roles.c.name == "finance_manager"))
        assert denied and not any(denied.values())


async def test_password_change_never_records_hashes_or_exposes_historical_ones(
    client, async_session, auth_headers, test_user2,
):
    install_audit_listeners()
    legacy = AuditLog(
        action="UPDATE", resource_type="users", resource_id=test_user2.id,
        old_values={"password_hash": "legacy-before", "display_name": "旧姓名"},
        new_values={"password_hash": "legacy-after", "display_name": "新姓名"},
    )
    async_session.add(legacy)
    await async_session.commit()
    changed = await client.put(f"{USERS}/{test_user2.id}", headers=auth_headers, json={
        "password": "changed123", "display_name": "改密后",
    })
    assert changed.status_code == 200, changed.text
    event = (await async_session.scalars(select(AuditLog).where(
        AuditLog.resource_type == "users", AuditLog.resource_id == test_user2.id, AuditLog.id > legacy.id,
    ))).one()
    assert "password_hash" not in event.old_values and "password_hash" not in event.new_values
    assert event.new_values["auth_version"] == 2 and event.new_values["display_name"] == "改密后"

    logs = await client.get("/api/v1/admin/audit-logs", headers=auth_headers, params={"resource_type": "users"})
    assert logs.status_code == 200 and "password_hash" not in logs.text and "legacy-" not in logs.text
    view = next(item for item in logs.json()["items"] if item["id"] == legacy.id)
    assert view["old_values"] == {"display_name": "旧姓名"} and view["new_values"] == {"display_name": "新姓名"}
    await async_session.refresh(legacy)
    assert legacy.old_values["password_hash"] == "legacy-before"
    assert legacy.new_values["password_hash"] == "legacy-after"
