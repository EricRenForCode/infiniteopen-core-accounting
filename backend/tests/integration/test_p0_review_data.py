"""The reviewer needs the same human-readable data in every voucher response."""

import pytest

from tests.review import voucher_action
from app.models.auxiliary import Department, EntryAuxiliary


URL = "/api/v1/vouchers"


async def test_review_names_and_entries_share_one_contract(
    client, auth_headers, async_session, audited_voucher,
):
    entry = audited_voucher.entries[0]
    entry.account.aux_types = ["部门"]
    entry.auxiliaries = [
        EntryAuxiliary(aux_type="部门", department=Department(code="D1", name="销售部"))
    ]
    await async_session.commit()

    detail = await client.get(f"{URL}/{audited_voucher.id}", headers=auth_headers)
    listing = await client.get(URL, headers=auth_headers)
    assert detail.status_code == listing.status_code == 200
    voucher = detail.json()
    assert listing.json()["items"] == [voucher]
    assert voucher["creator_name"] == "Test User"
    assert voucher["auditor_name"] == "Test User 2"
    row = voucher["entries"][0]
    assert row["account"]["id"] == row["account_id"]
    assert row["account"]["code"] == "6602"
    assert row["account"]["name"] == "管理费用-差旅费"
    assert row["account"]["aux_types"] == ["部门"]
    assert row["auxiliaries"][0]["department"]["name"] == "销售部"


async def test_mutation_returns_review_data(client, auth_headers, draft_voucher):
    changed = await client.put(
        f"{URL}/{draft_voucher.id}", json={"attachments": 2}, headers=auth_headers,
    )
    assert changed.status_code == 200
    assert changed.json()["creator_name"] == "Test User"
    assert changed.json()["auditor_name"] is None
    assert changed.json()["entries"][0]["account"]["code"] == "6602"


@pytest.mark.parametrize("missing", ["creator", "document", "account", "auxiliary"])
async def test_incomplete_review_records_cannot_be_approved(
    client, auth_headers_user2, async_session, test_user, draft_voucher, missing,
):
    draft_voucher.status = "submitted"
    if missing == "creator":
        test_user.display_name = "   "
    elif missing == "account":
        draft_voucher.entries[0].account.name = " "
    elif missing == "auxiliary":
        draft_voucher.entries[0].auxiliaries = [
            EntryAuxiliary(aux_type="部门", department=Department(code="D1", name=" "))
        ]
    else:
        draft_voucher.source = "document"
    await async_session.commit()
    previous = draft_voucher.status
    response = await voucher_action(client, f"{URL}/{draft_voucher.id}/audit", headers=auth_headers_user2)
    assert response.status_code == 409
    reason = {"creator": "制单人", "document": "原始凭证", "account": "科目", "auxiliary": "辅助核算"}
    assert reason[missing] in response.json()["error"]["message"]
    await async_session.refresh(draft_voucher)
    assert draft_voucher.status == previous and draft_voucher.auditor_id is None
