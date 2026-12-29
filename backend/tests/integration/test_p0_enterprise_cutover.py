"""Exercise a new company's first December with the shipped chart and real role grants."""

import os
import secrets
from decimal import Decimal

import pytest

from app.core.audit import install_audit_listeners


@pytest.mark.skipif(not os.getenv("CA_TEST_POSTGRES_URL"), reason="Requires the PostgreSQL seed and migrations")
async def test_enterprise_cutover(client, engine, monkeypatch):
    import seed

    # Reuse conftest's migrated, isolated schema for every seed and API session.
    install_audit_listeners()
    password = secrets.token_hex(12)
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", password)
    monkeypatch.setattr(seed, "create_async_engine", lambda url: engine)
    await seed.seed()

    tokens = {}

    async def request(method, path, actor="manager", body=None, *, expected=200, preview=None):
        headers = {"Authorization": "Bearer " + tokens[actor]} if actor else {}
        if preview is not None:
            headers["If-Match"] = f'"{preview["review_version"]}"'
        response = await client.request(method, "/api/v1/" + path, json=body, headers=headers)
        assert response.status_code == expected, (method, path, actor, response.status_code, response.text)
        return response.json()

    async def login(name):
        result = await request("POST", "auth/login", None, {"username": name, "password": password})
        tokens[name] = result["tokens"]["access_token"]

    await login("admin")
    roles = {r["name"]: r["id"] for r in await request("GET", "admin/roles", "admin")}
    for name, role in [("staff", "finance_staff"), ("manager", "finance_manager")]:
        await request("POST", "admin/users", "admin", {
            "username": name, "display_name": name, "password": password, "role_id": roles[role],
        }, expected=201)
        await login(name)

    chart = await request("GET", "accounts?page_size=500&is_enabled=true", "staff")
    ids = {a["code"]: a["id"] for a in chart["accounts"]}
    december = await request("POST", "periods", body={"year": 2026, "month": 12}, expected=201)
    period = f"periods/{december['id']}"
    opening = await request("PUT", period + "/opening-balances", body={"entries": [
        {"account_id": ids["100201"], "opening_debit": 1000},
        {"account_id": ids["4001"], "opening_credit": 1000},
    ]})
    assert opening["editable"] and Decimal(opening["total_debit"]) == 1000
    await request("POST", "periods", body={"year": 2026, "month": 11}, expected=409)
    assert await request("GET", period + "/opening-balances") == opening

    child = {"parent_id": ids["6001"], "code": "600101", "name": "服务收入", "level": 2}
    await request("POST", "accounts", body={**child, "type": "asset", "dc_type": "D"}, expected=400)
    revenue = await request("POST", "accounts", body={**child, "type": "revenue", "dc_type": "C"}, expected=201)
    assert (revenue["type"], revenue["dc_type"]) == ("revenue", "C")
    ids["600101"] = revenue["id"]
    await request("PUT", "accounts/" + ids["1122"], body={"aux_types": ["单位"]})
    archive = "auxiliaries/counterparties"
    customer = await request("POST", archive, body={"code": "A", "name": "客户甲"}, expected=201)
    await request("GET", archive, "staff", expected=403)
    options = await request("GET", archive + "/options?page=1&page_size=100", "staff")
    choice, = options["items"]
    assert choice == {"id": customer["id"], "code": "A", "name": "客户甲"}

    def entries(debit, credit, amount, summary):
        rows = [
            {"row_number": 1, "account_id": ids[debit], "summary": summary, "debit_amount": amount},
            {"row_number": 2, "account_id": ids[credit], "summary": summary, "credit_amount": amount},
        ]
        for row in rows:
            if row["account_id"] == ids["1122"]:
                row["auxiliaries"] = [{"aux_type": "单位", "counterparty_id": choice["id"]}]
        return rows

    async def submit(lines, date="2026-12-31"):
        voucher = await request("POST", "vouchers", "staff", {
            "date": date, "period_id": december["id"], "submit_for_review": True, "entries": lines,
        }, expected=201)
        assert voucher["status"] == "submitted"
        return "vouchers/" + voucher["id"]

    async def approve_and_post(path):
        current = await request("GET", path)
        assert current["status"] == "submitted"
        audited = await request("POST", path + "/audit", preview=current)
        assert audited["status"] == "audited"
        posted = await request("POST", path + "/post", preview=audited)
        assert posted["status"] == "posted"
        return posted

    sale = await submit(entries("1122", "600101", 100, "赊销服务"), "2026-12-15")
    original = await request("GET", sale)
    assert Decimal(original["entries"][0]["debit_amount"]) == 100
    await request("POST", sale + "/reject", "admin", {"reason": "更正金额"})
    revised = await request("PUT", sale, "staff", {
        "submit_for_review": True, "entries": entries("1122", "600101", 10000, "赊销服务"),
    })
    assert revised["review_version"] != original["review_version"]
    await request("POST", sale + "/audit", preview=original, expected=412)
    posted = await approve_and_post(sale)
    debit = posted["entries"][0]
    assert Decimal(debit["debit_amount"]) == 10000
    assert debit["auxiliaries"][0]["counterparty"]["id"] == customer["id"]
    await approve_and_post(await submit(entries("100201", "1122", 10000, "收回服务款")))
    await approve_and_post(await submit(entries("6602", "100201", 3000, "支付管理费用")))

    async def year_end_check(can_close):
        report = await request("GET", f"carry-forward/check?period_id={december['id']}")
        check = next(c for c in report["checks"] if c["id"] == 7)
        assert report["can_close"] is can_close
        assert check["status"] == ("pass" if can_close else "fail")
        if not can_close:
            await request("POST", period + "/close", expected=409)
        return {item.split()[0] for item in check["items"]}

    assert await request("GET", "carry-forward/templates") == []
    assert await year_end_check(False) == {"600101", "6602"}
    await approve_and_post(await submit(entries("600101", "4103", 10000, "结转收入")))
    await approve_and_post(await submit(entries("4103", "6602", 3000, "结转费用")))
    assert await year_end_check(False) == {"4103"}
    await approve_and_post(await submit(entries("4103", "4104", 7000, "结转本年利润")))
    assert await year_end_check(True) == set()
    assert (await request("POST", period + "/close"))["status"] == "closed"

    january = await request("GET", "periods/current")
    assert (january["year"], january["month"], january["status"]) == (2027, 1, "open")
    carried = await request("GET", f"periods/{january['id']}/opening-balances")
    nonzero = {
        row["code"]: Decimal(row["opening_debit"]) - Decimal(row["opening_credit"])
        for row in carried["rows"] if Decimal(row["opening_debit"]) or Decimal(row["opening_credit"])
    }
    assert nonzero == {"100201": 8000, "4001": -1000, "4104": -7000}
    for month, sales, profit in [(december, 10000, 7000), (january, 0, 0)]:
        income = await request("GET", f"statements/income?period_id={month['id']}")
        for column in ("closing", "opening"):  # Monthly and calendar YTD.
            assert Decimal(income["totals"]["revenue"][column]) == sales
            assert Decimal(income["totals"]["net_profit"][column]) == profit
