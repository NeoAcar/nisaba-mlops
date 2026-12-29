"""Season so far, row by row: the water a row got and what it gives, compared with the other rows.

Water and harvest come from the diary. The crop still on the plants is the twin's estimate and is compared only for rows
with a photo or a recorded harvest of their own; the others borrow the field average, which would compare the
average with itself.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from statistics import median

from . import clock, twin

LOW = 0.8        # below 80 % of the middle row a difference is worth a look
SAME_WATER = 0.9
MIN_ROWS = 4     # fewer rows with evidence are not a comparison


def _share(event: dict, rows: int) -> float:
    return 1 / len(event["data"]["rows"]) if event["data"].get("rows") else 1 / rows


def scorecard(conn: sqlite3.Connection, as_of: datetime | None = None) -> dict:
    as_of = as_of or clock.replay_now(conn)
    snap = twin.snapshot(conn, as_of)
    n, start = snap["field"]["rows"], snap["field"]["transplant_date"]
    mass_g = snap["totals"]["mean_fruit_mass_g"]

    def season(kind: str) -> list[dict]:
        return [e for e in twin._events_until(conn, kind, as_of) if not start or e["occurred_at"][:10] >= start]

    waterings, harvests = season("irrigation"), season("harvest")
    unweighed = 0
    rows = []
    for r in snap["rows"]:
        k = r["row"]
        water = sum(e["data"]["litres"] * _share(e, n) for e in waterings if twin._applies(e, k))
        picked, harvested_here = 0.0, False
        for e in harvests:
            kg = e["data"].get("mass_kg") or (e["data"].get("fruit_count") or 0) * mass_g / 1000
            if kg and twin._applies(e, k):
                picked += kg * _share(e, n)
                harvested_here = harvested_here or bool(e["data"].get("rows"))
        own = bool(r["photo_samples"]) or harvested_here
        rows.append({"row": k, "water_l": round(water), "harvested_kg": round(picked, 1), "on_plants_kg": r["mass_kg"],
                     "crop_kg": round(picked + r["mass_kg"], 1), "own_evidence": own, "photos": len(r["photo_samples"]), "notes": len(r["notes"]),
                     "finding": None})
    for e in harvests:
        unweighed += not (e["data"].get("mass_kg") or e["data"].get("fruit_count"))

    mid_water = median(r["water_l"] for r in rows) if waterings else None
    known = [r["crop_kg"] for r in rows if r["own_evidence"]]
    mid_crop = median(known) if len(known) >= MIN_ROWS else None
    for r in rows:
        r["water_vs_middle"] = round(r["water_l"] / mid_water, 2) if mid_water else None
        r["crop_vs_middle"] = round(r["crop_kg"] / mid_crop, 2) if mid_crop and r["own_evidence"] else None
        if r["water_vs_middle"] is not None and r["water_vs_middle"] < LOW:
            r["finding"] = "less_water"
        elif r["crop_vs_middle"] is not None and r["crop_vs_middle"] < LOW and (r["water_vs_middle"] or 1) >= SAME_WATER:
            r["finding"] = "less_crop_same_water"
    return {"as_of": clock.iso(as_of), "since": start, "rows": rows,
            "water_l": round(sum(e["data"]["litres"] for e in waterings)), "waterings": len(waterings),
            "harvested_kg": round(sum(r["harvested_kg"] for r in rows), 1), "harvests": len(harvests),
            "harvests_without_weight": unweighed, "rows_with_evidence": len(known),
            "middle_water_l": mid_water, "middle_crop_kg": mid_crop,
            "note": "Rain is not included. A difference between rows is a reason to look, not a proven cause."}
