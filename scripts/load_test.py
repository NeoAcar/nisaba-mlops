"""Latency and throughput of a running API under concurrent readers.

    python scripts/load_test.py --api http://localhost:8010

Reads only. For each number of simultaneous clients it reports p50/p95/p99 and
requests per second. Results are merged into reports/load_test.json under --label.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from pathlib import Path

import httpx
import numpy as np

ROUTES = {"health": "/health", "moisture forecast": "/forecast/moisture", "field map": "/twin", "diary": "/events"}


def measure(api: str, path: str, clients: int, seconds: float) -> dict:
    latencies, errors, stop = [], [0], time.perf_counter() + seconds
    headers = {"X-API-Key": os.environ["NISABA_API_KEY"]} if os.environ.get("NISABA_API_KEY") else None

    def reader() -> None:
        with httpx.Client(base_url=api, timeout=30, headers=headers) as client:
            while time.perf_counter() < stop:
                started = time.perf_counter()
                try:
                    ok = client.get(path).status_code == 200
                except httpx.HTTPError:
                    ok = False
                latencies.append((time.perf_counter() - started) * 1000)
                errors[0] += not ok

    threads = [threading.Thread(target=reader) for _ in range(clients)]
    started = time.perf_counter()
    [t.start() for t in threads]
    [t.join() for t in threads]
    p50, p95, p99 = np.percentile(latencies, [50, 95, 99]).round(1)
    return {"clients": clients, "requests": len(latencies), "errors": errors[0],
            "per_second": round(len(latencies) / (time.perf_counter() - started), 1),
            "p50_ms": float(p50), "p95_ms": float(p95), "p99_ms": float(p99)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--label", default="1 API process", help="name of this setup in the report")
    parser.add_argument("--seconds", type=float, default=3)
    args = parser.parse_args()
    results = {}
    for name, path in ROUTES.items():
        httpx.get(args.api + path, timeout=60)  # first call loads the model
        results[name] = [measure(args.api, path, n, args.seconds) for n in (1, 8, 32)]
        for r in results[name]:
            print(f"{name:18} {r}")
    out = Path(__file__).resolve().parent.parent / "reports" / "load_test.json"
    report = json.loads(out.read_text()) if out.is_file() else {}
    out.write_text(json.dumps(report | {args.label: results}, indent=2))


if __name__ == "__main__":
    main()
