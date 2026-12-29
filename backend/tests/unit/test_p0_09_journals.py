"""Unlinked journals, real voucher links, and account-by-account reconciliation."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.review import voucher_action
from app.models.account import Account
from app.models.cashier import BankJournal, CashJournal
from app.models.period import AccountBalance
from app.models.voucher import Voucher
from app.services.bank_reconciliation import bank_reconciliation_check

CASH = "/api/v1/cash-journals"
BANK = "/api/v1/bank-journals"
RECONCILE = "/api/v1/bank-reconcile"
DAY = "2026-06-15"


def movement(**fields):
    return {"date": DAY, "summary": "收款", "debit": "500.00", **fields}


def scope(account, period):
    return {"period_id": str(period.id), "account_id": str(account.id)}


async def bank_account(session, code="100201"):
    bank = Account(
        code=code, name="银行存款", is_cash=True, level=2, type="asset", dc_type="D",
    )
    session.add(bank)
    await session.commit()
    return bank


async def post_receipt(client, creator, auditor, period, account, other):
    created = await client.post("/api/v1/vouchers", headers=creator, json={
        "period_id": str(period.id), "date": DAY,
        "entries": [
            {"row_number": 1, "account_id": str(account.id), "summary": "收款", "debit_amount": 500},
            {"row_number": 2, "account_id": str(other.id), "summary": "收款", "credit_amount": 500},
        ],
    })
    assert created.status_code == 201, created.text
    url = f"/api/v1/vouchers/{created.json()['id']}"
    submitted = await client.post(f"{url}/submit", headers=creator)
    assert submitted.status_code == 200, submitted.text
    audited = await voucher_action(client, f"{url}/audit", headers=auditor)
    assert audited.status_code == 200, audited.text
    posted = await voucher_action(client, f"{url}/post", headers=creator)
    assert posted.status_code == 200, posted.text
    return posted.json()


async def test_independent_journals_have_no_voucher_or_ledger_side_effects(
    client, auth_headers, async_session, test_period, test_cash_account,
):
    bank = await bank_account(async_session)
    cash_params = scope(test_cash_account, test_period)
    bank_params = scope(bank, test_period)
    cash = await client.post(CASH, params=cash_params, headers=auth_headers, json=movement(
        account_id=cash_params["account_id"], debit="30.01", counterparty="往来单位",
    ))
    assert cash.status_code == 201, cash.text
    assert cash.json()["voucher_id"] is None and cash.json()["voucher_no"] is None
    assert Decimal(cash.json()["balance"]) == Decimal("30.01")

    # Enter an earlier payment after the receipt and use input order for same-day rows.
    earlier = await client.post(CASH, params=cash_params, headers=auth_headers, json=movement(
        account_id=cash_params["account_id"], date="2026-06-01", debit=0, credit="5.25",
    ))
    assert earlier.status_code == 201, earlier.text
    listing = await client.get(CASH, params={**cash_params, "date_from": DAY}, headers=auth_headers)
    assert Decimal(listing.json()["opening_balance"]) == Decimal("-5.25")
    assert Decimal(listing.json()["closing_balance"]) == Decimal("24.76")

    imported = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **bank_params, "rows": [
            movement(debit=0, credit="50.01", serial_no="S2"),
            movement(date="2026-06-01", serial_no="S1"),
            movement(debit="0.02", serial_no="S3"),
        ],
    })
    assert imported.status_code == 200 and imported.json() == {"imported": 3, "errors": []}
    listed = (await client.get(BANK, params=bank_params, headers=auth_headers)).json()
    assert [row["serial_no"] for row in listed["rows"]] == ["S1", "S2", "S3"]
    assert [Decimal(row["balance"]) for row in listed["rows"]] == [
        Decimal("500"), Decimal("449.99"), Decimal("450.01"),
    ]
    assert all(row["voucher_id"] is None and row["voucher_no"] is None for row in listed["rows"])
    assert await async_session.scalar(select(Voucher)) is None
    assert await async_session.scalar(select(AccountBalance)) is None
    assert await async_session.scalar(select(func.count()).select_from(CashJournal)) == 2
    assert await async_session.scalar(select(func.count()).select_from(BankJournal)) == 3


async def test_invalid_rows_and_closed_period_leave_both_journals_empty(
    client, auth_headers, async_session, test_period, test_accounts,
):
    cash, expense, _ = test_accounts
    bank = await bank_account(async_session)

    async def rejected(changes, expected, account=None):
        cash_params = scope(account or cash, test_period)
        bank_params = scope(account or bank, test_period)
        manual = await client.post(CASH, headers=auth_headers, params=cash_params, json={
            "account_id": cash_params["account_id"], **movement(**changes),
        })
        assert manual.status_code == expected, manual.text
        batch = await client.post(f"{BANK}/import", headers=auth_headers, json={
            **bank_params, "rows": [movement(), movement(**changes)],
        })
        assert batch.status_code == expected, batch.text

    for invalid in [
        {"debit": -1}, {"debit": 0}, {"credit": 1}, {"debit": "0.001"},
        {"debit": "NaN"}, {"debit": "10000000000000000"}, {"summary": " "},
        {"serial_no": "s" * 51}, {"counterparty": "x" * 201},
    ]:
        await rejected(invalid, 422)
    await rejected({"date": "2026-05-31"}, 400)
    await rejected({"date": "2025-06-15"}, 400)
    await rejected({"voucher_id": str(uuid4())}, 400)
    await rejected({}, 400, expense)
    cash.is_enabled = False
    await async_session.commit()
    await rejected({}, 400, cash)
    test_period.status = "closed"
    await async_session.commit()
    await rejected({}, 409)
    assert await async_session.scalar(select(CashJournal)) is None
    assert await async_session.scalar(select(BankJournal)) is None


@pytest.mark.parametrize("model", [CashJournal, BankJournal])
async def test_optional_link_keeps_real_voucher_foreign_key(
    engine, async_session, test_period, test_cash_account, model,
):
    if engine.dialect.name == "sqlite":
        await async_session.execute(text("PRAGMA foreign_keys = ON"))
    with pytest.raises(IntegrityError):
        async with async_session.begin_nested():
            async_session.add(model(
                voucher_id=uuid4(), period_id=test_period.id, account_id=test_cash_account.id,
                date=date.fromisoformat(DAY), summary="无效凭证", debit=10, credit=0, balance=10,
            ))
            await async_session.flush()


async def test_cash_link_requires_an_available_posted_entry(
    client, auth_headers, async_session, test_cash_account, test_period, draft_voucher, posted_voucher,
):
    params = scope(test_cash_account, test_period)

    async def save(voucher, credit):
        return await client.post(CASH, headers=auth_headers, params=params, json=movement(
            account_id=params["account_id"], debit=0, credit=credit, voucher_id=str(voucher.id),
        ))

    await async_session.commit()
    assert (await save(draft_voucher, 5000)).status_code == 400
    assert (await save(posted_voucher, 4999)).status_code == 409
    valid = await save(posted_voucher, 5000)
    assert valid.status_code == 201, valid.text
    assert valid.json()["voucher_no"] == posted_voucher.voucher_no
    assert valid.json()["voucher_id"] == str(posted_voucher.id)
    assert (await save(posted_voucher, 5000)).status_code == 409
    assert await async_session.scalar(select(func.count()).select_from(CashJournal)) == 1
    # Physical cash entries never serve as bank statements.
    assert (await bank_reconciliation_check(async_session, test_period.id))[0] == "pass"


async def test_reconciliation_checks_missing_statements_and_reserves_explicit_links(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
):
    bank = await bank_account(async_session)
    params = scope(bank, test_period)
    voucher = await post_receipt(
        client, auth_headers, auth_headers_user2, test_period, bank, test_accounts[2],
    )

    async def check():
        response = await client.post(RECONCILE, headers=auth_headers, json=params)
        assert response.status_code == 200, response.text
        state, detail = await bank_reconciliation_check(async_session, test_period.id)
        await async_session.commit()
        return response.json(), state, detail

    missing, state, detail = await check()
    assert Decimal(missing["reconciled_balance"]) == 500 and len(missing["voucher_only"]) == 1
    assert state == "warn" and bank.code in detail and "500.00" in detail

    uploaded = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **params, "rows": [movement(date="2026-06-18")],
    })
    assert uploaded.status_code == 200, uploaded.text
    automatic, state, _ = await check()
    assert len(automatic["matched"]) == 1 and state == "pass"
    assert Decimal(automatic["reconciled_balance"]) == 0

    # A later explicit link takes priority over the nearby automatic match.
    uploaded = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **params, "rows": [
            movement(date="2026-06-25", voucher_no=voucher["voucher_no"]),
            movement(debit=0, credit=500),
        ],
    })
    assert uploaded.status_code == 200, uploaded.text
    resolved, state, detail = await check()
    assert resolved["matched"][0]["date"] == "2026-06-25"
    assert Decimal(resolved["reconciled_balance"]) == 0 and state == "warn"
    assert len(resolved["bank_only"]) == 2 and "仅银行 2 笔" in detail
    assert not resolved["voucher_only"]
    listed = (await client.get(BANK, params=params, headers=auth_headers)).json()
    assert [row["voucher_id"] for row in listed["rows"]] == [None, None, voucher["id"]]
    assert await async_session.scalar(select(func.count()).select_from(Voucher)) == 1


async def test_opposite_bank_differences_cannot_cancel_between_accounts(
    client, auth_headers, auth_headers_user2, async_session, test_period, test_accounts,
):
    a = await bank_account(async_session)
    b = await bank_account(async_session, "100202")
    await post_receipt(client, auth_headers, auth_headers_user2, test_period, a, test_accounts[2])
    uploaded = await client.post(f"{BANK}/import", headers=auth_headers, json={
        **scope(b, test_period), "rows": [movement()],
    })
    assert uploaded.status_code == 200
    a.is_enabled = False
    await async_session.commit()
    state, detail = await bank_reconciliation_check(async_session, test_period.id)
    assert state == "warn" and a.code in detail and b.code in detail
    assert " 500.00 " in detail and " -500.00 " in detail


async def test_migration_refuses_destructive_downgrade(
    engine, client, auth_headers, test_period, test_cash_account, async_session,
):
    if engine.dialect.name != "postgresql":
        pytest.skip("Alembic downgrade guard requires PostgreSQL")
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = run_path(str(
        Path(__file__).resolve().parents[2] / "alembic/versions/005_optional_journal_vouchers.py"
    ))

    def downgrade(connection):
        with Operations.context(MigrationContext.configure(connection)):
            migration["downgrade"]()

    response = await client.post(
        CASH, headers=auth_headers, params=scope(test_cash_account, test_period),
        json=movement(account_id=str(test_cash_account.id)),
    )
    assert response.status_code == 201, response.text
    with pytest.raises(DBAPIError, match="Cannot downgrade 005"):
        async with engine.begin() as connection:
            await connection.run_sync(downgrade)
    assert await async_session.scalar(select(func.count()).select_from(CashJournal)) == 1


@pytest.mark.parametrize("closed", [False, True])
async def test_earlier_journal_entry_preserves_later_activity(
    client, async_session, auth_headers, test_period, test_cash_account, closed,
):
    from app.models.period import Period

    july = Period(year=2026, month=7, status="open")
    async_session.add(july)
    await async_session.commit()

    async def record(period, day, amount):
        return await client.post(
            CASH, params=scope(test_cash_account, period), headers=auth_headers,
            json=movement(account_id=str(test_cash_account.id), date=day, debit=amount),
        )

    assert (await record(july, "2026-07-01", 30)).status_code == 201
    if closed:
        july.status = "closed"
        await async_session.commit()
    response = await record(test_period, "2026-06-10", 100)
    assert response.status_code == (409 if closed else 201), response.text
    result = await client.get(CASH, params=scope(test_cash_account, july), headers=auth_headers)
    data = result.json()
    assert Decimal(data["opening_balance"]) == (0 if closed else 100)
    assert Decimal(data["closing_balance"]) == (30 if closed else 130)
    assert Decimal(data["rows"][0]["debit"]) == 30
    assert await async_session.scalar(select(func.count()).select_from(CashJournal)) == (1 if closed else 2)
