"""The trained moisture model: data checks, features, training, serving and the production loop."""
import copy
import gzip

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from nisaba import clock, db, moisture_forecast, monitoring, sensors, worker
from nisaba.errors import Unavailable
from nisaba.ml import continual as C, data, deployments as D, features as F, model as M, params, train as T
from nisaba.settings import reset_settings

START = pd.Timestamp("2025-03-01")


@pytest.fixture(scope="module")
def raw():
    return sensors.frame().rename(columns={"soil_moisture_pct": "moisture", "soil_temperature_c": "soil_temp",
                                           "air_temperature_c": "air_temp", "pressure_inhg": "pressure"}).tz_localize(None)


@pytest.fixture(scope="module")
def hourly(raw):
    return data.to_hourly(raw)


@pytest.fixture(scope="module")
def table(hourly):
    return F.usable(F.training_table({1: hourly}, 0.25, 4))


@pytest.fixture
def cfg():
    return copy.deepcopy(params())


@pytest.fixture
def trained(conn):
    """Serve the bundle built by the pipeline, not the stub."""
    moisture_forecast.set_forecaster(None)
    D.ensure_first(conn)
    return conn


# ---------------------------------------------------------------- data

def test_published_file_is_checked_before_use(tmp_path):
    data.unpack(target=tmp_path / "ok.csv")
    broken = tmp_path / "broken.csv.gz"
    broken.write_bytes(gzip.compress(gzip.decompress(data.ARCHIVE.read_bytes()) + b"\n"))
    with pytest.raises(data.DataRejected):
        data.unpack(broken, tmp_path / "x.csv")
    assert not (tmp_path / "x.csv").exists()


def test_validation_finds_unit_errors_stuck_probe_and_gaps(raw):
    week = raw.loc["2025-02-01":"2025-02-07"]
    assert data.validate(week)["ok"]
    fahrenheit = week.assign(air_temp=week["air_temp"] * 9 / 5 + 32)
    assert "air_temp" in data.validate(fahrenheit)["problems"][0]
    stuck = week.copy()
    stuck.loc["2025-02-03":"2025-02-04", "moisture"] = 12.0
    assert not data.validate(stuck)["ok"]
    assert "gaps" in data.validate(week.drop(week.loc["2025-02-03"].index))["problems"][0]


# ---------------------------------------------------------------- features and leakage

def test_serving_features_equal_training_features(hourly):
    """No look-ahead and no train-serving skew: a cut history gives exactly the row used in training."""
    full = F.build(hourly, 0.25)
    for origin in pd.to_datetime(["2025-02-10 05:00", "2025-03-14 17:00", "2025-04-20 23:00"]):
        served = F.build(hourly.loc[:origin].iloc[-C.HISTORY_HOURS:], 0.25, last_only=True)
        pd.testing.assert_frame_equal(served[F.FEATURES], full.loc[[origin], F.FEATURES], check_freq=False, atol=1e-9)


def test_training_uses_only_labels_known_at_the_cutoff(table, cfg):
    rows = T.known(table, START, cfg)
    assert (rows.index + pd.to_timedelta(rows["horizon"], unit="h") <= START).all()
    for start, end in T.folds(cfg):
        assert end <= START


def test_windows_with_watering_have_no_label(hourly, table):
    _, jump = F.drying(hourly, 0.25)
    wet = jump.index[jump > 0][5]
    hit = table[(table.index < wet) & (table["label_time"] >= wet)]
    assert hit.empty


def test_review_threshold_does_not_see_the_future():
    early = clock.parse_time("2025-02-01T00:00:00+05:30")
    past = sensors.frame().loc[:pd.Timestamp(early), "soil_moisture_pct"]
    rule = sensors.field_status(early)["review_rule"]
    assert rule["low_moisture_threshold_pct"] == pytest.approx(past.quantile(0.1), abs=1e-3)


# ---------------------------------------------------------------- model behaviour

