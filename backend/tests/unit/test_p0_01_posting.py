"""Posting must use the locked status and commit every movement together."""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from tests.review import voucher_action
from app.api.v1.vouchers import get_voucher, post_voucher, unaudit_voucher
from app.models.auxiliary import Department, EntryAuxiliary
from app.models.period import AccountBalance
from app.models.voucher import Voucher


async def test_retry_preserves_original_posting(async_session, audited_voucher, test_user):
    voucher_id = audited_voucher.id
    preview = await get_voucher(voucher_id, async_session, test_user)
    if_match = f'"{preview.review_version}"'
    first = await post_voucher(voucher_id, async_session, test_user, if_match=if_match)
    assert first.status == "posted"
    assert first.posted_at is not None
    stored_time = await async_session.scalar(select(Voucher.posted_at).where(Voucher.id == voucher_id))

    with pytest.raises(HTTPException) as error:
        await post_voucher(voucher_id, async_session, test_user, if_match=if_match)
    assert error.value.status_code == 409
    assert audited_voucher.posted_at == stored_time

    balances = (await async_session.scalars(select(AccountBalance))).all()
    assert len(balances) == len(first.entries) == 2
    assert {
        b.account_id: (b.current_debit, b.current_credit, b.closing_debit, b.closing_credit)
        for b in balances
    } == {
        e.account_id: (e.debit_amount, e.credit_amount, e.debit_amount, e.credit_amount)
        for e in first.entries
    }


@pytest.mark.parametrize("transition", [post_voucher, unaudit_voucher])
async def test_stale_audited_object_cannot_overwrite_post(
    async_session, audited_voucher, test_user, transition,
):
    # Keep the old instance cached, as if another writer committed while we waited.
    await async_session.execute(
        update(Voucher)
        .where(Voucher.id == audited_voucher.id)
        .values(status="posted", posted_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    await async_session.commit()
    assert audited_voucher.status == "audited"

    with pytest.raises(HTTPException) as error:
        await transition(audited_voucher.id, async_session, test_user)
    assert error.value.status_code == 409
    assert audited_voucher.status == "posted"
    assert await async_session.scalar(select(AccountBalance)) is None


async def test_audited_with_posting_timestamp_cannot_post_again(
    async_session, audited_voucher, test_user,
):
    audited_voucher.posted_at = datetime.now(timezone.utc)
    await async_session.commit()

    with pytest.raises(HTTPException) as error:
        await post_voucher(audited_voucher.id, async_session, test_user)
    assert error.value.status_code == 409
    assert await async_session.scalar(select(AccountBalance)) is None


async def test_failed_movement_rolls_back_status_and_balances(
    async_session, audited_voucher, test_user, monkeypatch,
):
    voucher_id = audited_voucher.id
    apply_movement = AccountBalance.apply_movement

    def fail_second_movement(balance, debit, credit):
        if credit:
            raise RuntimeError("credit failed")
        apply_movement(balance, debit, credit)

    preview = await get_voucher(voucher_id, async_session, test_user)
    if_match = f'"{preview.review_version}"'
    with monkeypatch.context() as patch:
        patch.setattr(AccountBalance, "apply_movement", fail_second_movement)
        with pytest.raises(RuntimeError, match="credit failed"):
            await post_voucher(voucher_id, async_session, test_user, if_match=if_match)
        # The request dependency rolls back on exceptions.
        await async_session.rollback()

    stored = await async_session.get(Voucher, voucher_id)
    assert stored.status == "audited"
    assert stored.posted_at is None
    assert await async_session.scalar(select(AccountBalance)) is None
    retry = await post_voucher(voucher_id, async_session, test_user, if_match=if_match)
    assert retry.status == "posted"


async def test_transition_responses_keep_auxiliary_details(
    client, async_session, auth_headers, auth_headers_user2, audited_voucher,
):
    department = Department(code="D01", name="财务部")
    async_session.add(EntryAuxiliary(
        entry_id=audited_voucher.entries[0].id, aux_type="部门", department=department,
    ))
    await async_session.commit()
    url = f"/api/v1/vouchers/{audited_voucher.id}"
    for action, headers, state in (
        ("unaudit", auth_headers, "draft"),
        ("submit", auth_headers, "submitted"),
        ("audit", auth_headers_user2, "audited"),
        ("post", auth_headers, "posted"),
    ):
        response = await voucher_action(client, f"{url}/{action}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == state
        auxiliary, = response.json()["entries"][0]["auxiliaries"]
        assert auxiliary["department"] == {"id": str(department.id), "name": department.name}
