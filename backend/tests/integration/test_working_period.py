"""Default work month is shared across the dashboard and the calendar."""

import uuid

import pytest

from tests.conftest import _create_test_period


@pytest.mark.asyncio
async def test_dashboard_working_period(client, auth_headers, async_session, test_period):
    history = await _create_test_period(async_session, month=5, status="closed")
    july = await _create_test_period(async_session, month=7)

    async def check_default(period):
        current = await client.get("/api/v1/periods/current", headers=auth_headers)
        dashboard = await client.get("/api/v1/dashboard/summary", headers=auth_headers)
        assert current.json()["id"] == str(period.id)
        assert dashboard.json()["period"]["id"] == str(period.id)

    await check_default(test_period)
    for selected in [july, history]:
        dashboard = await client.get(
            "/api/v1/dashboard/summary", params={"period_id": str(selected.id)}, headers=auth_headers
        )
        assert dashboard.json()["period"]["id"] == str(selected.id)
        assert dashboard.json()["period"]["status"] == selected.status

    missing = await client.get(
        "/api/v1/dashboard/summary", params={"period_id": str(uuid.uuid4())}, headers=auth_headers
    )
    assert missing.status_code == 404
    test_period.status = "closed"
    july.status = "closed"
    await async_session.commit()
    await check_default(july)
