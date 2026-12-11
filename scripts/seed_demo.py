"""Fill a running Nisaba instance with a small, clearly labelled demo history.

    python scripts/seed_demo.py [--api http://localhost:8000]

Uses only the public API, with fixed idempotency keys, so running it twice
does not duplicate anything.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import httpx

DEMO = Path(__file__).resolve().parent.parent / "data" / "demo"

IRRIGATIONS = [("2025-02-24T07:00", 1200), ("2025-02-26T07:15", 1300)]  # whole field
# Row-level watering in the last days; row 7's drip line was skipped (a planted problem for the demo).
NOT_7 = [r for r in range(1, 13) if r != 7]
ROW_IRRIGATIONS = [("2025-02-27T07:30", 1000, NOT_7), ("2025-02-28T18:00", 1000, NOT_7),
                   ("2025-03-01T07:00", 600, [1, 2, 3, 4, 5, 6])]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000")
    args = parser.parse_args()
    api = httpx.Client(base_url=args.api, timeout=60)

    def post(path, key=None, **kw):
        r = api.post(path, headers={"Idempotency-Key": key} if key else None, **kw)
        r.raise_for_status()
        return r.json()

    api.post("/clock", json={"now": "2025-03-01T08:00:00"}).raise_for_status()
    api.patch("/field/profile", json={"changes": {
        "name": "Domates tarlası", "cultivar": "New Girl", "transplant_date": "2025-01-10",
        "area_m2": 600, "row_count": 12, "row_length_m": 40, "plants_per_row": 100,
        "trusses_per_plant": 6}}).raise_for_status()
    for when, litres in IRRIGATIONS:
        post("/events", f"seed-irr-{when}", json={"kind": "irrigation", "occurred_at": when,
                                                  "data": {"litres": litres, "method": "drip"}})
    for when, litres, rows in ROW_IRRIGATIONS:
        post("/events", f"seed-row-irr-{when}", json={"kind": "irrigation", "occurred_at": when,
                                                      "data": {"litres": litres, "method": "drip", "rows": rows}})
    post("/events", "seed-weight", json={"kind": "sample_weight", "occurred_at": "2025-02-28T10:00",
                                         "data": {"sampled_fruit_count": 10, "total_mass_g": 1180,
                                                  "note": "3. karıktan 10 domates tartıldı"}})
    post("/events", "seed-obs", json={"kind": "observation", "occurred_at": "2025-02-28T10:05",
                                      "data": {"note": "Alt yapraklarda koyu kahverengi lekeler var",
                                               "rows": [7]}})
    jobs = []
    for i in range(6):
        path = DEMO / "fruit" / "images" / f"pap_{i:02d}.jpg"
        item = post("/media", files={"file": (path.name, path.read_bytes(), "image/jpeg")},
                    data={"kind_hint": "fruit"})
        # each photo shows 2 trusses in row i+1 (set again on re-runs: a duplicate upload keeps old fields)
        api.patch(f"/media/{item['id']}", json={"changes": {
            "sample_id": f"row-{i + 1}-trusses-1-2", "sample_unit": "truss", "sample_amount": 2,
            "capture_time": "2025-03-01T07:45:00",
            "row_number": i + 1}}).raise_for_status()
        jobs.append(post("/analyses", f"seed-fruit-{i}", json={"media_id": item["id"], "task": "fruit"}))
    for name in ("Tomato___Early_blight.jpg", "Tomato___healthy.jpg"):
        path = DEMO / "leaf" / name
        item = post("/media", files={"file": (path.name, path.read_bytes(), "image/jpeg")},
                    data={"kind_hint": "leaf"})
        jobs.append(post("/analyses", f"seed-leaf-{name}", json={"media_id": item["id"], "task": "leaf"}))
    deadline = time.time() + 300
    pending = {j["id"] for j in jobs}
    while pending and time.time() < deadline:
        pending = {j for j in pending if api.get(f"/jobs/{j}").json()["status"] in ("queued", "running")}
        time.sleep(1)
    print(f"Seeded. Jobs still pending: {sorted(pending) or 'none'} (is the worker running?)")


if __name__ == "__main__":
    main()
