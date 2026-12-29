"""The maker submits, a different reviewer decides, and the same voucher survives correction."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from tests.review import voucher_action
from app.core.security import create_access_token
from app.models.original_document import OriginalDocument
from app.models.voucher import Voucher, VoucherRejection


BASE = "/api/v1/vouchers"


async def test_return_edit_resubmit_preserves_history(
    client, auth_headers, auth_headers_user2, draft_voucher, test_user2,
):
    maker, reviewer = auth_headers, auth_headers_user2
    url = f"{BASE}/{draft_voucher.id}"

    async def read(headers):
        r = await client.get(url, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    async def check_queue(expected):
        for status in ("draft", "submitted", "rejected", "audited"):
            rows = await client.get(BASE, params={"status": status}, headers=reviewer)
            assert rows.json()["total"] == int(status == expected)
        counts = (await client.get("/api/v1/dashboard/summary", headers=maker)).json()["voucher_counts"]
        assert counts[expected] == counts["total"] == 1

    await check_queue("draft")
    assert (await voucher_action(client, f"{url}/audit", headers=reviewer)).status_code == 409
    assert (await client.post(f"{url}/submit", headers=reviewer)).status_code == 403
    assert (await client.post(f"{url}/submit", headers=maker)).status_code == 200
    await check_queue("submitted")
    assert (await client.post(f"{url}/submit", headers=maker)).status_code == 409
    assert (await client.put(url, headers=maker, json={"attachments": 1})).status_code == 409
    assert (await client.delete(url, headers=maker)).status_code == 409
    feedback = {"reason": "  请补齐单据  "}
    assert (await client.post(f"{url}/reject", headers=maker, json=feedback)).status_code == 403
    for reason in [" ", "x" * 501]:
        r = await client.post(f"{url}/reject", headers=reviewer, json={"reason": reason})
        assert r.status_code == 422, r.text
    assert (await read(maker))["rejections"] == []

    returned = await client.post(f"{url}/reject", headers=reviewer, json=feedback)
    assert returned.status_code == 200, returned.text
    assert (await client.post(f"{url}/reject", headers=reviewer, json=feedback)).status_code == 409
    await check_queue("rejected")
    visible = await read(maker)
    assert visible == await read(reviewer) == returned.json()
    note, = visible["rejections"]
    assert note["reason"] == "请补齐单据"
    assert note["reviewer_id"] == str(test_user2.id)
    assert note["reviewer_name"] == test_user2.display_name
    assert datetime.fromisoformat(note["rejected_at"])
    assert (await voucher_action(client, f"{url}/audit", headers=reviewer)).status_code == 409
    assert (await client.put(url, headers=reviewer, json={"attachments": 2})).status_code == 403
    assert (await client.delete(url, headers=reviewer)).status_code == 403

    # Invalid edits fail without moving the state forward or losing the feedback.
    invalid = {"submit_for_review": True, "date": "2026-07-01", "attachments": 5}
    assert (await client.put(url, headers=maker, json=invalid)).status_code == 400
    assert await read(maker) == visible
    edit = {"attachments": 1, "submit_for_review": True}
    updated = (await client.put(url, headers=maker, json=edit)).json()
    assert updated["status"] == "submitted" and updated["attachments"] == 1
    assert updated["id"] == visible["id"] and updated["voucher_no"] == visible["voucher_no"]
    assert updated["rejections"] == [note]
    assert (await client.post(f"{url}/reject", headers=reviewer, json={"reason": "补充摘要"})).status_code == 200
    assert (await client.put(url, headers=maker, json={"attachments": 2})).json()["status"] == "draft"
    assert (await client.post(f"{url}/submit", headers=maker)).status_code == 200
    assert (await voucher_action(client, f"{url}/audit", headers=reviewer)).status_code == 200
    await check_queue("audited")
    assert (await client.post(f"{url}/reject", headers=reviewer, json=feedback)).status_code == 409
    assert [n["reason"] for n in (await read(maker))["rejections"]] == ["补充摘要", "请补齐单据"]


@pytest.mark.parametrize("status", ["draft", "submitted", "rejected"])
async def test_no_bypass_for_unreviewed_or_closed_vouchers(
    client, auth_headers, auth_headers_user2, async_session, draft_voucher, test_period, status,
):
    draft_voucher.status = status
    await async_session.commit()
    url = f"{BASE}/{draft_voucher.id}"
    assert (await voucher_action(client, f"{url}/post", headers=auth_headers)).status_code == 409
    check = await client.get("/api/v1/carry-forward/check", headers=auth_headers,
                             params={"period_id": str(test_period.id)})
    assert not check.json()["can_close"]
    assert check.json()["checks"][0]["status"] == "fail"
    close = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert close.status_code == 409, close.text

    test_period.status = "closed"
    await async_session.commit()
    assert (await client.put(url, headers=auth_headers, json={"submit_for_review": True})).status_code == 409
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 409
    assert (await voucher_action(client, f"{url}/audit", headers=auth_headers_user2)).status_code == 409
    rejected = await client.post(f"{url}/reject", headers=auth_headers_user2, json={"reason": "重填"})
    assert rejected.status_code == 409
    assert not await async_session.scalar(select(VoucherRejection))
    await async_session.refresh(draft_voucher)
    assert draft_voucher.status == status


async def test_review_requires_audit_permission(
    client, auth_headers, draft_voucher, test_user2,
):
    url = f"{BASE}/{draft_voucher.id}"
    assert (await client.post(f"{url}/submit", headers=auth_headers)).status_code == 200
    token = create_access_token(
        user_id=str(test_user2.id), username=test_user2.username, role="finance_staff",
        permissions=["voucher:create"],
    )
    restricted = {"Authorization": f"Bearer {token}"}
    result = await client.post(f"{url}/reject", headers=restricted, json={"reason": "补充单据"})
    assert result.status_code == 403
    assert (await voucher_action(client, f"{url}/audit", headers=restricted)).status_code == 403


async def test_failed_document_link_rolls_back_submission(
    client, auth_headers, async_session, test_period, test_accounts, test_user,
):
    cash, expense, _ = test_accounts
    payload = {
        "date": "2026-06-15", "period_id": str(test_period.id), "attachments": 1,
        "original_document_id": str(uuid4()), "submit_for_review": True,
        "entries": [
            {"row_number": 1, "account_id": str(expense.id), "summary": "文具", "debit_amount": "258"},
            {"row_number": 2, "account_id": str(cash.id), "summary": "现金", "credit_amount": "258"},
        ],
    }
    result = await client.post(BASE, headers=auth_headers, json=payload)
    assert result.status_code == 404
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 0

    # A retry with a real document creates and links exactly one submitted voucher.
    doc = OriginalDocument(
        file_name="文具.pdf", storage_key="fixture.pdf", content_type="application/pdf",
        uploader_id=test_user.id,
    )
    async_session.add(doc)
    await async_session.commit()
    payload["original_document_id"] = str(doc.id)
    # Missing original date must not silently take the posting date.
    assert (await client.post(BASE, headers=auth_headers, json=payload)).status_code == 409
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 0
    payload.update(issue_date="2026-06-15", confirm_date_change=True)
    assert (await client.post(BASE, headers=auth_headers, json=payload)).status_code == 409
    payload["issue_date"] = None
    retry = await client.post(BASE, headers=auth_headers, json=payload)
    assert retry.status_code == 201 and retry.json()["status"] == "submitted"
    await async_session.refresh(doc)
    assert str(doc.voucher_id) == retry.json()["id"] and doc.status == "voucher_created"
    await async_session.commit()
    assert (await client.post(BASE, headers=auth_headers, json=payload)).status_code == 409
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 1
