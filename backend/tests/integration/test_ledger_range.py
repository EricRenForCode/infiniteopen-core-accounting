"""Cross-year reports against the isolated integration database."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from app.models.account import Account
from app.models.period import AccountBalance, Period
from app.models.voucher import Voucher, VoucherEntry

URL = "/api/v1/reports/ledger-range"


def _params(start, end, mode="balance", **kwargs):
    return dict(from_period_id=str(start.id), to_period_id=str(end.id), mode=mode, **kwargs)


async def _read(client, headers, params):
    response = await client.get(URL, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _snapshot(period, account, opening, debit, credit):
    closing = opening + debit - credit
    return AccountBalance(
        period_id=period.id, account_id=account.id,
        opening_debit=max(0, opening), opening_credit=max(0, -opening),
        current_debit=debit, current_credit=credit,
        closing_debit=max(0, closing), closing_credit=max(0, -closing),
    )


@pytest.fixture
async def books(async_session, test_accounts, test_user):
    parent, _, liability = test_accounts
    dec = Period(year=2025, month=12, status="closed")
    jan = Period(year=2026, month=1, status="open")
    branch = Account(code="100101", name="停用分支", type="asset", level=2, dc_type="D",
                     parent=parent, is_enabled=False)
    leaf = Account(code="8099", name="更名后", type="asset", level=3, dc_type="D",
                   parent=branch, is_enabled=False)
    unrelated = Account(code="100199", name="无关", type="asset", level=1, dc_type="D",
                        is_enabled=False)
    async_session.add_all([jan, dec, branch, leaf, unrelated])
    await async_session.flush()
    for period, account, opening, debit, credit in [
        (dec, parent, 15, 5, 0), (dec, leaf, 10, 50, 0), (dec, liability, -25, 0, 55),
        (jan, parent, 20, 0, 0), (jan, leaf, 60, 0, 50), (jan, liability, -80, 50, 0),
    ]:
        async_session.add(_snapshot(period, account, opening, debit, credit))

    for period, number, dr, cr, amount, status, deleted in [
        (jan, "A", liability, leaf, 50, "posted", False),
        (dec, "B", leaf, liability, 50, "reversed", False),
        (dec, "A", parent, liability, 5, "posted", False),
        (jan, "B", parent, liability, 600, "draft", False),
        (jan, "C", parent, liability, 900, "posted", True),
        (dec, "C", unrelated, liability, 700, "audited", False),
    ]:
        v = Voucher(date=date(period.year, period.month, 5), period_id=period.id,
                    voucher_no=f"{period.year}-{number}", creator_id=test_user.id,
                    status=status, deleted_at=datetime.now(timezone.utc) if deleted else None)
        v.entries = [
            VoucherEntry(row_number=2, account_id=cr.id, credit_amount=amount, summary="贷方"),
            VoucherEntry(row_number=1, account_id=dr.id, debit_amount=amount, summary="借方",
                         account_name_snapshot="历史名称" if dr == leaf else None),
        ]
        async_session.add(v)
    await async_session.commit()
    return dec, jan, parent, leaf, liability


async def test_snapshot_rollup_and_signed_boundaries(client, books, limited_headers):
    dec, jan, parent, leaf, liability = books
    headers = await limited_headers("report:read")
    result = await _read(client, headers, _params(dec, jan))
    assert result["entries"] == [] and result["total"] == 0 and result["warning"] is None
    assert [(m["year"], m["month"], m["status"], m["debit"], m["credit"], m["closing"])
            for m in result["months"]] == [
        (2025, 12, "closed", "55.00", "55.00", "0.00"),
        (2026, 1, "open", "50.00", "50.00", "0.00"),
    ]
    accounts = {r["code"]: r for r in result["accounts"]}
    assert "100199" not in accounts
    assert accounts[leaf.code]["parent_id"] == accounts["100101"]["id"]
    assert accounts["100101"]["closing"] == "10.00"
    assert [accounts[parent.code][k] for k in ("opening", "debit", "credit", "closing")] == [
        "25.00", "55.00", "50.00", "30.00",
    ]
    assert accounts[liability.code]["opening"] == "-25.00"
    assert accounts[liability.code]["closing"] == "-30.00"


async def test_subtree_and_chronological_pages(client, books, limited_headers):
    dec, jan, parent, _, liability = books
    headers = await limited_headers("ledger:read")
    query = _params(dec, jan, "general", account_id=str(parent.id))
    gl = await _read(client, headers, query)
    assert gl["accounts"] == gl["entries"] == [] and gl["total"] == 0
    assert gl["warning"] is None
    assert [(r["opening"], r["debit"], r["credit"], r["closing"]) for r in gl["months"]] == [
        ("25.00", "55.00", "0.00", "80.00"), ("80.00", "0.00", "50.00", "30.00"),
    ]
    other = await _read(client, headers, {**query, "account_id": str(liability.id)})
    assert other["months"][0]["closing"] == "-80.00"
    detail = await _read(client, headers, {**query, "mode": "detail"})
    assert detail["months"] == gl["months"] and detail["total"] == 3
    assert [r["name"] for r in detail["entries"]] == [parent.name, "历史名称", "更名后"]
    assert [r["row_number"] for r in detail["entries"]] == [1, 1, 2]
    journal = _params(dec, jan, "journal", page_size=3)
    pages = [await _read(client, headers, {**journal, "page": page}) for page in (1, 2, 3)]
    assert all(p["total"] == 6 for p in pages) and pages[2]["entries"] == []
    assert [m["credit"] for m in pages[0]["months"]] == ["55.00", "50.00"]
    assert [(e["voucher_no"], e["row_number"]) for p in pages for e in p["entries"]] == [
        (no, line) for no in ["2025-A", "2025-B", "2026-A"] for line in [1, 2]
    ]


async def test_permissions_and_invalid_ranges(client, limited_headers, test_period, async_session):
    ledger = await limited_headers("ledger:read")
    report = await limited_headers("report:read")
    later = Period(year=2026, month=8)
    async_session.add(later)
    await async_session.commit()
    base = _params(test_period, test_period)
    for mode in ("general", "detail", "journal"):
        response = await client.get(URL, headers=report, params={**base, "mode": mode})
        assert response.status_code == 403
    assert (await client.get(URL, headers=ledger, params=base)).status_code == 403
    for headers, params, status in [
        (ledger, {**base, "mode": "general"}, 400),
        (ledger, {**base, "mode": "detail", "account_id": str(uuid4())}, 404),
        (report, {**base, "to_period_id": str(uuid4())}, 404),
        (report, _params(test_period, later), 400),
        (report, _params(later, test_period), 400),
        (report, {**base, "page": 0}, 422),
        (report, {**base, "page_size": 101}, 422),
        (report, {**base, "mode": "unknown"}, 422),
    ]:
        response = await client.get(URL, headers=headers, params=params)
        assert response.status_code == status, response.text
    single = await _read(client, report, base)
    assert single["months"][0]["period_id"] == str(test_period.id)
    assert single["warning"] is None


async def test_prior_open_and_offsetting_discontinuities(client, async_session, books, auth_headers):
    dec, jan, _, _, _ = books
    dec.status = "open"
    feb = Period(year=2026, month=2, status="open")
    async_session.add(feb)
    await async_session.commit()
    for mode in ("balance", "journal"):
        data = await _read(client, auth_headers, _params(jan, feb, mode))
        assert "2025年12月未结账" in data["warning"]
        assert "期初余额不一致" in data["warning"]
        assert data["months"][0]["closing"] == data["months"][1]["opening"] == "0.00"
    jan.status = "closed"
    await async_session.commit()
    after_reopen = await _read(client, auth_headers, _params(jan, jan))
    assert "2025年12月未结账" in after_reopen["warning"]


async def test_156_months_bounded_queries(client, engine, async_session, auth_headers):
    periods = [Period(year=year, month=month, status="closed")
               for year in range(2014, 2027) for month in range(1, 13)]
    async_session.add_all(periods)
    await async_session.commit()
    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        data = await _read(client, auth_headers, _params(periods[0], periods[-1]))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert [m["period_id"] for m in data["months"]] == [str(p.id) for p in periods]
    assert len(statements) <= 7
    assert all(s.lstrip().upper().startswith("SELECT") for s in statements)


async def test_signed_historical_lines_without_snapshot(
    engine, async_session, client, auth_headers, posted_voucher, test_period,
):
    if engine.dialect.name != "sqlite":
        pytest.skip("SQLite-only simulation of historical red entries")
    # The normal voucher editor accepts positive amounts only. Simulate a
    # pre-existing import without relaxing the application's write constraints.
    await async_session.execute(text("PRAGMA ignore_check_constraints = ON"))
    try:
        for line in posted_voucher.entries:
            line.debit_amount = -line.debit_amount
            line.credit_amount = -line.credit_amount
        await async_session.flush()
    finally:
        await async_session.execute(text("PRAGMA ignore_check_constraints = OFF"))
    await async_session.commit()
    data = await _read(client, auth_headers, _params(test_period, test_period, "journal"))
    assert data["entries"][0]["debit"] == data["entries"][1]["credit"] == "-5000.00"
    assert data["months"][0]["debit"] == "-5000.00"
