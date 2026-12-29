"""Voucher history belongs to the real actor of each successful transition."""

from uuid import UUID

from sqlalchemy import select

from tests.review import voucher_action
from app.core.audit import install_audit_listeners
from app.models.audit import AuditLog


async def test_audit_history(
    client, async_session, test_user, test_user2, auth_headers, auth_headers_user2,
    test_period, test_cash_account, test_expense_account,
):
    install_audit_listeners()
    maker = {**auth_headers, "X-Forwarded-For": "192.0.2.1"}
    reviewer = {**auth_headers_user2, "X-Forwarded-For": "192.0.2.2"}
    created = await client.post("/api/v1/vouchers", headers=maker, json={
        "date": "2026-06-09", "period_id": str(test_period.id),
        "entries": [
            {"row_number": 1, "account_id": str(test_expense_account.id),
             "summary": "费用", "debit_amount": "500.00", "credit_amount": "0"},
            {"row_number": 2, "account_id": str(test_cash_account.id),
             "summary": "费用", "debit_amount": "0", "credit_amount": "500.00"},
        ],
    })
    assert created.status_code == 201, created.text
    vid = UUID(created.json()["id"])
    url = f"/api/v1/vouchers/{vid}"
    for action, actor, expected in [
        ("submit", maker, 200), ("audit", maker, 403), ("audit", reviewer, 200),
        ("post", maker, 200),
    ]:
        result = await voucher_action(client, f"{url}/{action}", headers=actor)
        assert result.status_code == expected, result.text
    history = (await async_session.scalars(
        select(AuditLog).where(AuditLog.resource_type == "vouchers", AuditLog.resource_id == vid)
        .order_by(AuditLog.id)
    )).all()
    assert [(e.new_values["status"], e.user_id, str(e.ip_address)) for e in history] == [
        ("draft", test_user.id, "192.0.2.1"),
        ("submitted", test_user.id, "192.0.2.1"),
        ("audited", test_user2.id, "192.0.2.2"),
        ("posted", test_user.id, "192.0.2.1"),
    ]


async def test_rollback_discards_audit_with_business_change(async_session, test_cash_account, test_user):
    from fastapi import Request

    from app.core.audit import bind_audit_actor

    install_audit_listeners()
    bind_audit_actor(async_session, test_user.id, Request({"type": "http", "headers": []}))
    changes = select(AuditLog).where(
        AuditLog.resource_type == "accounts",
        AuditLog.resource_id == test_cash_account.id,
        AuditLog.action == "UPDATE",
    )
    test_cash_account.name = "回滚测试"
    await async_session.flush()
    await async_session.flush()  # persist the after_flush log inside the transaction
    assert (await async_session.scalar(changes)).user_id == test_user.id
    await async_session.rollback()
    assert await async_session.scalar(changes) is None
