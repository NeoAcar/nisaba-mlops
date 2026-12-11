import pytest
from PIL import Image

import pandas as pd

from nisaba import db, moisture_forecast, records
from nisaba.settings import reset_settings


class StubForecaster:
    """Dries 0.05 points per hour from the last context value; band +-0.2."""
    version = "stub-forecaster@0"

    def __init__(self, rate=0.05):
        self.rate = rate
        self.calls = []

    def predict(self, context, future, horizon):
        self.calls.append({"context": context.copy(), "future": future})
        last_t, last = context["timestamp"].iloc[-1], float(context["target"].iloc[-1])
        stamps = [last_t + pd.Timedelta(hours=h) for h in range(1, horizon + 1)]
        p50 = [last - self.rate * h for h in range(1, horizon + 1)]
        return pd.DataFrame({"timestamp": stamps, "p10": [v - 0.2 for v in p50], "p50": p50,
                             "p90": [v + 0.2 for v in p50]})


@pytest.fixture(autouse=True)
def stub_forecaster():
    """Tests never load the real Chronos-2 model unless they ask for it."""
    stub = StubForecaster()
    moisture_forecast.set_forecaster(stub)
    yield stub
    moisture_forecast.set_forecaster(None)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Every test gets its own database, media folder and offline weather."""
    monkeypatch.setenv("NISABA_VAR_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("NISABA_WEATHER_OFFLINE", "1")
    monkeypatch.setenv("NISABA_REPLAY_START", "2025-03-01T08:00:00")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    reset_settings()
    yield
    reset_settings()


@pytest.fixture
def conn():
    connection = db.connect()
    db.init_db(connection)
    records.ensure_field(connection)
    yield connection
    connection.close()


@pytest.fixture
def jpeg_bytes(tmp_path):
    def make(color=(200, 40, 40), size=(320, 240)) -> bytes:
        path = tmp_path / f"img_{color}_{size}.jpg"
        img = Image.new("RGB", size, color)
        for x in range(0, size[0], 16):  # some texture so the sharpness check passes
            for y in range(size[1]):
                img.putpixel((x, y), (0, 0, 0))
        img.save(path, quality=95)
        return path.read_bytes()
    return make


class StubAnalyzer:
    versions = {"stub": "test@0"}

    def __init__(self, count=3, fail_times=0):
        self.count = count
        self.fail_times = fail_times
        self.calls = 0

    def analyze(self, image):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("model crashed")
        return ({"count": self.count, "ripe_count": 1, "ripeness_counts": {"raw": self.count - 1, "ripe": 1},
                 "mean_detection_confidence": 0.8, "low_confidence_detections": 0, "detections": [],
                 "interpretation": "stub"}, None)


@pytest.fixture
def stub():
    return StubAnalyzer
