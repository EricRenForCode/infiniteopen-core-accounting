"""P0-11 — all writers share one numeric monthly sequence."""

import asyncio
from datetime import date
from io import BytesIO
from uuid import UUID

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select, text, update

from tests.review import voucher_action
from app.models.original_document import OriginalDocument
from app.models.period import CarryTemplate, Period
from app.models.system_param import SystemParam
from app.models.voucher import Voucher


VOUCHERS = "/api/v1/vouchers"
STEM = "JZ-2026-06-"


def _payload(period, accounts):
    cash, expense, _ = accounts
    return {
        "period_id": str(period.id), "date": "2026-06-15",
        "entries": [
            {"row_number": 1, "account_id": str(expense.id), "summary": "支出", "debit_amount": 10},
            {"row_number": 2, "account_id": str(cash.id), "summary": "付款", "credit_amount": 10},
        ],
    }


async def _create(client, headers, period, accounts):
    result = await client.post(VOUCHERS, headers=headers, json=_payload(period, accounts))
    assert result.status_code == 201, result.text
    return result.json()


async def _seed(db, period, user, numbers, prefix="JZ"):
    setting = await db.scalar(select(SystemParam).where(SystemParam.key == "voucher_no_prefix"))
    if setting:
        setting.value = prefix
    else:
        db.add(SystemParam(key="voucher_no_prefix", value=prefix))
    for number in numbers:
        db.add(Voucher(
            voucher_no=number, date=date(period.year, period.month, 1), period_id=period.id,
            creator_id=user.id, source="import", status="draft",
        ))
    await db.commit()


async def _document(db, user, issue_date=date(2026, 6, 12)):
    document = OriginalDocument(
        file_name="receipt.pdf", storage_key="test.pdf", content_type="application/pdf",
        uploader_id=user.id, status="recognized", issue_date=issue_date,
        recognized_fields={"suggested_entries": [
            {"account_code": "6602", "debit_amount": 10},
            {"account_code": "1001", "credit_amount": 10},
        ]},
    )
    db.add(document)
    await db.commit()
    return document


def _document_url(document):
    return f"/api/v1/original-documents/{document.id}/create-voucher-draft"


