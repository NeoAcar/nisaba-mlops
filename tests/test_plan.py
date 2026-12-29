"""Watering plan and season comparison."""
from fastapi.testclient import TestClient

from nisaba import clock, plan, records, scorecard, weather

AT = clock.parse_time("2025-03-01T10:00:00")


def row(k, likely=None, earliest=None, dry=False):
    return {"row": k, "dry_now": dry, "below_threshold_at": likely, "below_threshold_at_earliest": earliest or likely}


def rain(monkeypatch, mm):
    hours = [{"time": "2025-03-01T20:00:00+05:30", "precipitation_mm": mm}, {"time": "2025-03-01T21:00:00+05:30",
                                                                             "precipitation_mm": None}]
    monkeypatch.setattr(weather, "forecast", lambda *_: {"hourly": hours})


def test_rows_are_grouped_by_the_last_cool_hours_before_they_dry(conn, monkeypatch):
    rain(monkeypatch, 0)
    p = plan.watering_plan(conn, AT, {"horizon_hours": 48, "rows": [
        row(1), row(2, dry=True), row(3, "2025-03-02T13:00:00+05:30"), row(4, "2025-03-02T11:00:00+05:30"),
        row(5, "2025-03-01T15:00:00+05:30"), row(6, "2025-03-01T18:30:00+05:30"),
        row(7, earliest="2025-03-03T02:00:00+05:30")]})
    got = [(g["when"], g["rows"]) for g in p["groups"]]
    # 5 dries before the next cool hours, so it cannot wait for them
    assert sorted(got[:2]) == [("now", [2, 5]), ("window", [6])]
    assert got[2:] == [("window", [3, 4]), ("watch", [7]), ("fine", [1])]
    morning = p["groups"][2]
    assert morning["window"]["start"].startswith("2025-03-02T05:00") and morning["window"]["end"].startswith("2025-03-02T09:00")
    assert morning["by"].startswith("2025-03-02T11:00")     # the first row of the group sets the deadline
    evening = next(g for g in p["groups"] if g["rows"] == [6])
    assert evening["window"]["end"].startswith("2025-03-01T18:30")   # the window stops at the deadline


def test_rain_is_shown_but_moves_no_deadline(conn, monkeypatch):
    forecast = {"horizon_hours": 48, "rows": [row(1, "2025-03-02T13:00:00+05:30"), row(2)]}
    rain(monkeypatch, 0)
    dry = plan.watering_plan(conn, AT, forecast)
    rain(monkeypatch, 25)
    wet = plan.watering_plan(conn, AT, forecast)
    assert dry["rain"] is None and wet["rain"]["mm"] == 25
    assert wet["groups"] == dry["groups"]


def test_no_forecast_no_plan(conn):
    assert plan.watering_plan(conn, AT, None) is None


def test_season_compares_only_rows_with_their_own_evidence(conn):
    def add(kind, data, at="2025-02-20T08:00:00"):
        records.record_event(conn, kind, data, occurred_at=at, source="form")
    records.update_profile(conn, {"transplant_date": "2025-01-10", "row_count": 6}, source="form")
    add("irrigation", {"litres": 600})                                  # whole field: 100 each
    add("irrigation", {"litres": 500, "rows": [1, 2, 3, 4, 5]})         # row 6 was missed
    add("irrigation", {"litres": 900}, at="2025-01-05T08:00:00")        # before this crop was planted
    card = scorecard.scorecard(conn, AT)
    assert [r["water_l"] for r in card["rows"]] == [200] * 5 + [100] and card["water_l"] == 1100
    assert [r["finding"] for r in card["rows"]] == [None] * 5 + ["less_water"]
    assert all(r["crop_vs_middle"] is None for r in card["rows"])       # nothing measured, nothing compared
    for k, kg in ((1, 900), (2, 900), (3, 900), (4, 100)):
        add("harvest", {"mass_kg": kg, "rows": [k]})
    add("harvest", {"crates": 2, "rows": [5]})
    card = scorecard.scorecard(conn, AT)
    assert card["harvested_kg"] == 2800 and card["harvests_without_weight"] == 1 and card["rows_with_evidence"] == 4
    assert card["rows"][3]["finding"] == "less_crop_same_water" and card["rows"][4]["crop_vs_middle"] is None


def test_season_and_plan_are_served():
    from nisaba.api import app
    with TestClient(app) as client:
        assert client.get("/season").json()["waterings"] == 0
        groups = client.get("/twin").json()["watering_plan"]["groups"]
        assert sorted(r for g in groups for r in g["rows"]) == [r["row"] for r in client.get("/twin").json()["rows"]]
