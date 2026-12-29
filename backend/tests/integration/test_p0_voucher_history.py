"""An approval protects the identity of each auxiliary and the set of originals."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import update

from app.api.v1 import original_documents, vouchers
from app.models.auxiliary import Counterparty
from app.models.original_document import OriginalDocument
from app.models.period import OpeningDetail
from app.services.document_duplicates import storage_name
from tests.review import review_headers, voucher_action


@pytest_asyncio.fixture
async def submitted_with_party(client, async_session, auth_headers, draft_voucher):
    party = Counterparty(code="A100", name="供应商甲")
    async_session.add(party)
    await async_session.commit()
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    entries = (await client.get(url, headers=auth_headers)).json()["entries"]
    entries[0]["auxiliaries"] = [{"aux_type": "单位", "counterparty_id": str(party.id)}]
    submitted = await client.put(url, headers=auth_headers, json={
        "entries": entries, "submit_for_review": True,
    })
    assert submitted.status_code == 200, submitted.text
    return url, f"/api/v1/auxiliaries/counterparties/{party.id}"


@pytest.mark.parametrize("change", [{"name": "供应商乙"}, {"code": "B200"}])
async def test_correcting_party_invalidates_preview(
    client, auth_headers, auth_headers_user2, submitted_with_party, change,
):
    url, archive = submitted_with_party
    preview = await review_headers(client, url, auth_headers_user2)
    corrected = await client.put(archive, headers=auth_headers, json=change)
    assert corrected.status_code == 200, corrected.text
    stale = await client.post(url + "/audit", headers=preview)
    assert stale.status_code == 412, stale.text
    listing = (await client.get("/api/v1/vouchers", headers=auth_headers_user2)).json()["items"][0]
    fresh = await review_headers(client, url, auth_headers_user2)
    assert fresh["If-Match"] == f'"{listing["review_version"]}"' != preview["If-Match"]
    audited = await client.post(url + "/audit", headers=fresh)
    assert audited.status_code == 200, audited.text
    assert audited.json()["entries"][0]["auxiliaries"][0]["counterparty"]["name"] == corrected.json()["name"]


async def test_approval_rechecks_identity_after_acquiring_archive_lock(
    client, auth_headers_user2, submitted_with_party, monkeypatch,
):
    url, _ = submitted_with_party
    preview = await review_headers(client, url, auth_headers_user2)
    validate = vouchers.validate_voucher

    async def change_before_lock(db, *args, **kwargs):
        # Simulate a committed archive change between reading entries and locking
        # the archive, without refreshing objects already in the identity map.
        await db.execute(update(Counterparty).where(Counterparty.code == "A100")
                         .values(code="B200").execution_options(synchronize_session=False))
        await validate(db, *args, **kwargs)

    monkeypatch.setattr(vouchers, "validate_voucher", change_before_lock)
    stale = await client.post(url + "/audit", headers=preview)
    assert stale.status_code == 412, stale.text
    assert (await client.get(url, headers=auth_headers_user2)).json()["status"] == "submitted"


async def test_post_checks_party_again_even_for_changes_outside_the_archive_api(
    client, async_session, auth_headers, auth_headers_user2, submitted_with_party,
):
    url, _ = submitted_with_party
    audited = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
    assert audited.status_code == 200, audited.text
    preview = await review_headers(client, url, auth_headers)
    await async_session.execute(update(Counterparty).where(Counterparty.code == "A100").values(name="供应商乙"))
    await async_session.commit()
    stale = await client.post(url + "/post", headers=preview)
    assert stale.status_code == 412, stale.text
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "audited"


@pytest.mark.parametrize("stage", ["audited", "posted", "closed"])
async def test_approved_identity_cannot_be_rewritten_in_history(
    client, auth_headers, auth_headers_user2, submitted_with_party, draft_voucher, stage,
):
    url, archive = submitted_with_party
    audited = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
    assert audited.status_code == 200, audited.text
    if stage != "audited":
        posted = await voucher_action(client, url + "/post", headers=auth_headers)
        assert posted.status_code == 200, posted.text
    if stage == "closed":
        closed = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers)
        assert closed.status_code == 200, closed.text
    before = await review_headers(client, url, auth_headers)
    for change in [{"code": "B200"}, {"name": "供应商乙"}]:
        changed = await client.put(archive, headers=auth_headers, json=change)
        assert changed.status_code == 409, changed.text
    assert await review_headers(client, url, auth_headers) == before
    printed = await client.get(url + "/print", headers=auth_headers)
    assert printed.status_code == 200, printed.text
    assert printed.json()["entries"][0]["auxiliaries"][0]["counterparty"]["name"] == "供应商甲"
    # The maintenance form sends unchanged identity fields together with the flag.
    updated = await client.put(archive, headers=auth_headers, json={
        "name": "供应商甲", "code": "A100", "is_enabled": False,
    })
    assert updated.status_code == 200 and updated.json()["is_enabled"] is False


async def test_opening_lot_cannot_be_reassigned_by_renaming_archive(
    client, async_session, auth_headers, test_period, test_liability_account,
):
    party = Counterparty(code="A100", name="供应商甲")
    async_session.add(party)
    await async_session.flush()
    async_session.add(OpeningDetail(
        period_id=test_period.id, account_id=test_liability_account.id, line_no=1,
        original_date=date(2026, 5, 20), amount=Decimal("-200"), counterparty_id=party.id,
    ))
    await async_session.commit()
    archive = f"/api/v1/auxiliaries/counterparties/{party.id}"
    changed = await client.put(archive, headers=auth_headers, json={"name": "供应商乙"})
    assert changed.status_code == 409, changed.text


@pytest_asyncio.fixture
async def document_url(async_session, test_user):
    doc = OriginalDocument(
        file_name="receipt.pdf", storage_key=storage_name(b"receipt", ".pdf"),
        content_type="application/pdf", uploader_id=test_user.id,
        status="needs_review", total_amount=Decimal("99000"),
    )
    async_session.add(doc)
    await async_session.commit()
    return f"/api/v1/original-documents/{doc.id}"


@pytest.mark.parametrize("stage", ["submitted", "audited", "posted", "closed"])
async def test_cannot_attach_unreviewed_original_after_submission(
    client, auth_headers, auth_headers_user2, draft_voucher, document_url, stage,
):
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    if stage != "submitted":
        audited = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
        assert audited.status_code == 200, audited.text
    if stage in ("posted", "closed"):
        posted = await voucher_action(client, url + "/post", headers=auth_headers)
        assert posted.status_code == 200, posted.text
    if stage == "closed":
        closed = await client.post(f"/api/v1/periods/{draft_voucher.period_id}/close", headers=auth_headers)
        assert closed.status_code == 200, closed.text
    linked = await client.post(document_url + "/link-voucher", headers=auth_headers,
                               json={"voucher_id": str(draft_voucher.id)})
    assert linked.status_code == 409, linked.text
    assert (await client.get(document_url, headers=auth_headers)).json()["voucher_id"] is None
    assert (await client.get(url, headers=auth_headers)).json()["linked_document_ids"] == []


async def test_only_maker_may_attach_original_and_can_supplement_after_rejection(
    client, auth_headers, auth_headers_user2, draft_voucher, document_url,
):
    url = f"/api/v1/vouchers/{draft_voucher.id}"
    link = document_url + "/link-voucher"
    body = {"voucher_id": str(draft_voucher.id)}

    async def choices(headers):
        response = await client.get("/api/v1/vouchers", params={"attachable_only": True}, headers=headers)
        assert response.status_code == 200
        return [v["id"] for v in response.json()["items"]]

    assert await choices(auth_headers) == [body["voucher_id"]]
    assert await choices(auth_headers_user2) == []
    other = await client.post(link, headers=auth_headers_user2, json=body)
    assert other.status_code == 403, other.text
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    assert await choices(auth_headers) == []
    rejected = await client.post(url + "/reject", headers=auth_headers_user2, json={"reason": "补齐票据"})
    assert rejected.status_code == 200, rejected.text
    assert await choices(auth_headers) == [body["voucher_id"]]
    receipt = await client.post(link, headers=auth_headers, json=body)
    assert receipt.status_code == 200 and receipt.json()["voucher_id"] == body["voucher_id"]
    assert (await client.post(url + "/submit", headers=auth_headers)).status_code == 200
    approved = await voucher_action(client, url + "/audit", headers=auth_headers_user2)
    assert approved.status_code == 200, approved.text
    assert approved.json()["linked_document_ids"] == [document_url.rsplit("/", 1)[1]]


async def test_closed_period_blocks_attachment_even_for_legacy_draft(
    client, async_session, auth_headers, draft_voucher, test_period, document_url,
):
    test_period.status = "closed"
    await async_session.commit()
    linked = await client.post(document_url + "/link-voucher", headers=auth_headers,
                               json={"voucher_id": str(draft_voucher.id)})
    assert linked.status_code == 409 and "已结账" in linked.text
    assert (await client.get(document_url, headers=auth_headers)).json()["voucher_id"] is None


async def test_legacy_link_protects_document_even_with_stale_status(
    client, async_session, auth_headers, audited_voucher, document_url, monkeypatch,
):
    doc = await async_session.get(OriginalDocument, UUID(document_url.rsplit("/", 1)[1]))
    doc.voucher_id = audited_voucher.id
    await async_session.commit()

    async def unexpected_ocr(*args, **kwargs):
        pytest.fail("A linked original must not be sent to OCR")

    monkeypatch.setattr(original_documents, "recognize_document", unexpected_ocr)
    edit = await client.put(document_url, headers=auth_headers, json={"summary": "更换发票"})
    assert edit.status_code == 409, edit.text
    assert (await client.post(document_url + "/recognize", headers=auth_headers)).status_code == 409
    assert (await client.delete(document_url, headers=auth_headers)).status_code == 409
