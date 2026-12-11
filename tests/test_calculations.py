from datetime import date, datetime, timedelta, timezone
from math import cos, pi

import pytest

from nisaba import clock, estimates, harvest, quantity, records, sensors, weather
from nisaba.errors import InvalidInput, Unavailable


def test_degree_days_match_numeric_integration():
    for low, high in [(-5, 5), (5, 15), (10, 25), (20, 40), (35, 40), (20, 20)]:
        a, b = low * 1.8 + 32, high * 1.8 + 32
        mean, amp = (a + b) / 2, (b - a) / 2
        numeric = sum(max(0, min(mean + amp * cos(2 * pi * (i + .5) / 20000), harvest.HIGH_F) - harvest.LOW_F)
                      for i in range(20000)) / 20000
        assert abs(harvest.degree_days(low, high) - numeric) < 1e-5


def test_first_harvest_threshold_and_horizon():
    start = date(2026, 3, 1)
    days = [harvest.WeatherDay(start + timedelta(days=i), 21.1111111111, 21.1111111111, "synthetic")
            for i in range(90)]
    assert harvest.estimate_first_harvest("New Girl", start, days)["estimated_first_harvest"] == "2026-05-13"
    short = harvest.estimate_first_harvest("New Girl", start, days[:10])
    assert short["status"] == "beyond_available_horizon" and short["remaining_fdd"] > 0
    with pytest.raises(ValueError):
        harvest.estimate_first_harvest("New Girl", start, days[1:])


def test_quantity_scaling():
    samples = [{"run_id": 1, "count": 10, "ripe_count": 2, "sample_id": "a"},
               {"run_id": 2, "count": 14, "ripe_count": 4, "sample_id": "b"}]
    r = quantity.scale_samples(samples, unit="row", units_in_field=10, mean_fruit_mass_g=100)
    assert r["estimated_visible_fruit"] == 120 and r["scenario_range_fruit"] == [100, 140]
    assert r["estimated_ripe_fruit_now"] == 30 and r["estimated_visible_mass_kg"] == 12.0
    with pytest.raises(InvalidInput):
        quantity.scale_samples(samples + [{"run_id": 3, "count": 1, "sample_id": "a"}], unit="row",
                               units_in_field=10)


def test_sensor_replay_hides_the_future(conn):
    now = clock.replay_now(conn)
    status = sensors.field_status(now)
    assert status["status"] == "ok"
    assert clock.parse_time(status["latest_reading_time"]) <= now
    assert all(clock.parse_time(r["time"]) <= now for r in sensors.series(now, 24))
    late = sensors.field_status(clock.parse_time("2025-06-01T08:00"))
    assert late["status"] == "stale"
    early = sensors.field_status(clock.parse_time("2024-12-01T08:00"))
    assert early["status"] == "no_data"


def test_weather_run_selection_respects_publication_delay():
    as_of = datetime(2025, 3, 1, 2, 30, tzinfo=timezone.utc)  # 08:00 IST
    run = weather.available_run(as_of)
    assert run == datetime(2025, 2, 28, 12, tzinfo=timezone.utc)
    assert run + timedelta(hours=7) <= as_of


def test_weather_forecast_from_seed_cache(conn):
    fc = weather.forecast(conn, clock.replay_now(conn), 24)
    assert fc["run_utc"] == "2025-02-28T12:00:00+00:00"
    assert fc["summary"]["hours"] == 24  # 08:00 IST = 02:30 UTC, so hourly values 03:00 .. 02:00 UTC
    assert all(clock.parse_time(h["time"]) >= clock.replay_now(conn) for h in fc["hourly"])
    with pytest.raises(InvalidInput):
        weather.forecast(conn, clock.replay_now(conn), 500)


def test_weather_offline_without_cache_is_unavailable(conn):
    with pytest.raises(Unavailable):
        weather.forecast(conn, clock.parse_time("2025-04-20T08:00"), 24)


def test_first_harvest_estimate_end_to_end(conn):
    records.update_profile(conn, {"cultivar": "New Girl", "transplant_date": "2025-01-10"}, source="t")
    est = estimates.estimate_first_harvest(conn)
    r = est["result"]
    assert r["status"] == "beyond_available_horizon"
    assert r["observed_days"] == 50 and r["forecast_days"] >= 9
    assert est["inputs"]["weather_run"].startswith("forecast:ecmwf_ifs:2025-02-28T12Z")
    with pytest.raises(InvalidInput):
        estimates.estimate_first_harvest(conn, "Moneymaker", "2025-01-10")
    with pytest.raises(InvalidInput, match="No observed temperature"):
        estimates.estimate_first_harvest(conn, "New Girl", "2024-11-01")
