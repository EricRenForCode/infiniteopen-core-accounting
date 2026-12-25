from io import BytesIO

import pytest
from openpyxl import load_workbook


@pytest.mark.parametrize(("kind", "endpoint"), [
    ("balance_sheet", "statements/balance-sheet"), ("trial_balance", "reports/trial-balance"),
    ("income", "statements/income"), ("cash_flow", "statements/cash-flow"),
])
async def test_warning_follows_report_not_work_period(client, auth_headers, test_period, kind, endpoint):
    july = await client.post("/api/v1/periods", headers=auth_headers, json={"year": 2026, "month": 7})
    pid = july.json()["id"]

    async def check(pending):
        report = await client.get(f"/api/v1/{endpoint}", params={"period_id": pid}, headers=auth_headers)
        assert report.status_code == 200, report.text
        meta = report.json()["period"]
        assert meta["month"] == 7 and meta["provisional"] is pending
        export = await client.post("/api/v1/statements/export", headers=auth_headers, json={
            "period_id": pid, "type": kind, "format": "excel",
        })
        assert export.status_code == 200, export.text
        worksheet = load_workbook(BytesIO(export.content)).active
        if pending:
            assert meta["pending_close"] == {"year": 2026, "month": 6}
            assert "暂定" in meta["warning"] and "2026年6月" in meta["warning"]
            assert worksheet["A3"].value == meta["warning"]
        else:
            assert "warning" not in meta and not worksheet["A3"].value

    await check(True)
    closed = await client.post(f"/api/v1/periods/{test_period.id}/close", headers=auth_headers)
    assert closed.status_code == 200, closed.text
    await check(False)
    reopened = await client.post(f"/api/v1/periods/{test_period.id}/reopen", headers=auth_headers)
    assert reopened.status_code == 200, reopened.text
    await check(True)