def test_deployed_bundle_beats_simple_baselines(table, cfg):
    """Quality gate: runs in CI on the committed bundle."""
    model = M.load(T.BUNDLE)
    assert model.trained_through == str(START)
    after = table[(table.index >= START) & (table["label_time"] < "2025-03-31")]
    error = (after["label"] - model.change(after)).abs().mean()
    for name in T.BASELINES:
        assert error < 0.9 * np.abs(after["label"] - T.baseline_change(after, name)).mean(), name


def test_model_behaves_as_soil_should(hourly):
    model, x = M.load(T.BUNDLE), F.build(hourly.loc[:"2025-02-20"], 0.25, last_only=True)
    base = model.predict(x)
    assert (base["p10"] <= base["p50"]).all() and (base["p50"] <= base["p90"]).all()
    shifted = F.build(hourly.loc[:"2025-02-20"].assign(moisture=lambda d: d["moisture"] + 2), 0.25, last_only=True)
    np.testing.assert_allclose(model.predict(shifted)["p50"] - base["p50"], 2, atol=1e-6)  # probe offset: invariance
    path = model.hourly_path(x, 48)
    assert len(path) == 48 and path["p50"].iloc[-1] < x["moisture"].iloc[0]  # no water for two days: drier
    assert path["p90"].iloc[-1] - path["p10"].iloc[-1] > path["p90"].iloc[0] - path["p10"].iloc[0]


def test_changed_model_file_is_refused(tmp_path):
    folder = tmp_path / "m"
    M.save(M.load(T.BUNDLE), folder)
    M.load(folder)
    with (folder / "model.joblib").open("ab") as f:
        f.write(b"x")
    with pytest.raises(Unavailable):
        M.load(folder)


# ---------------------------------------------------------------- serving

def test_forecast_uses_the_version_in_service(trained):
    f = moisture_forecast.forecast_field(trained, None, 48)
    assert f["model"] == "nisaba-moisture@v1" and f["source"] == "trained" and len(f["points"]) == 48


def test_no_model_from_the_future_is_used_before_it_existed(trained, monkeypatch):
    def missing():
        raise Unavailable("not installed")
    monkeypatch.setattr(moisture_forecast, "get_forecaster", missing)
    f = moisture_forecast.forecast_field(trained, clock.parse_time("2025-02-20T08:00:00+05:30"), 24)
    assert f["source"] == "degraded" and len(f["points"]) == 24


# ---------------------------------------------------------------- production loop

def test_loop_logs_labels_and_can_be_repeated(trained, cfg):
    cfg["continual"]["policy"] = "frozen"
    assert C.catch_up(trained, "2025-03-04 08:00", cfg=cfg, track=False) == 14
    n = trained.execute("SELECT COUNT(*) n FROM forecast_log").fetchone()["n"]
    assert C.catch_up(trained, "2025-03-04 08:00", cfg=cfg, track=False) == 0
    assert trained.execute("SELECT COUNT(*) n FROM forecast_log").fetchone()["n"] == n == 14 * len(F.HORIZONS)
    early = trained.execute("SELECT MIN(target_time) t FROM forecast_log WHERE label_state = 'waiting'").fetchone()["t"]
    assert early > "2025-03-04 04"  # everything whose time has come is labelled
    clock.set_replay_now(trained, "2025-03-04T08:00:00")
    assert monitoring.moisture_model(trained)["health"]["live"]["n"] > 50


def test_bad_sensor_data_pauses_the_loop_and_is_reported(trained, cfg):
    feed = C.replay_feed()
    good = feed.live
    feed.live = lambda at, hours: good(at, hours).assign(air_temp=lambda d: d["air_temp"] * 9 / 5 + 32)
    C.catch_up(trained, "2025-03-03", feed, cfg, track=False)
    assert trained.execute("SELECT COUNT(*) n FROM forecast_log").fetchone()["n"] == 0
    assert [e["kind"] for e in D.events(trained)].count("data_rejected") == 1  # one alarm, not one per tick
    assert any("rejected" in a["message"] for a in monitoring.overview(trained)["alerts"])


