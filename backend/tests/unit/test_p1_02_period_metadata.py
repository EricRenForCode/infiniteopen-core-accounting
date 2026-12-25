from app.models.period import Period
from app.services.working_period import period_metadata


def test_only_earlier_open_month_makes_report_provisional():
    december = Period(year=2025, month=12, status="open")
    january = Period(year=2026, month=1, status="open")
    assert not period_metadata(december, december)["provisional"]
    assert not period_metadata(december, january)["provisional"]
    info = period_metadata(january, december)
    assert info["provisional"] and info["pending_close"] == {"year": 2025, "month": 12}
    assert "2025年12月" in info["warning"]
    january.status = "closed"
    assert "warning" not in period_metadata(january, december)
