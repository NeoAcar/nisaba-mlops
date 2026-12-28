"""Put pinned model files and demo data in place, and verify their checksums.

Models: copied from the local research folder when present, otherwise
downloaded from Hugging Face at the pinned revision. Every file must match the
SHA-256 in artifacts/models/manifest.json.

    python scripts/bootstrap_assets.py [--optional] [--weather]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MANIFEST = ROOT / "artifacts" / "models" / "manifest.json"
DEMO = ROOT / "data" / "demo"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_models(research: Path, with_optional: bool = False) -> None:
    manifest = json.loads(MANIFEST.read_text())
    for name, entry in manifest.items():
        if entry.get("optional") and not with_optional:
            print(f"skipped {name} (optional, {sum(f['size'] for f in entry['files'].values()) / 1e6:.0f} MB; use --optional)")
            continue
        folder = MANIFEST.parent / name
        folder.mkdir(parents=True, exist_ok=True)
        for filename, spec in entry["files"].items():
            target = folder / filename
            if target.is_file() and sha256(target) == spec["sha256"]:
                print(f"ok      {name}/{filename}")
                continue
            local = research / spec["research_path"]
            if local.is_file() and sha256(local) == spec["sha256"]:
                shutil.copy2(local, target)
                print(f"copied  {name}/{filename} from {local}")
            else:
                from huggingface_hub import hf_hub_download
                path = hf_hub_download(entry["repo"], spec["repo_path"], revision=entry["revision"])
                shutil.copy2(path, target)
                print(f"fetched {name}/{filename} from {entry['repo']}@{entry['revision'][:7]}")
            if sha256(target) != spec["sha256"]:
                target.unlink()
                raise SystemExit(f"Checksum mismatch for {name}/{filename}")


def copy_demo_data(research: Path) -> None:
    pairs = {
        "farm_1_measurements.csv": DEMO / "sensors" / "farm_1_measurements.csv",
        "8x4v7yy3ds/daily_temperature_extracted.csv": DEMO / "sensors" / "daily_temperature.csv",
        "8x4v7yy3ds/DATA_DICTIONARY.md": DEMO / "sensors" / "ECOIRRIGATE_DATA_DICTIONARY.md",
        "tomato-validation/sample-manifest.json": DEMO / "fruit" / "sample-manifest.json",
        "disease-examples/manifest.json": DEMO / "leaf" / "manifest.json",
        "disease-examples/Tomato___Early_blight.jpg": DEMO / "leaf" / "Tomato___Early_blight.jpg",
        "disease-examples/Tomato___Late_blight.jpg": DEMO / "leaf" / "Tomato___Late_blight.jpg",
        "tomato-healthy-example.jpg": DEMO / "leaf" / "Tomato___healthy.jpg",
    }
    for folder in ("images", "labels"):
        for src in sorted((research / "tomato-validation" / folder).glob("*")):
            pairs[str(src.relative_to(research))] = DEMO / "fruit" / folder / src.name
    for rel, target in pairs.items():
        src = research / rel
        if target.is_file():
            continue
        if not src.is_file():
            print(f"missing {rel} (skipped)")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        print(f"copied  {target.relative_to(ROOT)}")


def prefetch_weather(start: str, end: str) -> None:
    """Cache archived forecast runs for an offline demo window (00/12 UTC runs)."""
    import httpx
    from nisaba import weather
    from nisaba.settings import get_settings
    s = get_settings()
    folder = DEMO / "weather"
    folder.mkdir(parents=True, exist_ok=True)
    run = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    stop = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)
    while run <= stop:
        target = folder / f"{s.weather_model}_{run:%Y%m%dT%H}.json"
        if not target.is_file():
            params = {"latitude": s.latitude, "longitude": s.longitude, "hourly": ",".join(weather.VARIABLES),
                      "models": s.weather_model, "run": f"{run:%Y-%m-%dT%H:%M}", "forecast_days": 10,
                      "timezone": "GMT"}
            response = httpx.get(weather.ENDPOINT, params=params, timeout=30)
            if response.status_code == 200 and "hourly" in response.json():
                target.write_text(response.text, encoding="utf-8")
                print(f"weather {target.name}")
            else:
                print(f"weather {run:%Y-%m-%d %H}Z unavailable: {response.text[:120]}")
        run += timedelta(hours=12)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--research-dir", default=str(ROOT / "agropilot-research"))
    parser.add_argument("--optional", action="store_true", help="also fetch Chronos-2 (fallback and benchmark)")
    parser.add_argument("--weather", action="store_true", help="prefetch forecast runs for the demo window")
    parser.add_argument("--weather-start", default="2025-02-20T00")
    parser.add_argument("--weather-end", default="2025-03-20T12")
    args = parser.parse_args()
    research = Path(args.research_dir)
    fetch_models(research, args.optional)
    copy_demo_data(research)
    if args.weather:
        prefetch_weather(args.weather_start, args.weather_end)
    print("done")


if __name__ == "__main__":
    main()
