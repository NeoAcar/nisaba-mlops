"""Runtime configuration, read once from environment variables.

Every value has a default that works for the local demo, so `NISABA_*`
variables are only needed to deviate from it (see .env.example).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing env wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    home: Path
    db_path: Path
    media_dir: Path
    models_dir: Path
    demo_dir: Path
    reports_dir: Path

    # Field / replay defaults (EcoIrrigate Kolkata farm 1 replay)
    sensor_csv: Path
    daily_temperature_csv: Path
    sensor_farm_id: str
    field_timezone: str
    latitude: float
    longitude: float
    replay_start: str
    stale_after_minutes: int

    # Weather
    weather_model: str
    weather_publication_delay_hours: int
    weather_offline: bool

    # Worker
    worker_poll_seconds: float
    job_max_attempts: int
    job_stale_minutes: int

    # LLM (DeepSeek chat completions API)
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_effort: str
    llm_max_tokens: int
    llm_max_iterations: int
    llm_timeout_seconds: float

    api_url: str
    api_key: str
    admin_key: str
    release: str  # set in the image when it is built; "dev" outside an image
    max_upload_bytes: int = 15 * 1024 * 1024
    torch_threads: int = 4
    extra: dict = field(default_factory=dict)


def load_settings() -> Settings:
    _load_dotenv(PROJECT_ROOT / ".env")
    home = Path(_env("NISABA_HOME", str(PROJECT_ROOT)))
    var = Path(_env("NISABA_VAR_DIR", str(home / "var")))
    demo = home / "data" / "demo"
    return Settings(
        home=home,
        db_path=Path(_env("NISABA_DB", str(var / "nisaba.db"))),
        media_dir=Path(_env("NISABA_MEDIA_DIR", str(var / "media"))),
        models_dir=Path(_env("NISABA_MODELS_DIR", str(home / "artifacts" / "models"))),
        demo_dir=demo,
        reports_dir=home / "reports",
        sensor_csv=Path(_env("NISABA_SENSOR_CSV", str(demo / "sensors" / "farm_1_measurements.csv"))),
        daily_temperature_csv=Path(_env("NISABA_DAILY_TEMP_CSV",
                                        str(demo / "sensors" / "daily_temperature.csv"))),
        sensor_farm_id=_env("NISABA_SENSOR_FARM_ID", "Kolkata_Farm_1"),
        field_timezone=_env("NISABA_FIELD_TZ", "Asia/Kolkata"),
        latitude=float(_env("NISABA_LAT", "22.601")),
        longitude=float(_env("NISABA_LON", "88.318")),
        replay_start=_env("NISABA_REPLAY_START", "2025-03-01T08:00:00"),
        stale_after_minutes=int(_env("NISABA_STALE_MINUTES", "45")),
        weather_model=_env("NISABA_WEATHER_MODEL", "ecmwf_ifs"),
        weather_publication_delay_hours=int(_env("NISABA_WEATHER_DELAY_HOURS", "7")),
        weather_offline=_env("NISABA_WEATHER_OFFLINE", "0") == "1",
        worker_poll_seconds=float(_env("NISABA_WORKER_POLL", "1.0")),
        job_max_attempts=int(_env("NISABA_JOB_MAX_ATTEMPTS", "3")),
        job_stale_minutes=int(_env("NISABA_JOB_STALE_MINUTES", "10")),
        llm_base_url=_env("NISABA_LLM_BASE_URL", "https://api.deepseek.com"),
        llm_api_key=_env("DEEPSEEK_API_KEY", ""),
        llm_model=_env("NISABA_LLM_MODEL", "deepseek-flash"),  # DeepSeek-V4.1-Flash
        llm_effort=_env("NISABA_LLM_EFFORT", "low"),  # low | high | max
        llm_max_tokens=int(_env("NISABA_LLM_MAX_TOKENS", "8000")),
        llm_max_iterations=int(_env("NISABA_LLM_MAX_ITERATIONS", "12")),
        llm_timeout_seconds=float(_env("NISABA_LLM_TIMEOUT", "120")),
        api_url=_env("NISABA_API_URL", "http://localhost:8000"),
        api_key=_env("NISABA_API_KEY", ""),
        admin_key=_env("NISABA_ADMIN_KEY", ""),
        release=_env("NISABA_VERSION", "dev"),
        torch_threads=int(_env("NISABA_TORCH_THREADS", "4")),
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings() -> Settings:
    """Re-read the environment (used by tests that point NISABA_* elsewhere)."""
    global _settings
    _settings = load_settings()
    return _settings
