"""Formal voucher corrections preserve the approved posting, source files and actor history."""

from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.audit import install_audit_listeners
from app.core.security import create_access_token
from app.models.audit import AuditLog
from app.models.original_document import OriginalDocument
from app.models.period import AccountBalance
from app.models.voucher import Voucher, VoucherRejection
from tests.review import review_headers, voucher_action


BASE = "/api/v1/vouchers"


def no_correction_rights(user):
    token = create_access_token(
        user_id=str(user.id), username=user.username, role="finance_staff", permissions=["voucher:create"],
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("rejected", [False, True])
async def test_maker_removes_only_confirmed_version_and_releases_original(
    client, async_session, draft_voucher, auth_headers, auth_headers_user2, test_user, rejected,
):
    install_audit_listeners()
    url = f"{BASE}/{draft_voucher.id}"
    if rejected:
        assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
        assert (await client.delete(url, headers=auth_headers)).status_code == 409
        response = await client.post(f"{url}/reject", headers=auth_headers_user2, json={"reason": "重复录入"})
        assert response.status_code == 200
    old = await review_headers(client, url, auth_headers)
    doc = OriginalDocument(
        file_name="原始票据.pdf", storage_key="source.pdf", content_type="application/pdf",
        uploader_id=test_user.id, voucher_id=draft_voucher.id, status="voucher_created",
    )
    async_session.add(doc)
    await async_session.commit()
    assert (await client.delete(url, headers=auth_headers_user2)).status_code == 403
    assert (await client.delete(url, headers=no_correction_rights(test_user))).status_code == 403
    assert (await client.delete(url, headers=old)).status_code == 412
    await async_session.refresh(doc)
    assert doc.voucher_id == draft_voucher.id
    confirmed = await review_headers(client, url, auth_headers)
    assert (await client.delete(url, headers=confirmed)).status_code == 200
    assert (await client.delete(url, headers=confirmed)).status_code == 404
    assert (await client.get(url, headers=auth_headers)).status_code == 404
    await async_session.refresh(doc)
    await async_session.refresh(draft_voucher)
    assert doc.voucher_id is None and doc.status == "needs_review"
    assert draft_voucher.deleted_at and draft_voucher.creator_id == test_user.id
    if rejected:
        assert await async_session.scalar(select(VoucherRejection.reason)) == "重复录入"
    history = await async_session.scalar(
        select(AuditLog).where(AuditLog.resource_type == "vouchers", AuditLog.resource_id == draft_voucher.id)
        .order_by(AuditLog.id.desc())
    )
    assert history.action == "UPDATE" and history.user_id == test_user.id and history.new_values["deleted_at"]
    assert await async_session.scalar(select(AccountBalance)) is None


async def test_reversal_date_creator_link_and_posting(
    client, async_session, auth_headers, auth_headers_user2, test_user, test_user2, audited_voucher,
):
    install_audit_listeners()
    url = f"{BASE}/{audited_voucher.id}"
    posted = await voucher_action(client, f"{url}/post", headers=auth_headers)
    assert posted.status_code == 200
    assert (await client.delete(url, headers=auth_headers)).status_code == 409
    assert (await client.post(f"{url}/reverse", headers=no_correction_rights(test_user))).status_code == 403
    assert (await client.post(f"{url}/reverse", headers={**auth_headers, "If-Match": '"stale"'})).status_code == 412
    maker = await review_headers(client, url, auth_headers_user2)
    for value in ("2026-06-14", "2026-07-01"):
        response = await client.post(f"{url}/reverse", headers=maker, params={"reversal_date": value})
        assert response.status_code == 400, response.text
    response = await client.post(f"{url}/reverse", headers=maker, params={"reversal_date": "2026-06-30"})
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["date"] == "2026-06-30" and draft["status"] == "draft"
    assert draft["creator_id"] == str(test_user2.id) and draft["reversed_voucher_id"] == str(audited_voucher.id)
    assert (await client.post(f"{url}/reverse", headers=maker)).status_code == 409
    assert (await client.get(url, headers=auth_headers)).json() == posted.json()
    filters = {"reversed_voucher_id": str(audited_voucher.id), "period_id": posted.json()["period_id"]}
    related = (await client.get(BASE, headers=auth_headers, params=filters)).json()
    assert related["total"] == 1 and related["items"] == [draft]
    filtered = await client.get(BASE, headers=auth_headers, params={**filters, "status": "posted"})
    assert filtered.json()["total"] == 0
    correction = f"{BASE}/{draft['id']}"
    edit = await client.put(correction, headers=auth_headers_user2, json={"date": "2026-06-14"})
    assert edit.status_code == 400
    assert (await client.post(f"{correction}/submit", headers=auth_headers_user2)).status_code == 200
    assert (await voucher_action(client, f"{correction}/audit", headers=auth_headers_user2)).status_code == 403
    assert (await voucher_action(client, f"{correction}/audit", headers=auth_headers)).status_code == 200
    assert (await voucher_action(client, f"{correction}/post", headers=auth_headers_user2)).status_code == 200
    original = (await client.get(url, headers=auth_headers)).json()
    assert original["status"] == "reversed" and original["creator_id"] == str(test_user.id)
    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert len(balances) == 2 and all(b.net_debit == 0 for b in balances)
    history = (await async_session.scalars(
        select(AuditLog).where(AuditLog.resource_type == "vouchers", AuditLog.resource_id == UUID(draft["id"]))
        .order_by(AuditLog.id)
    )).all()
    assert [(e.new_values["status"], e.user_id) for e in history] == [
        ("draft", test_user2.id), ("submitted", test_user2.id), ("audited", test_user.id), ("posted", test_user2.id),
    ]


async def test_reversal_with_legacy_backdate_cannot_post(
    client, async_session, auth_headers, auth_headers_user2, audited_voucher,
):
    url = f"{BASE}/{audited_voucher.id}"
    assert (await voucher_action(client, f"{url}/post", headers=auth_headers)).status_code == 200
    draft = (await client.post(f"{url}/reverse", headers=auth_headers)).json()
    correction = f"{BASE}/{draft['id']}"
    assert (await client.post(f"{correction}/submit", headers=auth_headers)).status_code == 200
    assert (await voucher_action(client, f"{correction}/audit", headers=auth_headers_user2)).status_code == 200
    old = await async_session.get(Voucher, UUID(draft["id"]))
    old.date = date(2026, 6, 14)
    await async_session.commit()
    result = await voucher_action(client, f"{correction}/post", headers=auth_headers)
    assert result.status_code == 409 and "不能早于" in result.text
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "posted"
