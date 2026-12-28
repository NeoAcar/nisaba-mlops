"""Pinned pretrained models: where they live, what version, and integrity checks.

artifacts/models/manifest.json pins each model to a Hugging Face repository
revision and records the SHA-256 of every file. A model is only loaded after
its files match the manifest, and every analysis stores the version it used.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from .errors import Unavailable
from .settings import get_settings


def manifest_path() -> Path:
    return get_settings().models_dir / "manifest.json"


@lru_cache(maxsize=1)
def load_manifest() -> dict:
    return json.loads(manifest_path().read_text(encoding="utf-8"))


def model_dir(name: str) -> Path:
    return get_settings().models_dir / name


def version_tag(name: str) -> str:
    entry = load_manifest()[name]
    return f"{entry['repo']}@{entry['revision'][:7]}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check(name: str, verify_hash: bool = True) -> dict:
    entry = load_manifest()[name]
    files = []
    ok = True
    for filename, spec in entry["files"].items():
        path = model_dir(name) / filename
        status = {"file": filename, "present": path.is_file()}
        if path.is_file():
            status["size_ok"] = path.stat().st_size == spec["size"]
            if verify_hash:
                status["sha256_ok"] = sha256_file(path) == spec["sha256"]
        ok = ok and status["present"] and status.get("size_ok", False) and status.get("sha256_ok", True)
        files.append(status)
    return {"name": name, "version": version_tag(name), "license": entry["license"],
            "task": entry["task"], "optional": entry.get("optional", False), "ok": ok, "files": files}


def require(name: str) -> Path:
    """Return the model folder after verifying it, or raise Unavailable."""
    status = check(name, verify_hash=True)
    if not status["ok"]:
        raise Unavailable(f"Model {name} is missing or does not match the pinned manifest; "
                          "run `python scripts/bootstrap_assets.py`")
    return model_dir(name)


def status_all(verify_hash: bool = False) -> list[dict]:
    return [check(name, verify_hash) for name in load_manifest()]
