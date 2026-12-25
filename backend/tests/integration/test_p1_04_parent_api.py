from datetime import date, datetime, timezone
from decimal import Decimal as D

from app.models.account import Account
from app.models.period import AccountBalance
from app.models.voucher import Voucher, VoucherEntry


async def test_all_descendants_direct_history_and_date_filter(
    async_session, client, auth_headers, test_period, test_user, test_expense_account,
):
    async def add(code, level, parent=None):
        acct = Account(code=code, name=code, type="asset", dc_type="D", level=level,
                       parent_id=parent.id if parent else None, is_enabled=level != 3)
        async_session.add(acct)
        await async_session.flush()
        return acct

    parent = await add("1002", 1)
    branch = await add("100201", 2, parent)
    deep = await add("10020101", 3, branch)
    other = await add("100202", 2, parent)
    unrelated = await add("100299", 1)
    for day, account, amount, opening in [
        (1, parent, 5, 30), (2, deep, 160, 40), (3, other, 90, -20), (4, unrelated, 900, 0),
    ]:
        async_session.add(AccountBalance(
            period_id=test_period.id, account_id=account.id,
            opening_debit=max(opening, 0), opening_credit=max(-opening, 0),
            current_debit=amount, current_credit=0, closing_debit=amount+opening, closing_credit=0,
        ))
        v = Voucher(voucher_no=f"GL-{day}", date=date(2026, 6, day), period_id=test_period.id,
                    creator_id=test_user.id, source="manual", status="posted",
                    posted_at=datetime.now(timezone.utc))
        v.entries = [
            VoucherEntry(row_number=1, account_id=account.id, debit_amount=amount,
                         credit_amount=0, summary="子科目"),
            VoucherEntry(row_number=2, account_id=test_expense_account.id, credit_amount=amount,
                         debit_amount=0, summary="对方科目"),
        ]
        async_session.add(v)
    await async_session.commit()

    async def get(route, **params):
        result = await client.get("/api/v1/reports/"+route,
                                  params={"period_id": str(test_period.id), **params},
                                  headers=auth_headers)
        assert result.status_code == 200, result.text
        return result.json()

    gl = await get("general-ledger", account_id=str(parent.id))
    detail = await get(f"detail-ledger/{parent.id}")
    for ledger in (gl, detail):
        assert D(ledger["opening_balance"]) == 50 and D(ledger["closing_balance"]) == 305
        assert [r["account_code"] for r in ledger["rows"]] == ["1002", "10020101", "100202"]
    ranged = await get(f"detail-ledger/{parent.id}", date_from="2026-06-03", date_to="2026-06-03")
    assert D(ranged["opening_balance"]) == 215 and D(ranged["current_debit"]) == 90
    assert D(ranged["closing_balance"]) == 305
    leaf = await get("general-ledger", account_id=str(deep.id))
    assert len(leaf["rows"]) == 1 and D(leaf["closing_balance"]) == 200
