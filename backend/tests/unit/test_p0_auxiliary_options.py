"""A voucher maker can select enabled archives without archive management."""

from app.models.auxiliary import Counterparty, Department, Individual, Project


BASE = "/api/v1/auxiliaries"


async def login(client, session, user, role, *, can_create=True):
    role.name = "finance_staff"
    role.permissions = {"account:read": True, "voucher:create": can_create, "aux:manage": False}
    await session.commit()
    response = await client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": "testpass123"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["tokens"]["access_token"]}


async def test_p0_maker_can_submit_all_four_kinds_without_archive_management(
    client, async_session, test_user, test_role, test_period, test_accounts,
):
    cash, expense, _ = test_accounts
    kinds = [
        ("部门", "departments", "department", Department),
        ("个人", "individuals", "individual", Individual),
        ("单位", "counterparties", "counterparty", Counterparty),
        ("项目", "projects", "project", Project),
    ]
    expense.aux_types = [kind for kind, *_ in kinds]
    for kind, _, _, model in kinds:
        async_session.add_all([
            model(code="01", name="已停用", is_enabled=False),
            model(code="02", name=kind + "一"),
        ])
    headers = await login(client, async_session, test_user, test_role)
    refs = []
    for kind, path, field, _ in kinds:
        url = f"{BASE}/{path}"
        # An arbitrary query string cannot change the enabled-only scope.
        response = await client.get(f"{url}/options?is_enabled=false", headers=headers)
        assert response.status_code == 200, response.text
        item, = response.json()["items"]
        assert item == {"id": item["id"], "code": "02", "name": kind + "一"}
        refs.append({"aux_type": kind, f"{field}_id": item["id"]})
        assert (await client.get(url, headers=headers)).status_code == 403

    draft = {
        "period_id": str(test_period.id), "date": "2026-06-15", "submit_for_review": True,
        "entries": [
            {"row_number": 1, "account_id": str(expense.id), "summary": "差旅费",
             "debit_amount": "18.50", "auxiliaries": refs},
            {"row_number": 2, "account_id": str(cash.id), "summary": "现金支付",
             "credit_amount": "18.50"},
        ],
    }
    result = await client.post("/api/v1/vouchers", headers=headers, json=draft)
    assert result.status_code == 201, result.text
    assert result.json()["status"] == "submitted"
    assert len(result.json()["entries"][0]["auxiliaries"]) == 4

    url = f"{BASE}/departments"
    row = f"{url}/{refs[0]['department_id']}"
    body = {"code": "03", "name": "无权维护"}
    assert (await client.post(url, headers=headers, json=body)).status_code == 403
    assert (await client.put(row, headers=headers, json=body)).status_code == 403
    assert (await client.delete(row, headers=headers)).status_code == 403


async def test_p0_options_require_voucher_creation(client, async_session, test_user, test_role):
    headers = await login(client, async_session, test_user, test_role, can_create=False)
    result = await client.get(f"{BASE}/individuals/options", headers=headers)
    assert result.status_code == 403


async def test_p0_options_pagination_preserves_archive_management(client, async_session, auth_headers):
    async_session.add_all([Counterparty(code=f"C{i:03}", name=f"客户{i}") for i in range(101)])
    async_session.add(Counterparty(code="A", name="停用客户", is_enabled=False))
    await async_session.commit()
    url = f"{BASE}/counterparties"
    admin = await client.get(url, headers=auth_headers)
    assert admin.json()["total"] == 102
    assert admin.json()["items"][0]["is_enabled"] is False
    for page in (1, 2):
        resp = await client.get(f"{url}/options?page_size=100&page={page}", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total"] == 101 and data["pages"] == 2
        codes = [row["code"] for row in data["items"]]
        assert codes == ([f"C{i:03}" for i in range(100)] if page == 1 else ["C100"])
    assert (await client.get(f"{url}/options?page_size=500", headers=auth_headers)).status_code == 422
    assert (await client.get(f"{BASE}/other/options", headers=auth_headers)).status_code == 400
