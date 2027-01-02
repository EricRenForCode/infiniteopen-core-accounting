"""The model selects periods. The ledger determines reported profit."""

import json
from decimal import Decimal

from sqlalchemy import select

from app.ai import llm_client, nl_query
from app.models.period import Period
from app.models.voucher import VoucherEntry
from tests.integration.test_p0_06_income_api import (
    _amounts, _audit_and_post, _carry, _income, _post, accounts,
)
from tests.integration.test_p0_combined_income_close import annual_book


async def test_nl_profit_matches_income_before_and_after_carry(
    client, auth_headers, auth_headers_user2, test_period, accounts, monkeypatch,
):
    cash, expense, revenue, profit = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [
        (cash, 700), (expense, 300), (revenue, -1000),
    ])

    async def generate(prompt):
        assert "monthly_income.net_profit" in prompt
        return json.dumps({"sql": (
            'SELECT revenue AS "营业收入", net_profit AS "净利润" FROM monthly_income '
            'WHERE year = 2026 AND month = 6'
        )})

    monkeypatch.setattr(nl_query, "invoke_structured", generate)

    async def check():
        report = await _income(client, auth_headers, test_period)
        result = await client.post("/api/v1/ai/query", headers=auth_headers, json={
            "question": "2026年6月的营业收入和净利润是多少？",
        })
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["columns"] == ["营业收入", "净利润"]
        assert body["row_count"] == 1
        assert list(map(Decimal, body["rows"][0])) == [
            _amounts(report, key)["closing"] for key in ("revenue", "net_profit")
        ] == [1000, 700]
        assert "LIMIT 1000" in body["sql"]

    await check()
    await _carry(client, auth_headers, test_period, [revenue, expense], profit)
    await check()


async def test_nl_profit_excludes_combined_year_end_close_and_its_reversal(
    client, auth_headers, auth_headers_user2, async_session, annual_book, monkeypatch,
):
    december, cash, expense, revenue, profit, retained = annual_book
    await _post(client, auth_headers, auth_headers_user2, december, [
        (cash, 70), (expense, 30), (revenue, -100),
    ])
    await _post(client, auth_headers, auth_headers_user2, december, [
        (revenue, 100), (expense, -30), (profit, -70), (profit, 70), (retained, -70),
    ])

    async def generate(prompt):
        return "SELECT SUM(net_profit) FROM monthly_income WHERE year = 2026 LIMIT 1;"

    monkeypatch.setattr(nl_query, "invoke_structured", generate)

    async def check():
        result = await client.post("/api/v1/ai/query", headers=auth_headers, json={
            "question": "What was the net profit for 2026?",
        })
        assert result.status_code == 200, result.text
        assert Decimal(result.json()["rows"][0][0]) == 70

    await check()
    voucher_id = await async_session.scalar(
        select(VoucherEntry.voucher_id).where(VoucherEntry.account_id == retained.id)
    )
    await async_session.commit()
    reversal = await client.post(f"/api/v1/vouchers/{voucher_id}/reverse", headers=auth_headers)
    assert reversal.status_code == 201, reversal.text
    await _audit_and_post(client, auth_headers, auth_headers_user2, reversal.json()["id"])
    await check()


async def test_nl_profit_comparison_with_empty_month_and_sql_explanation(
    client, auth_headers, auth_headers_user2, async_session, test_period, accounts, monkeypatch,
):
    cash, expense, _, _ = accounts
    await _post(client, auth_headers, auth_headers_user2, test_period, [(expense, 25), (cash, -25)])
    async_session.add(Period(year=2026, month=7, status="open"))
    await async_session.commit()

    async def generate(prompt):
        return (
            "WITH months AS (SELECT month, net_profit FROM monthly_income WHERE year = 2026) "
            "SELECT month, net_profit FROM months ORDER BY month LIMIT 2;"
        )

    async def explain(prompt):
        return json.dumps({"explanation": "比较两个月的净利润"})

    monkeypatch.setattr(nl_query, "invoke_structured", generate)
    monkeypatch.setattr(llm_client, "invoke_structured", explain)
    result = await client.post("/api/v1/ai/query", headers=auth_headers, json={
        "question": "比较2026年6月和7月的净利润",
    })
    assert result.status_code == 200, result.text
    body = result.json()
    assert [(month, Decimal(amount)) for month, amount in body["rows"]] == [(6, -25), (7, 0)]
    assert "income_closing" in body["sql"]
    explanation = await client.post(
        "/api/v1/ai/query/explain", headers=auth_headers, json={"sql": body["sql"]},
    )
    assert explanation.status_code == 200, explanation.text
    assert explanation.json()["original_sql"] == body["sql"]


async def test_nl_profit_rejects_raw_voucher_sum(client, auth_headers, monkeypatch):
    async def generate(prompt):
        return "SELECT SUM(credit_amount - debit_amount) FROM voucher_entries"

    monkeypatch.setattr(nl_query, "invoke_structured", generate)
    result = await client.post("/api/v1/ai/query", headers=auth_headers, json={
        "question": "本月净利润多少？",
    })
    assert result.status_code == 502
    assert result.json()["error"]["code"] == "AI_INVALID_RESPONSE"