async def _import(client, headers, period, numbers):
    book = Workbook()
    sheet = book.active
    sheet.append(["voucher_no", "date", "account_code", "summary", "debit_amount", "credit_amount"])
    for number in numbers:
        sheet.append([number, "2026-06-15", "6602", "支出", 10, 0])
        sheet.append([number, "2026-06-15", "1001", "付款", 0, 10])
    buffer = BytesIO()
    book.save(buffer)
    response = await client.post(
        f"{VOUCHERS}/import", headers=headers, params={"period_id": str(period.id)},
        files={"file": ("month.xlsx", buffer.getvalue())},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_after_importing_one_thousand_drafts_new_numbers_never_reuse_deleted_numbers(
    client, auth_headers, test_period, test_accounts,
):
    result = await _import(client, auth_headers, test_period, (f"{STEM}{i:03d}" for i in range(1, 1001)))
    assert result == {"imported": 1000, "skipped": 0, "errors": []}
    voucher = await _create(client, auth_headers, test_period, test_accounts)
    assert voucher["voucher_no"] == STEM + "1001"
    deleted = await client.delete(f"{VOUCHERS}/{voucher['id']}", headers=auth_headers)
    assert deleted.status_code == 200
    duplicate = await _import(client, auth_headers, test_period, [voucher["voucher_no"]])
    assert (duplicate["imported"], duplicate["skipped"]) == (0, 1)
    assert "已存在" in duplicate["errors"][0]["error"]
    assert (await _create(client, auth_headers, test_period, test_accounts))["voucher_no"] == STEM + "1002"


async def test_prefix_and_numeric_suffix_are_literal_and_global(
    client, auth_headers, async_session, test_user, test_period, test_accounts,
):
    prefix = "记_%"
    stem = f"{prefix}-2026-06-"
    may = Period(year=2026, month=5, status="open")
    async_session.add(may)
    await async_session.commit()
    # Even a manually assigned number in a different period can occupy the
    # globally unique namespace. Longer text and wildcard lookalikes cannot.
    await _seed(async_session, may, test_user, [
        stem + "003", stem + "00042", stem + "X-777", stem + "999A", stem + "XYZ",
        "记AA-2026-06-666", "记_%-2026-07-800", "JZ-2026-06-900",
    ], prefix)
    draft = await _create(client, auth_headers, test_period, test_accounts)
    assert draft["voucher_no"] == stem + "043"


@pytest.mark.parametrize("prefix, suffix", [("ABCDEFGH", "999"), ("ABCDEFGHI", None), ("A", "9999999999")])
async def test_number_length_exhaustion_is_a_controlled_conflict(
    client, auth_headers, async_session, test_user, test_period, test_accounts, prefix, suffix,
):
    stem = f"{prefix}-2026-06-"
    numbers = [stem + suffix] if suffix else []
    await _seed(async_session, test_period, test_user, numbers, prefix)
    rejected = await client.post(VOUCHERS, headers=auth_headers, json=_payload(test_period, test_accounts))
    assert rejected.status_code == 409, rejected.text
    assert "20" in rejected.json()["error"]["message"]
    assert list(await async_session.scalars(select(Voucher.voucher_no))) == numbers


async def test_twenty_characters_are_valid(
    client, auth_headers, async_session, test_user, test_period, test_accounts,
):
    await _seed(async_session, test_period, test_user, [], "ABCDEFGH")
    voucher = await _create(client, auth_headers, test_period, test_accounts)
    assert voucher["voucher_no"] == "ABCDEFGH-2026-06-001"


async def test_create_reverse_document_and_two_templates_use_the_same_sequence(
    client, auth_headers, auth_headers_user2, async_session, test_user, test_period, test_accounts,
):
    prefix, stem = "记字", "记字-2026-06-"
    await _seed(async_session, test_period, test_user, [stem + "998", stem + "Z"], prefix)
    cash, expense, payable = test_accounts
    templates = [
        CarryTemplate(name="结转", rules={"from_accounts": [str(source.id)], "to_account": str(target.id)})
        for source, target in ((expense, payable), (payable, cash))
    ]
    async_session.add_all([*templates, Period(year=2026, month=5, status="closed")])
    document = await _document(async_session, test_user, date(2026, 5, 20))
    manual = await _create(client, auth_headers, test_period, test_accounts)
    assert manual["voucher_no"] == stem + "999"
    for action, headers in [("submit", auth_headers), ("audit", auth_headers_user2), ("post", auth_headers)]:
        response = await voucher_action(client, f"{VOUCHERS}/{manual['id']}/{action}", headers=headers)
        assert response.status_code == 200, response.text
    reverse = await client.post(f"{VOUCHERS}/{manual['id']}/reverse", headers=auth_headers)
    assert reverse.status_code == 201, reverse.text
    assert reverse.json()["voucher_no"] == stem + "1000"

    unconfirmed = await client.post(_document_url(document), headers=auth_headers)
    assert unconfirmed.status_code == 409, unconfirmed.text
    from_document = await client.post(_document_url(document), headers=auth_headers, json={
        "issue_date": "2026-05-20", "period_id": str(test_period.id),
        "voucher_date": "2026-06-01", "confirm_date_change": True,
    })
    assert from_document.status_code == 201, from_document.text
    assert from_document.json()["voucher_no"] == stem + "1001"
    draft = await async_session.get(Voucher, UUID(from_document.json()["voucher_id"]))
    assert draft.period_id == test_period.id and draft.date == date(2026, 6, 1)
    assert document.issue_date == date(2026, 5, 20)

    carried = await client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
        "period_id": str(test_period.id), "template_ids": [str(t.id) for t in templates],
    })
    assert carried.status_code == 200, carried.text
    assert [row["voucher_no"] for row in carried.json()["details"]] == [stem + "1002", stem + "1003"]