def _challenger(conn, bias, at="2025-03-02"):
    model = M.load(T.BUNDLE)
    v = D.register(conn, model, stage="shadow", at=pd.Timestamp(at), reason="test")
    rng = np.random.default_rng(0)
    for origin in pd.date_range(at, periods=24, freq="6h"):
        actual = 10 + rng.normal(0, 0.1)
        for version, role, p in ((1, "champion", actual + 0.3), (v, "shadow", actual + bias)):
            conn.execute("INSERT INTO forecast_log VALUES (?, ?, 6, ?, ?, 10, 9, ?, 11, ?, 'ok')",
                         (str(origin), version, str(origin + pd.Timedelta(hours=6)), role, p, actual))
    return v


def test_better_challenger_is_promoted_and_can_be_rolled_back(trained, cfg):
    v = _challenger(trained, bias=0.05)
    at = pd.Timestamp("2025-03-08")
    assert D.champion(trained, at)["version"] == 1  # a shadow never serves
    assert C.decide(trained, at, cfg) == "promoted"
    assert D.champion(trained, at)["version"] == v
    assert D.champion(trained, pd.Timestamp("2025-03-05"))["version"] == 1  # history stays true
    assert D.rollback(trained, pd.Timestamp("2025-03-09"))["version"] == 1
    assert D.champion(trained, pd.Timestamp("2025-03-10"))["version"] == 1


def test_worse_challenger_is_rejected(trained, cfg):
    v = _challenger(trained, bias=0.6)
    assert C.decide(trained, pd.Timestamp("2025-03-08"), cfg) == "rejected"
    assert D.champion(trained, pd.Timestamp("2025-03-08"))["version"] == 1
    assert D.history(trained)[v - 1]["stage"] == "rejected"


def test_performance_trigger_retrains_into_shadow_and_logs_to_mlflow(trained, cfg):
    cfg["train"]["gbdt"]["max_iter"] = 40
    cfg["continual"].update(mae_ratio=0.01, cooldown_days=3)
    C.catch_up(trained, "2025-03-06", cfg=cfg)
    challenger = D.shadow(trained)
    assert challenger["version"] == 2 and "performance" in challenger["reason"]
    assert challenger["trained_through"] <= "2025-03-06"
    run = T.mlflow_client().get_run(challenger["mlflow_run_id"])
    assert run.data.tags["version"] == "2" and "expected_mae" in run.data.metrics


def test_worker_runs_the_loop(trained):
    assert worker.run_model_loop(trained) == worker.ML_TICKS_PER_TURN or db.kv_get(trained, C.LAST_TICK)


# ---------------------------------------------------------------- API and security

def test_status_page_and_api_key(conn, monkeypatch):
    from nisaba import api
    monkeypatch.setenv("NISABA_API_KEY", "secret")
    reset_settings()
    api._local.__dict__.clear()
    with TestClient(api.app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/events").status_code == 401
        assert client.get("/events", headers={"X-API-Key": "wrong"}).status_code == 401
        ok = {"X-API-Key": "secret"}
        assert client.get("/ml/status", headers=ok).status_code == 200
        assert client.post("/ml/rollback", headers=ok).status_code == 422
        assert "nisaba_moisture_data_ok 1" in client.get("/metrics", headers=ok).text
    api._local.__dict__.clear()


def test_photo_location_is_not_stored(conn, tmp_path):
    from PIL import Image
    from nisaba import media
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation stays
    exif.get_ifd(media.GPS_IFD)[2] = (41.0, 6.0, 0.0)
    path = tmp_path / "gps.jpg"
    Image.effect_noise((200, 100), 80).convert("RGB").save(path, exif=exif)
    assert Image.open(path).getexif().get_ifd(media.GPS_IFD)
    item = media.save_media(conn, path.read_bytes())
    stored = Image.open(media.media_file(item)).getexif()
    assert not stored.get_ifd(media.GPS_IFD) and stored[0x0112] == 6
