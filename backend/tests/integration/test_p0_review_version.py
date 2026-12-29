"""Only the voucher that was displayed can be approved or posted."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.models.period import AccountBalance
from app.models.voucher import VoucherEntry


BASE = "/api/v1/vouchers"


def match(headers, voucher):
    return {**headers, "If-Match": f'"{voucher["review_version"]}"'}


async def assert_preview(client, headers, response, status):
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["status"] == status and len(row["review_version"]) == 64
    detail = await client.get(f"{BASE}/{row['id']}", headers=headers)
    listing = await client.get(BASE, headers=headers)
    item, = listing.json()["items"]
    assert detail.json()["review_version"] == item["review_version"] == row["review_version"]
    return item


async def test_old_approval_and_post_cannot_apply_to_corrected_amount(
    client, async_session, auth_headers, auth_headers_user2, draft_voucher,
):
    maker, reviewer = auth_headers, auth_headers_user2
    url = f"{BASE}/{draft_voucher.id}"
    original = await assert_preview(
        client, reviewer, await client.post(f"{url}/submit", headers=maker), "submitted",
    )
    assert (await client.post(f"{url}/reject", headers=reviewer, json={"reason": "更正金额"})).status_code == 200
    first, second = original["entries"]
    corrected = await client.put(url, headers=maker, json={
        "submit_for_review": True,
        "entries": [
            {"row_number": 1, "account_id": first["account_id"], "summary": "更正", "debit_amount": "10000.00"},
            {"row_number": 2, "account_id": second["account_id"], "summary": "更正", "credit_amount": "10000.00"},
        ],
    })
    current = await assert_preview(client, reviewer, corrected, "submitted")
    stale = await client.post(f"{url}/audit", headers=match(reviewer, original))
    assert stale.status_code == 412, stale.text
    assert (await client.get(url, headers=reviewer)).json()["status"] == "submitted"
    audited = await assert_preview(
        client, maker, await client.post(f"{url}/audit", headers=match(reviewer, current)), "audited",
    )
    assert (await client.post(f"{url}/post", headers=match(maker, current))).status_code == 412
    assert await async_session.scalar(select(AccountBalance)) is None
    await assert_preview(
        client, maker, await client.post(f"{url}/post", headers=match(maker, audited)), "posted",
    )
    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert sum(b.current_debit for b in balances) == sum(b.current_credit for b in balances) == Decimal("10000")


async def test_identical_resubmission_and_reapproval_invalidate_old_decisions(
    client, auth_headers, auth_headers_user2, draft_voucher, monkeypatch,
):
    # Keep the clock behind the already persisted timestamp throughout both cycles.
    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2000, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr("app.api.v1.vouchers.datetime", FrozenClock)
    maker, reviewer = auth_headers, auth_headers_user2
    url = f"{BASE}/{draft_voucher.id}"
    first = (await client.post(f"{url}/submit", headers=maker)).json()
    assert (await client.post(f"{url}/reject", headers=reviewer, json={"reason": "再确认"})).status_code == 200
    second = (await client.post(f"{url}/submit", headers=maker)).json()
    assert (await client.post(f"{url}/audit", headers=match(reviewer, first))).status_code == 412
    audited = (await client.post(f"{url}/audit", headers=match(reviewer, second))).json()
    assert (await client.post(f"{url}/unaudit", headers=reviewer)).status_code == 200
    third = (await client.post(f"{url}/submit", headers=maker)).json()
    approved = await client.post(f"{url}/audit", headers=match(reviewer, third))
    assert approved.status_code == 200, approved.text
    assert (await client.post(f"{url}/post", headers=match(maker, audited))).status_code == 412
    assert (await client.post(f"{url}/post", headers=match(maker, approved.json()))).status_code == 200


@pytest.mark.parametrize("action", ["audit", "post"])
async def test_missing_weak_wildcard_and_stale_line_previews_never_authorize(
    client, async_session, auth_headers, auth_headers_user2, draft_voucher, action,
):
    url = f"{BASE}/{draft_voucher.id}"
    preview = (await client.post(f"{url}/submit", headers=auth_headers)).json()
    if action == "post":
        preview = (await client.post(f"{url}/audit", headers=match(auth_headers_user2, preview))).json()
    headers = auth_headers_user2
    version = preview["review_version"]
    assert (await client.post(f"{url}/{action}", headers=headers)).status_code == 428
    for invalid in ["*", version, f'W/"{version}"', f'"wrong", "{version}"']:
        refused = await client.post(f"{url}/{action}", headers={**headers, "If-Match": invalid})
        assert refused.status_code == 412, refused.text
    # Even an edit to a line alone, without touching the parent row, invalidates the version.
    await async_session.execute(
        update(VoucherEntry).where(VoucherEntry.id == draft_voucher.entries[0].id).values(summary="修改摘要")
    )
    await async_session.commit()
    assert (await client.post(f"{url}/{action}", headers=match(headers, preview))).status_code == 412
    current = (await client.get(url, headers=headers)).json()
    assert current["updated_at"] == preview["updated_at"]
    assert current["status"] == preview["status"] and current["review_version"] != version
    assert await async_session.scalar(select(AccountBalance)) is None