async def test_closed_period_without_open_fallback_leaves_document_unlinked(
    client, auth_headers, async_session, test_user, test_period, test_accounts,
):
    test_period.status = "closed"
    document = await _document(async_session, test_user)
    response = await client.post(_document_url(document), headers=auth_headers)
    assert response.status_code == 409, response.text
    await async_session.refresh(document)
    assert document.voucher_id is None and document.status == "recognized"
    assert not await async_session.scalar(select(func.count(Voucher.id)))


async def _wait_for_locks(gate, count):
    waiting = text("""
        SELECT count(*) FROM pg_locks
        WHERE locktype = 'relation' AND relation = 'periods'::regclass
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND mode = 'RowShareLock' AND cardinality(pg_blocking_pids(pid)) > 0
    """)
    while await gate.scalar(waiting) < count:
        await asyncio.sleep(0.01)


async def test_concurrent_manual_and_document_writers_cross_999_and_link_once(
    engine, client, async_session, auth_headers, auth_headers_user2, test_user, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL sessions and row locks")
    await _seed(async_session, test_period, test_user, [STEM + "998"])
    document = await _document(async_session, test_user)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(select(Period.id).where(Period.id == test_period.id).with_for_update())
            manuals = [
                tasks.create_task(client.post(VOUCHERS, headers=headers, json=_payload(test_period, test_accounts)))
                for headers in (auth_headers, auth_headers_user2)
            ]
            docs = [
                tasks.create_task(client.post(_document_url(document), headers=headers))
                for headers in (auth_headers, auth_headers_user2)
            ]
            await _wait_for_locks(gate, 4)

    assert [task.result().status_code for task in manuals] == [201, 201]
    assert sorted(task.result().status_code for task in docs) == [201, 409]
    numbers = {
        task.result().json()["voucher_no"] for task in manuals + docs if task.result().status_code == 201
    }
    assert numbers == {STEM + suffix for suffix in ["999", "1000", "1001"]}
    linked, = (await async_session.scalars(select(Voucher.id).where(Voucher.source == "document"))).all()
    await async_session.refresh(document)
    assert document.voucher_id == linked


async def test_document_and_carry_recheck_period_after_waiting_for_close(
    engine, client, async_session, auth_headers, test_user, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires independent PostgreSQL sessions and row locks")
    document = await _document(async_session, test_user)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(update(Period).where(Period.id == test_period.id).values(status="closed"))
            draft = tasks.create_task(client.post(_document_url(document), headers=auth_headers))
            carry = tasks.create_task(client.post("/api/v1/carry-forward/execute", headers=auth_headers, json={
                "period_id": str(test_period.id), "template_ids": [str(test_period.id)],
            }))
            await _wait_for_locks(gate, 2)

    assert draft.result().status_code == carry.result().status_code == 409
    await async_session.refresh(document)
    assert document.voucher_id is None
    assert not await async_session.scalar(select(func.count(Voucher.id)))


async def test_cross_period_import_can_claim_number_without_causing_server_error(
    engine, client, async_session, auth_headers, test_user, test_period, test_accounts,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires an uncommitted PostgreSQL unique index entry")
    may = Period(year=2026, month=5, status="open")
    async_session.add(may)
    await async_session.commit()
    # Hold a manual number under May's lock. The June query cannot see it
    # until the import commits, but its INSERT must wait on the unique index.
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with engine.begin() as gate:
            await gate.execute(select(Period.id).where(Period.id == may.id).with_for_update())
            await gate.execute(Voucher.__table__.insert().values(
                voucher_no=STEM + "001", date=date(2026, 5, 15), period_id=may.id,
                creator_id=test_user.id, status="draft", source="import",
            ))
            attempt = tasks.create_task(client.post(
                VOUCHERS, headers=auth_headers, json=_payload(test_period, test_accounts),
            ))
            await _wait_for_locks(gate, 1)
    assert attempt.result().status_code == 409, attempt.result().text
    retry = await _create(client, auth_headers, test_period, test_accounts)
    assert retry["voucher_no"] == STEM + "002"
    assert await async_session.scalar(select(func.count(Voucher.id))) == 2
