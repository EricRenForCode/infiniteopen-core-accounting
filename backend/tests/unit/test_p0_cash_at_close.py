"""Both sides of the cash classification are historical after closing."""

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.api.v1.periods import _freeze_cash_classifications
from app.models.period import AccountBalance, Period


async def test_freeze_by_account_id_including_false_and_legacy_null_flags():
    cash, ordinary, legacy = (AccountBalance(account_id=uuid4()) for _ in range(3))
    period = Period(id=uuid4(), account_balances=[ordinary, cash, legacy])
    rows = Mock()
    rows.all.return_value = [(legacy.account_id, None), (cash.account_id, True), (ordinary.account_id, False)]
    db = Mock(execute=AsyncMock(return_value=rows))

    await _freeze_cash_classifications(db, period)

    assert cash.is_cash_at_close is True
    assert ordinary.is_cash_at_close is False
    assert legacy.is_cash_at_close is False


@pytest.mark.parametrize("endpoint", ["cash-flow", "export"])
async def test_incomplete_closed_snapshot_cannot_fall_back_to_live_cash_flag(
    async_session, client, auth_headers, test_period, test_cash_account, endpoint,
):
    test_period.status = "closed"
    async_session.add(AccountBalance(
        account_id=test_cash_account.id, period_id=test_period.id, current_debit=100, closing_debit=100,
    ))
    await async_session.commit()
    params = {"period_id": str(test_period.id)}
    if endpoint == "cash-flow":
        result = await client.get("/api/v1/statements/cash-flow", headers=auth_headers, params=params)
    else:
        result = await client.post("/api/v1/statements/export", headers=auth_headers, json={
            **params, "type": "cash_flow", "format": "excel",
        })
    assert result.status_code == 409
    assert "1001" in result.text
