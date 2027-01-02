"""Posted subledger openings, period activity and reproducible aging cutoffs."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from tests.review import voucher_action
from app.models.account import Account
from app.models.auxiliary import Counterparty, Department, EntryAuxiliary
from app.models.period import AccountBalance, OpeningDetail, Period
from app.models.voucher import Voucher, VoucherEntry


async def test_auxiliary_opening_and_historical_cutoff(
    client, async_session, auth_headers, auth_headers_user2, test_period, test_accounts,
):
    cash, _, payable = test_accounts
    receivable = Account(code="1122", name="应收账款", level=1, type="asset", dc_type="D",
                         aux_types=["单位"])
    payable.aux_types = ["单位"]
    customer, other = [Counterparty(code=f"C{i}", name=f"客户{i}") for i in (1, 2)]
    async_session.add_all([receivable, customer, other])
    await async_session.commit()
    base = f"/api/v1/auxiliaries/counterparties/{customer.id}"
    ar = {"account_id": str(receivable.id)}

    async def query(endpoint, **params):
        result = await client.get(f"{base}/{endpoint}", headers=auth_headers, params=params)
        assert result.status_code == 200, result.text
        return result.json()

    async def approve(vid):
        for action, headers in [("submit", auth_headers), ("audit", auth_headers_user2),
                                ("post", auth_headers)]:
            response = await voucher_action(client, f"/api/v1/vouchers/{vid}/{action}", headers=headers)
            assert response.status_code == 200, response.text

    async def post(period, day, amount, account=receivable, party=customer, draft=False):
        result = await client.post("/api/v1/vouchers", headers=auth_headers, json={
            "period_id": str(period.id), "date": day, "entries": [
                {"row_number": 1, "account_id": str(account.id), "summary": "往来",
                 "debit_amount": max(amount, 0), "credit_amount": max(-amount, 0),
                 "auxiliaries": [{"aux_type": "单位", "counterparty_id": str(party.id)}]},
                {"row_number": 2, "account_id": str(cash.id), "summary": "收付",
                 "debit_amount": max(-amount, 0), "credit_amount": max(amount, 0)},
            ],
        })
        assert result.status_code == 201, result.text
        vid = result.json()["id"]
        if not draft:
            await approve(vid)
        return vid

    first_id = await post(test_period, "2026-06-01", 1000)
    await post(test_period, "2026-06-02", 800, party=other)
    await post(test_period, "2026-06-03", -270, account=payable)
    result = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert result.status_code == 200, result.text
    july = await async_session.scalar(select(Period).where(Period.year == 2026, Period.month == 7))
    previous = await query("aging", as_of_date="2026-06-30", **ar)
    assert Decimal(previous["total_amount"]) == 1000
    receipt_id = await post(july, "2026-07-10", -400)
    await post(july, "2026-07-11", 30, draft=True)
    assert await query("aging", as_of_date="2026-06-30", **ar) == previous
    today = await query("aging", as_of_date="2026-07-10", **ar)
    assert "先进先出" in today["basis"]
    assert today["total_count"] == 2 and Decimal(today["total_amount"]) == 600
    assert [Decimal(b["amount"]) for b in today["buckets"]] == [0, 600, 0, 0, 0]

    ledger = await query("ledger", period_id=str(july.id), **ar)
    assert ledger["start_period_id"] == ledger["period_id"] == str(july.id)
    assert [Decimal(ledger[f]) for f in ("opening_balance", "total_debit", "total_credit",
                                         "closing_balance")] == [1000, 0, 400, 600]
    row, = ledger["rows"]
    assert Decimal(row["balance"]) == Decimal(row["account_balance"]) == 600
    combined = await query("ledger", period_id=str(july.id))
    assert Decimal(combined["closing_balance"]) == 330
    assert [Decimal(a["closing_balance"]) for a in combined["accounts"]] == [600, -270]
    assert Decimal(combined["rows"][0]["account_balance"]) == 600

    invoice_id = await post(july, "2026-07-12", 200)
    reversal = await client.post(
        f"/api/v1/vouchers/{invoice_id}/reverse", headers=auth_headers,
    )
    assert reversal.status_code == 201, reversal.text
    assert Decimal((await query("aging", as_of_date="2026-07-12", **ar))["total_amount"]) == 800
    await approve(reversal.json()["id"])
    after = await query("aging", as_of_date="2026-07-12", **ar)
    assert [Decimal(b["amount"]) for b in after["buckets"]] == [0, 600, 0, 0, 0]
    assert after["total_count"] == 4
    history = await query("ledger", start_period_id=str(test_period.id), period_id=str(july.id), **ar)
    assert [row["voucher_id"] for row in history["rows"]] == [
        first_id, receipt_id, invoice_id, reversal.json()["id"],
    ]
    assert [Decimal(row["balance"]) for row in history["rows"]] == [1000, 600, 800, 600]
    assert Decimal(history["closing_balance"]) == 600

    for endpoint, params, code in [
        ("ledger", {"period_id": str(uuid4())}, 404),
        ("aging", {"as_of_date": "2026-02-31"}, 400),
    ]:
        failure = await client.get(f"{base}/{endpoint}", params=params, headers=auth_headers)
        assert failure.status_code == code


async def test_cross_year_auxiliary_ledger_by_party_or_department(
    client, async_session, test_accounts, test_user, limited_headers,
):
    cash, expense, payable = test_accounts
    expense.aux_types = payable.aux_types = ["单位", "部门"]
    nov, dec, jan, feb = [
        Period(year=y, month=m, status="closed")
        for y, m in [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
    ]
    party = Counterparty(code="A", name="供应商甲", is_enabled=False)
    sales = Department(code="01", name="销售部")
    support = Department(code="02", name="支持部")
    async_session.add_all([nov, dec, jan, feb, party, sales, support])
    await async_session.flush()
    async_session.add_all([
        OpeningDetail(period_id=nov.id, account_id=payable.id, line_no=1, amount=-100,
                      original_date=date(2025, 10, 1), counterparty_id=party.id, department_id=sales.id),
        # A legacy unallocated opening must produce a warning but no extra balance.
        AccountBalance(period_id=nov.id, account_id=expense.id, opening_debit=500),
    ])

    def transaction(month, number, account, amount, dept, deleted=False):
        voucher = Voucher(
            voucher_no=number, date=date(month.year, month.month, 5), period_id=month.id,
            creator_id=test_user.id, status="posted", deleted_at=datetime.now(timezone.utc) if deleted else None,
        )
        voucher.entries = [
            VoucherEntry(
                row_number=1, account_id=account.id, summary="往来", account_name_snapshot="历史名称",
                debit_amount=max(amount, 0), credit_amount=max(-amount, 0),
                auxiliaries=[
                    EntryAuxiliary(aux_type="部门", department_id=dept.id),
                    EntryAuxiliary(aux_type="单位", counterparty_id=party.id),
                ],
            ),
            VoucherEntry(row_number=2, account_id=cash.id, summary="收付",
                         debit_amount=max(-amount, 0), credit_amount=max(amount, 0)),
        ]
        async_session.add(voucher)
        return voucher

    transaction(nov, "11", payable, -40, sales)
    payment = transaction(dec, "12", payable, 70, sales)
    fee = transaction(jan, "01", expense, 30, support)
    transaction(jan, "02", expense, 900, support, deleted=True)
    transaction(feb, "03", payable, -300, sales)
    await async_session.commit()
    headers = await limited_headers("ledger:read")

    async def read(entity, **params):
        response = await client.get(f"/api/v1/auxiliaries/{entity}/ledger", headers=headers, params={
            "start_period_id": str(dec.id), "period_id": str(jan.id), **params,
        })
        assert response.status_code == 200, response.text
        return response.json()

    data = await read(f"counterparties/{party.id}")
    assert data["start_period_id"] == str(dec.id) and data["period_id"] == str(jan.id)
    assert expense.code in data["opening_warning"]
    assert [Decimal(data[k]) for k in ("opening_balance", "total_debit", "total_credit", "closing_balance")] == [
        -140, 100, 0, -40,
    ]
    assert [r["voucher_id"] for r in data["rows"]] == [str(payment.id), str(fee.id)]
    assert [Decimal(r["balance"]) for r in data["rows"]] == [-70, -40]
    assert [Decimal(r["account_balance"]) for r in data["rows"]] == [-70, 30]
    assert data["rows"][0]["account_name"] == "历史名称"
    department = await read(f"departments/{sales.id}")
    assert department["rows"] == data["rows"][:1]
    assert Decimal(department["closing_balance"]) == -70
    account = await read(f"counterparties/{party.id}", account_id=str(payable.id))
    assert account["rows"] == department["rows"] and account["opening_warning"] is None


async def test_auxiliary_range_permissions_and_invalid_periods(client, async_session, limited_headers, test_period):
    dept = Department(code="01", name="销售部")
    august = Period(year=2026, month=8)
    async_session.add_all([dept, august])
    await async_session.commit()
    endpoint = f"/api/v1/auxiliaries/departments/{dept.id}/ledger"
    reader = await limited_headers("ledger:read")
    reporter = await limited_headers("report:read", "aux:manage")
    june_id, august_id = str(test_period.id), str(august.id)
    for user, first, last, status in [
        (reporter, june_id, june_id, 403),
        (reader, str(uuid4()), june_id, 404),
        (reader, august_id, june_id, 400),
        (reader, june_id, august_id, 400),
    ]:
        response = await client.get(endpoint, headers=user, params={"start_period_id": first, "period_id": last})
        assert response.status_code == status, response.text
    missing = await client.get(endpoint, headers=reader, params={"start_period_id": june_id})
    assert missing.status_code == 422

    july = Period(year=2026, month=7, status="open")
    async_session.add(july)
    await async_session.commit()
    provisional = await client.get(endpoint, headers=reader, params={
        "start_period_id": june_id, "period_id": str(july.id),
    })
    assert provisional.status_code == 200
    assert "2026年6月未结账" in provisional.json()["warning"]
