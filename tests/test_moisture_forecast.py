"""Soil-moisture forecast: jump removal, row forecasts, threshold crossings, API, assistant tool, real model."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from nisaba import clock, moisture_forecast as mf, records, twin
from nisaba.agent import tools
from nisaba.errors import InvalidInput

FIELD = {"cultivar": "New Girl", "transplant_date": "2025-01-10", "row_count": 4, "row_length_m": 20,
         "plants_per_row": 50, "trusses_per_plant": 6}


@pytest.fixture
def field(conn):
    records.update_profile(conn, FIELD, source="t")
    return conn


def test_history_removes_watering_jumps():
    hist = mf.hourly_history(clock.parse_time("2025-03-01T08:00:00+05:30"))
    assert len(hist) == mf.CONTEXT_HOURS
    assert hist["timestamp"].iloc[-1] == pd.Timestamp("2025-03-01 07:00")  # the 08:00 hour is not complete
    assert hist["jumps"].sum() > 0  # the replay contains watering
    assert hist["drying"].diff().max() <= mf.JUMP_PCT


def test_drying_forecast_is_shifted_onto_the_real_value(stub_forecaster):
    hist = mf.hourly_history(clock.parse_time("2025-03-01T08:00:00+05:30"))
    pred = mf.predict_drying(stub_forecaster, hist, None, 10)
    sent = stub_forecaster.calls[-1]["context"]
    assert sent["target"].iloc[-1] == pytest.approx(hist["drying"].iloc[-1])
    assert pred["p50"].iloc[0] == pytest.approx(hist["target"].iloc[-1] - 0.05)


def test_row_forecast_keeps_row_difference_and_finds_crossings(field):
    t = clock.replay_now(field)
    records.record_event(field, "irrigation", {"litres": 400, "rows": [1]}, source="t",
                         occurred_at=clock.iso(t - pd.Timedelta(hours=2)))
    f = mf.forecast_rows(field, t, 48)
    snap = twin.snapshot(field)
    thr = f["review_threshold_pct"]
    for r, s in zip(f["rows"], snap["rows"]):
        assert r["now_pct"] == pytest.approx(s["moisture_pct"], abs=0.01)
    changes = [r["end_pct"] - r["now_pct"] for r in f["rows"]]
    assert max(changes) - min(changes) < 0.02  # every row keeps its difference and dries at the field rate
    wettest = max(f["rows"], key=lambda r: r["now_pct"])
    assert wettest["row"] == 1
    for r in f["rows"]:
        if r["below_threshold_at"]:
            hours = (clock.parse_time(r["below_threshold_at"]) - t).total_seconds() / 3600
            assert r["now_pct"] - 0.05 * (hours + 1.5) < thr + 0.1
        if r["below_threshold_at_earliest"] and r["below_threshold_at"]:
            assert r["below_threshold_at_earliest"] <= r["below_threshold_at"]
    one = mf.forecast_rows(field, t, 24, row=2)
    assert len(one["rows"]) == 1 and len(one["rows"][0]["points"]) == 24
    with pytest.raises(InvalidInput):
        mf.forecast_rows(field, t, 24, row=9)
    with pytest.raises(InvalidInput):
        mf.forecast_rows(field, t, 100)


def test_fast_drying_raises_dry_soon_alerts(field, stub_forecaster):
    stub_forecaster.rate = 0.2  # every row reaches the threshold within 48 h
    snap = twin.snapshot(field)
    soon = [a for a in snap["alerts"] if a["kind"] == "dry_soon"]
    assert soon and all(a["at"] > snap["as_of"] for a in soon)
    assert snap["moisture_forecast"]["model"] == "stub-forecaster@0"
    assert all("forecast" in r for r in snap["rows"])


def test_forecast_api_and_assistant_tool(field):
    from nisaba import api
    api._local.__dict__.clear()
    with TestClient(api.app) as client:
        r = client.get("/forecast/moisture", params={"row": 2, "horizon_hours": 12})
        assert r.status_code == 200 and r.json()["rows"][0]["row"] == 2
        assert client.get("/forecast/moisture", params={"horizon_hours": 99}).status_code == 422
    tool = next(t for t in tools.TOOLS if t.name == "forecast_soil_moisture")
    out = tool.handler(tools.ToolContext(conn=field, conversation_id=None, call_id="t"), {"row": 3})
    assert len(out["rows"][0]["points"]) == 16  # every 3rd hour of 48


@pytest.mark.slow
def test_real_chronos2_forecast(field):
    mf.set_forecaster(mf.ChronosForecaster())
    f = mf.forecast_field(field, None, 48)
    assert f["model"].startswith("amazon/chronos-2@") and len(f["points"]) == 48
    assert all(p["p10"] <= p["p50"] <= p["p90"] for p in f["points"])
    assert abs(f["points"][0]["p50"] - f["last_value"]) < 1.0
