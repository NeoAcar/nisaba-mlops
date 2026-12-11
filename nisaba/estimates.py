"""Traceable estimates: visible-crop quantity and first ripe harvest.

Each estimate is stored with its inputs (record IDs, weather run, method
version) so it can be explained and reproduced later, and is never silently
recomputed when inputs change.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from . import analysis, clock, db, harvest, quantity, records, sensors, weather
from .errors import InvalidInput, NotFound, Unavailable


def _store(conn: sqlite3.Connection, kind: str, inputs: dict, result: dict, method: str, as_of) -> dict:
    cur = conn.execute(
        "INSERT INTO estimates(field_id, kind, inputs, result, method_version, as_of, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (records.FIELD_ID, kind, db.dumps(inputs), db.dumps(result), method, clock.iso(as_of), clock.wall_iso()),
    )
    return get_estimate(conn, cur.lastrowid)


def get_estimate(conn: sqlite3.Connection, estimate_id: int) -> dict:
    row = conn.execute("SELECT * FROM estimates WHERE id = ?", (estimate_id,)).fetchone()
    if row is None:
        raise NotFound(f"No estimate with id {estimate_id}")
    return db.row_to_dict(row, ("inputs", "result"))


def list_estimates(conn: sqlite3.Connection, kind: str | None = None, limit: int = 20) -> list[dict]:
    if kind:
        rows = conn.execute("SELECT id FROM estimates WHERE kind = ? ORDER BY id DESC LIMIT ?", (kind, limit))
    else:
        rows = conn.execute("SELECT id FROM estimates ORDER BY id DESC LIMIT ?", (limit,))
    return [get_estimate(conn, r["id"]) for r in rows.fetchall()]


# --------------------------------------------------------------------------- quantity

def units_from_profile(profile: dict, unit: str) -> int | None:
    rows, plants, trusses = profile.get("row_count"), profile.get("plants_per_row"), profile.get("trusses_per_plant")
    if unit == "row":
        return rows
    if unit == "plant" and rows and plants:
        return rows * plants
    if unit == "truss" and rows and plants and trusses:
        return round(rows * plants * trusses)
    if unit == "meter" and rows and profile.get("row_length_m"):
        return round(rows * profile["row_length_m"])
    return None


def estimate_quantity(conn: sqlite3.Connection, run_ids: list[int], *, unit: str,
                      units_in_field: int | None = None, mean_fruit_mass_g: float | None = None) -> dict:
    if not run_ids:
        raise InvalidInput("run_ids must list at least one fruit analysis run")
    profile = records.get_profile(conn)
    samples, media_ids = [], []
    for run_id in dict.fromkeys(int(r) for r in run_ids):
        run = analysis.get_run(conn, run_id)
        if run["task"] != "fruit":
            raise InvalidInput(f"Run {run_id} is a {run['task']} analysis, not a fruit count")
        item = conn.execute("SELECT id, sample_id, sample_unit, sample_amount, row_number FROM media WHERE id = ?",
                            (run["media_id"],)).fetchone()
        if item["sample_unit"] and item["sample_unit"] != unit:
            raise InvalidInput(f"Photo {item['id']} was recorded as one {item['sample_unit']}, not one {unit}")
        samples.append({"run_id": run_id, "count": run["effective_count"], "ripe_count": run["effective_ripe_count"],
                        "sample_id": item["sample_id"] or f"media-{item['id']}",
                        "amount": item["sample_amount"] or 1, "row": item["row_number"],
                        "corrected": run["correction"] is not None})
        media_ids.append(item["id"])
    units_source = "given"
    if units_in_field is None:
        units_in_field = units_from_profile(profile, unit)
        units_source = "field_profile"
        if units_in_field is None:
            raise InvalidInput(f"Number of {unit}s in the field is unknown; give units_in_field or set "
                               "row_count / row_length_m / plants_per_row / trusses_per_plant in the field profile")
    mass_source = None
    weight_event = None
    if mean_fruit_mass_g is not None:
        mass_source = "given"
    else:
        weight_event = records.latest_mean_fruit_mass(conn)
        if weight_event:
            mean_fruit_mass_g = weight_event["data"]["mean_fruit_mass_g"]
            mass_source = f"sample_weight event {weight_event['id']}"
    result = quantity.scale_samples(samples, unit=unit, units_in_field=units_in_field,
                                    mean_fruit_mass_g=mean_fruit_mass_g)
    result["units_source"] = units_source
    result["mass_source"] = mass_source
    inputs = {"run_ids": [s["run_id"] for s in samples], "media_ids": media_ids, "samples": samples,
              "unit": unit, "units_in_field": units_in_field, "mean_fruit_mass_g": mean_fruit_mass_g,
              "sample_weight_event_id": weight_event["id"] if weight_event else None}
    return _store(conn, "quantity", inputs, result, quantity.METHOD_VERSION, clock.replay_now(conn))


# --------------------------------------------------------------------------- first harvest

def estimate_first_harvest(conn: sqlite3.Connection, cultivar: str | None = None,
                           transplant_date: str | None = None) -> dict:
    profile = records.get_profile(conn)
    cultivar = cultivar or profile.get("cultivar")
    transplant = transplant_date or profile.get("transplant_date")
    if not cultivar or not transplant:
        raise InvalidInput("Cultivar and transplant date are needed (give them or set them in the field profile)")
    if cultivar not in harvest.HARVEST_FDD:
        raise InvalidInput(f"No degree-day profile for {cultivar!r}; supported: {sorted(harvest.HARVEST_FDD)}")
    as_of = clock.replay_now(conn)
    start = clock.parse_date(transplant)
    if start > as_of.date():
        raise InvalidInput("Transplant date is after the current field date")

    first_obs, last_obs = sensors.daily_coverage()
    yesterday = as_of.date() - timedelta(days=1)
    observed = sensors.daily_temperatures(start, yesterday)
    days: list[harvest.WeatherDay] = []
    cursor = start
    while cursor <= yesterday:
        if cursor not in observed:
            raise InvalidInput(f"No observed temperature for {cursor} (history covers {first_obs}..{last_obs}); "
                               "the degree-day sum needs every day since transplant")
        tmin, tmax = observed[cursor]
        days.append(harvest.WeatherDay(cursor, tmin, tmax, "observation:EcoIrrigate daily temperature"))
        cursor += timedelta(days=1)
    weather_note = None
    try:
        forecast_days = weather.forecast_daily_minmax(conn, as_of)
    except Unavailable as exc:
        forecast_days = []
        weather_note = f"Forecast unavailable ({exc}); only observed days were used."
    for fd in forecast_days:
        if fd["day"] != cursor:
            break
        days.append(harvest.WeatherDay(fd["day"], fd["tmin_c"], fd["tmax_c"], fd["provenance"]))
        cursor += timedelta(days=1)

    result = harvest.estimate_first_harvest(cultivar, start, days)
    result.update({
        "transplant_date": start.isoformat(),
        "as_of": clock.iso(as_of),
        "observed_days": len(observed),
        "forecast_days": len(days) - len(observed),
        "last_day_with_temperature": days[-1].day.isoformat() if days else None,
        "caveats": [
            "OSU degree-day targets were derived in western Oregon; transfer to this location is not validated.",
            "Assumes transplant at the 3-5 true leaf stage.",
        ],
    })
    if weather_note:
        result["weather_note"] = weather_note
    if result["status"] == "beyond_available_horizon":
        result["message"] = (f"{result['remaining_fdd']:.0f} °F degree-days are still needed after "
                             f"{result['last_day_with_temperature']}; no date is given beyond the forecast horizon.")
    inputs = {"cultivar": cultivar, "transplant_date": start.isoformat(),
              "weather_run": forecast_days[0]["provenance"] if forecast_days else None}
    return _store(conn, "first_harvest", inputs, result, harvest.MODEL_VERSION, as_of)
