from datetime import date
from decimal import Decimal as D

import pytest

from app.services.asset_depreciation import ChargeHistory, month_index, monthly_charge


@pytest.mark.parametrize("method", ["straight", "double_declining", "sum_of_years"])
@pytest.mark.parametrize("life", [1, 2, 3, 6, 12, 13, 18, 24, 36, 61])
@pytest.mark.parametrize("salvage", [D("0.00"), D("121.17")])
def test_charge_stops_at_residual_and_never_runs_over(method, life, salvage):
    cost = D("1200.00")
    total = D(0)
    for month in range(1, life + 1):
        amount = monthly_charge(cost, salvage, life, method, total, month)
        assert D(0) <= amount <= cost - total - salvage
        assert amount == amount.quantize(D("0.01"))
        total += amount
    assert total + salvage == cost
    assert monthly_charge(cost, salvage, life, method, total, life + 1) == 0
    assert monthly_charge(cost, salvage, life, method, D(0), life + 1) == 0


def test_schedule_weights_and_rounding():
    assert monthly_charge(D(1200), D(0), 6, "sum_of_years") == 200
    assert monthly_charge(D(1200), D(0), 18, "sum_of_years") == 80
    assert monthly_charge(D(1200), D(0), 18, "sum_of_years", D(960), 13) == 40
    assert monthly_charge(D(1200), D(0), 12, "double_declining") == 200
    assert monthly_charge(D(1200), D(0), 12, "double_declining", D(960), 10) == 80
    assert monthly_charge(D(1000), D(0), 3, "straight", D("666.66"), 3) == D("333.34")
    assert monthly_charge(D("0.01"), D(0), 12, "straight") == D("0.01")


def test_missing_month_after_year_boundary_respects_legacy_approval():
    purchase = date(2024, 3, 1)
    december = month_index(date(2026, 12, 31))
    history = ChargeHistory(months=[december, december + 2])
    assert history.next_due(purchase, december) == month_index(date(2027, 1, 1))
    history.legacy_start = december
    assert history.next_due(purchase, december - 12) == december + 1
