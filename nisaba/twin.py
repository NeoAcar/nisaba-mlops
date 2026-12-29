"""Lightweight digital twin of the field: one consistent picture per row (karık).

Not a physics simulator. It combines what the system already knows with a few
simple, documented rules so every number on the field map has a source:

* moisture: the field sensor reading (replay) is the field average; rows differ
  by a small fixed offset plus a decaying bump after a row-specific irrigation
  entry, re-centred so the row average equals the sensor.
* crop stage: degree-days since transplant (same single-sine method and OSU
  cultivar targets as the first-harvest estimate). Truss k sets fruit at
  0.38*T + k*0.055*T; its fruit start colouring at 88 % of a 0.62*T ripening
  period and are first ripe at 100 %, so the first truss gives the first ripe
  fruit exactly at the cultivar target T. Rows get a +/-4 % vigour factor.
* photo calibration: an analysed photo's coloured share (half-ripe + ripe) is
  turned into the degree-day point where the model shows that share for the
  photographed trusses (the lowest ones). The difference to the model at the
  photo's field time is a per-row offset that stays with the row as time
  moves on, so a row that photos show to be ahead keeps ripening ahead.
  Offsets are blended with the field average like fruit per truss.
* fruit per truss: from the grower's analysed photos of that row (count divided
  by the photo's coverage), blended with the field average as if it were one more
  photo; rows without photos use the field average; with no photos at all a
  default of about 5 (labelled "model default").
* mass: mean fruit mass from the latest weighed sample, else 100 g (labelled).

Seeded per field, so the same records always give the same picture.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import date, datetime, timedelta
from statistics import mean, pstdev

import numpy as np

from . import analysis, clock, plan, records, sensors, weather
from .errors import NisabaError
from .harvest import HARVEST_FDD, degree_days

METHOD_VERSION = "twin-rules-v2"
DEFAULTS = {"row_count": 12, "row_length_m": 40.0, "plants_per_m": 2.5, "trusses_per_plant": 6,
            "fruit_per_truss": 5.0, "fruit_mass_g": 100.0}
SET_START, SET_STEP, RIPEN = 0.38, 0.055, 0.62  # fractions of the cultivar's degree-day target
COLOR_FROM, COLOR_SPAN = 0.88, 0.20              # truss progress: fruit turn colour from 0.88 to 1.08
RIPE_SPAN = 0.15                                 # ...and are ripe from 1.0 to 1.15 (first ripe at 1.0)
BUMP_PER_LITRE, BUMP_MAX, BUMP_TAU_H = 0.025, 4.0, 36.0  # points of moisture per litre per row
JUST_IRRIGATED_H = 6
SHRINK = 1.0  # weight of the field average, in photos, when blending a row's own photos


def _rng(row: int) -> np.random.Generator:
    return np.random.default_rng(1009 * row + 17)


def _geometry(profile: dict) -> dict:
    rows = int(profile.get("row_count") or DEFAULTS["row_count"])
    length = float(profile.get("row_length_m") or DEFAULTS["row_length_m"])
    plants = int(profile.get("plants_per_row") or round(length * DEFAULTS["plants_per_m"]))
    trusses = float(profile.get("trusses_per_plant") or DEFAULTS["trusses_per_plant"])
    assumed = [k for k, v in (("row_count", profile.get("row_count")), ("row_length_m", profile.get("row_length_m")),
                              ("plants_per_row", profile.get("plants_per_row")),
                              ("trusses_per_plant", profile.get("trusses_per_plant"))) if not v]
    return {"rows": rows, "row_length_m": length, "plants_per_row": plants, "trusses_per_plant": trusses,
            "assumed": assumed}


def _events_until(conn: sqlite3.Connection, kind: str, as_of: datetime, days: int | None = None) -> list[dict]:
    start = clock.iso(as_of - timedelta(days=days)) if days else None
    events = records.list_events(conn, kind, start=start, limit=500)
    return [e for e in events if clock.parse_time(e["occurred_at"]) <= as_of]


def _applies(event: dict, row: int) -> bool:
    rows = event["data"].get("rows")
    return not rows or row in rows


# --------------------------------------------------------------------------- temperature and stages

def _degree_day_series(start: date, as_of: datetime, conn: sqlite3.Connection) -> tuple[list[tuple[date, float, str]], list[str]]:
    """Daily F-DD from transplant to yesterday (observed), then forecast, then recent-average extrapolation."""
    notes = []
    today = as_of.date()
    observed = sensors.daily_temperatures(start, today - timedelta(days=1))
    days: list[tuple[date, float, str]] = []
    d = start
    while d < today:
        if d in observed:
            days.append((d, degree_days(*observed[d]), "observed"))
        else:
            days.append((d, float("nan"), "missing"))
        d += timedelta(days=1)
    known = [v for _, v, s in days if s == "observed"]
    if not known and days:
        raise NisabaError("No observed temperatures since the transplant date", 422)
    fill = mean(known) if known else 0.0
    missing = sum(1 for _, _, s in days if s == "missing")
    if missing:
        notes.append(f"{missing} day(s) without temperature were filled with the period average.")
        days = [(dd, fill if s == "missing" else v, s) for dd, v, s in days]
    future: list[tuple[date, float, str]] = []
    try:
        for fd in weather.forecast_daily_minmax(conn, as_of):
            if fd["day"] >= today:
                future.append((fd["day"], degree_days(fd["tmin_c"], fd["tmax_c"]), "forecast"))
    except NisabaError:
        notes.append("No forecast available; future days use the recent average.")
    recent = [v for _, v, _ in days[-7:]] or [fill]
    rate = mean(recent)
    last = future[-1][0] if future else today - timedelta(days=1)
    for i in range(1, 90):
        future.append((last + timedelta(days=i), rate, "recent-average"))
    return days + future, notes


def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _stages(acc: float, target: float, trusses: float, fruit_per_truss: float, plants: int,
            only_first: int | None = None) -> dict:
    """Fruit by stage for set trusses; fruit on a truss change colour gradually (lowest fruit first)."""
    green = half = ripe = 0.0
    set_trusses = 0
    count = int(math.ceil(trusses)) if only_first is None else min(int(math.ceil(trusses)), only_first)
    for k in range(count):
        weight = min(1.0, trusses - k)  # fractional last truss
        set_at = (SET_START + k * SET_STEP) * target
        if acc < set_at:
            break
        set_trusses += 1
        fruit = fruit_per_truss * plants * weight
        progress = (acc - set_at) / (RIPEN * target)
        coloured = _clamp((progress - COLOR_FROM) / COLOR_SPAN)
        ripe_part = min(coloured, _clamp((progress - 1.0) / RIPE_SPAN))
        green += fruit * (1 - coloured)
        half += fruit * (coloured - ripe_part)
        ripe += fruit * ripe_part
    return {"green": green, "half": half, "ripe": ripe, "set_trusses": set_trusses}


def _coloured_share(acc: float, target: float, trusses: float, only_first: int | None) -> float:
    st = _stages(acc, target, trusses, 1, 1, only_first)
    total = st["green"] + st["half"] + st["ripe"]
    return (st["half"] + st["ripe"]) / total if total else 0.0


def _calibrate(share: float, acc_at_photo: float, target: float, trusses: float, only_first: int | None) -> float:
    """Degree-day offset that makes the model's coloured share match the photo (0 if they already agree)."""
    def boundary(goal: float, strict: bool) -> float:
        lo, hi = 0.0, 3 * target
        for _ in range(50):
            mid = (lo + hi) / 2
            value = _coloured_share(mid, target, trusses, only_first)
            if value > goal if strict else value >= goal:
                hi = mid
            else:
                lo = mid
        return hi
    if share <= 0.02:      # photo shows no colour: model may be at most at the point colour starts
        return min(0.0, boundary(0.0, strict=True) - acc_at_photo)
    if share >= 0.98:      # all coloured: model must be at least where everything is coloured
        return max(0.0, boundary(0.98, strict=False) - acc_at_photo)
    return boundary(share, strict=False) - acc_at_photo


# --------------------------------------------------------------------------- photos

def _photo_samples(conn: sqlite3.Connection, geometry: dict, set_trusses: int,
                   as_of: datetime) -> dict[int, list[dict]]:
    """Per row: analysed fruit photos taken up to as_of, with fruit per truss and coloured share."""
    out: dict[int, list[dict]] = {}
    per_m = geometry["plants_per_row"] / geometry["row_length_m"]
    for item in conn.execute("SELECT id, sample_unit, sample_amount, row_number, capture_time FROM media "
                             "WHERE row_number IS NOT NULL AND kind_hint != 'leaf'").fetchall():
        taken = clock.parse_time(item["capture_time"]) if item["capture_time"] else None
        if taken is not None and taken > as_of:
            continue  # not taken yet at this field time
        runs = analysis.list_runs(conn, "fruit", item["id"], 1)
        if not runs or not item["sample_unit"] or not runs[0]["effective_count"]:
            continue
        run = runs[0]
        per_unit = run["effective_count"] / (item["sample_amount"] or 1)
        trusses_seen = max(set_trusses, 1)
        per_truss = {"truss": per_unit, "plant": per_unit / trusses_seen,
                     "meter": per_unit / (per_m * trusses_seen),
                     "row": per_unit / (geometry["plants_per_row"] * trusses_seen)}[item["sample_unit"]]
        half = (run["result"].get("ripeness_counts") or {}).get("half_ripe", 0)
        coloured = min(run["effective_count"], (run["effective_ripe_count"] or 0) + half)
        out.setdefault(item["row_number"], []).append(
            {"media_id": item["id"], "run_id": run["id"], "count": run["effective_count"],
             "coloured": coloured, "coloured_share": round(coloured / run["effective_count"], 3),
             "taken_at": clock.iso(taken) if taken else None,
             "unit": item["sample_unit"], "amount": item["sample_amount"] or 1, "fruit_per_truss": per_truss,
             "corrected": run["correction"] is not None})
    return out


# --------------------------------------------------------------------------- snapshot

def moisture_context(conn: sqlite3.Connection, as_of: datetime, status: dict | None = None,
                     geo: dict | None = None) -> dict:
    """What the row moisture rule needs: sensor value, threshold, recent watering and fixed row offsets."""
    status = status or sensors.field_status(as_of)
    geo = geo or _geometry(records.get_profile(conn))
    rows = geo["rows"]
    return {"rows": rows, "base": status.get("latest", {}).get("soil_moisture_pct"),
            "threshold": status.get("review_rule", {}).get("low_moisture_threshold_pct"),
            "irrigations": _events_until(conn, "irrigation", as_of, days=30),
            "offsets": {r: float(_rng(r).normal(0, 0.35)) for r in range(1, rows + 1)}}


def row_deviations(ctx: dict, at: datetime) -> dict[int, float]:
    """Each row's moisture minus the field sensor at time `at` (rows average to the sensor).

    Row-specific watering adds a bump that fades with time; whole-field watering is already in the sensor.
    """
    raw = {}
    for r, offset in ctx["offsets"].items():
        b = 0.0
        for e in ctx["irrigations"]:
            rows = e["data"].get("rows")
            if rows and r in rows:
                age_h = (at - clock.parse_time(e["occurred_at"])).total_seconds() / 3600
                if age_h >= 0:
                    b += min(BUMP_MAX, BUMP_PER_LITRE * e["data"]["litres"] / len(rows)) * math.exp(-age_h / BUMP_TAU_H)
        raw[r] = offset + b
    centre = mean(raw.values())
    return {r: v - centre for r, v in raw.items()}


def _weather_block(conn: sqlite3.Connection, as_of: datetime, status: dict) -> dict | None:
    try:
        fc = weather.forecast(conn, as_of, 72)
    except NisabaError:
        return None
    days: dict[date, list[dict]] = {}
    for h in fc["hourly"]:
        days.setdefault(clock.parse_time(h["time"]).date(), []).append(h)
    out = []
    for d in sorted(days)[:3]:
        hs = days[d]
        temps = [h["temperature_c"] for h in hs if h["temperature_c"] is not None]
        rain = sum(h["precipitation_mm"] or 0 for h in hs)
        if not temps:
            continue
        tmax = max(temps)
        icon = "rain" if rain >= 2 else "showers" if rain >= 0.3 else "hot" if tmax >= 33 else "sun"
        out.append({"date": d.isoformat(), "tmin_c": round(min(temps), 1), "tmax_c": round(tmax, 1),
                    "rain_mm": round(rain, 1), "icon": icon, "hours": len(hs)})
    now = None
    if status.get("latest"):
        now = {"air_temperature_c": round(status["latest"]["air_temperature_c"], 1), "source": "field sensor"}
    first = fc["hourly"][0] if fc["hourly"] else None
    if first and first.get("relative_humidity_pct") is not None and now is not None:
        now["relative_humidity_pct"] = round(first["relative_humidity_pct"])
    return {"now": now, "days": out, "run_utc": fc["run_utc"]}


def snapshot(conn: sqlite3.Connection, as_of: datetime | None = None) -> dict:
    as_of = as_of or clock.replay_now(conn)
    profile = records.get_profile(conn)
    geo = _geometry(profile)
    status = sensors.field_status(as_of)
    notes: list[str] = []
    alerts: list[dict] = []

    # --- moisture
    mctx = moisture_context(conn, as_of, status, geo)
    base, threshold, irrigations = mctx["base"], mctx["threshold"], mctx["irrigations"]
    last_irr = {}
    for r in range(1, geo["rows"] + 1):
        for e in irrigations:  # newest first
            if _applies(e, r):
                last_irr[r] = e
                break
    deviation = row_deviations(mctx, as_of)

    # --- crop stage
    cultivar = profile.get("cultivar")
    target = HARVEST_FDD.get(cultivar) or mean(HARVEST_FDD.values())
    if cultivar not in HARVEST_FDD:
        notes.append(f"Cultivar {cultivar!r} has no degree-day target; the average of supported cultivars is used.")
    transplant = clock.parse_date(profile["transplant_date"]) if profile.get("transplant_date") else None
    series, dd_notes = ([], [])
    if transplant:
        series, dd_notes = _degree_day_series(transplant, as_of, conn)
    notes += dd_notes
    acc_today = sum(v for d, v, _ in series if d < as_of.date())

    mass_event = records.latest_mean_fruit_mass(conn)
    mass_g = mass_event["data"]["mean_fruit_mass_g"] if mass_event else DEFAULTS["fruit_mass_g"]
    mass_source = f"sample_weight event #{mass_event['id']}" if mass_event else "default 100 g (no weighed sample)"

    base_set = _stages(acc_today, target, geo["trusses_per_plant"], 1, 1)["set_trusses"]
    photos = _photo_samples(conn, geo, base_set, as_of)
    photo_values = [p["fruit_per_truss"] for ps in photos.values() for p in ps]
    field_fpt = mean(photo_values) if photo_values else None

    def acc_until(day: date, vigour: float) -> float:
        return sum(v for d, v, _ in series if d < day) * vigour

    # ripeness calibration: degree-day offset per photo (photographed trusses = the lowest ones)
    if transplant:
        for r, ps in photos.items():
            vig = float(_rng(r).uniform(0.96, 1.04))
            for p in ps:
                day = clock.parse_date(p["taken_at"][:10]) if p["taken_at"] else as_of.date()
                first_n = max(1, round(p["amount"])) if p["unit"] == "truss" else None
                p["dd_offset"] = round(_calibrate(p["coloured_share"], acc_until(day, vig), target,
                                                  geo["trusses_per_plant"], first_n), 1)
    past = [v for d, v, _ in series if d < as_of.date()][-7:]
    dd_per_day = mean(past) if past else None
    to_days = (lambda dd: round(dd / dd_per_day) if dd_per_day else None)
    offset_values = [p["dd_offset"] for ps in photos.values() for p in ps if "dd_offset" in p]
    field_offset = mean(offset_values) if offset_values else 0.0

    observations = _events_until(conn, "observation", as_of, days=14)
    harvests = _events_until(conn, "harvest", as_of)
    media_counts = dict(conn.execute("SELECT row_number, COUNT(*) FROM media WHERE row_number IS NOT NULL "
                                     "GROUP BY row_number").fetchall())

    rows_out = []
    for r in range(1, geo["rows"] + 1):
        rng = _rng(r)
        vigour = float(rng.uniform(0.96, 1.04))  # first draw: same value as in the calibration above
        default_fpt = float(rng.uniform(4.2, 5.8))
        if r in photos:
            # shrink a row's few photos toward the field average (one photo is noisy)
            own = [p["fruit_per_truss"] for p in photos[r]]
            fpt = (sum(own) + SHRINK * field_fpt) / (len(own) + SHRINK)
            fpt_source = "photo of this row, blended with field average"
        elif field_fpt is not None:
            fpt, fpt_source = field_fpt, "average of photographed rows"
        else:
            fpt, fpt_source = default_fpt, "model default"
        own_offsets = [p["dd_offset"] for p in photos.get(r, []) if "dd_offset" in p]
        if own_offsets:
            dd_offset = (sum(own_offsets) + SHRINK * field_offset) / (len(own_offsets) + SHRINK)
            stage_source = "photo of this row, blended with field average"
        elif offset_values:
            dd_offset, stage_source = field_offset, "photos of other rows"
        else:
            dd_offset, stage_source = 0.0, "temperature model"
        acc = max(0.0, acc_today * vigour + dd_offset)
        st = _stages(acc, target, geo["trusses_per_plant"], fpt, geo["plants_per_row"]) if transplant else \
            {"green": 0, "half": 0, "ripe": 0, "set_trusses": 0}
        harvested = 0.0
        for h in harvests:
            if _applies(h, r):
                share = 1 / (len(h["data"]["rows"]) if h["data"].get("rows") else geo["rows"])
                n = h["data"].get("fruit_count") or ((h["data"].get("mass_kg") or 0) * 1000 / mass_g)
                harvested += n * share
        ripe = max(0.0, st["ripe"] - harvested)
        total = st["green"] + st["half"] + ripe
        first_ripe = None
        if transplant:
            running = dd_offset
            for d, v, src in series:
                running += v * vigour
                if running >= target:
                    first_ripe = {"date": d.isoformat(),
                                  "temperature_basis": {"observed": "measured temperatures"}.get(src, src)}
                    break
        moisture = None if base is None else round(base + deviation[r], 2)
        last = last_irr.get(r)
        state = "unknown"
        if moisture is not None:
            recent = last and (as_of - clock.parse_time(last["occurred_at"])).total_seconds() < JUST_IRRIGATED_H * 3600
            state = "dry" if threshold is not None and moisture < threshold else "just_irrigated" if recent else "ok"
        row_notes = [{"event_id": o["id"], "note": o["data"]["note"], "occurred_at": o["occurred_at"]}
                     for o in observations if o["data"].get("rows") and r in o["data"]["rows"]]
        rows_out.append({
            "row": r,
            "moisture_pct": moisture, "moisture_state": state,
            "last_irrigation": None if not last else {"event_id": last["id"], "occurred_at": last["occurred_at"],
                                                      "litres": last["data"]["litres"],
                                                      "rows": last["data"].get("rows")},
            "fruit": {"total": round(total), "green": round(st["green"]), "half_ripe": round(st["half"]),
                      "ripe": round(ripe), "harvested": round(harvested)},
            "mass_kg": round(total * mass_g / 1000, 1),
            "fruit_per_truss": round(fpt, 2), "fruit_per_truss_source": fpt_source,
            "stage_source": stage_source, "photo_offset_fdd": round(dd_offset, 1),
            "photo_offset_days": to_days(dd_offset),
            "trusses_set": st["set_trusses"],
            "degree_days": round(acc, 1), "first_ripe": first_ripe,
            "photos": int(media_counts.get(r, 0)), "photo_samples": photos.get(r, []),
            "notes": row_notes,
        })

    totals = {k: sum(r["fruit"][k] for r in rows_out) for k in ("total", "green", "half_ripe", "ripe", "harvested")}
    kg = totals["total"] * mass_g / 1000
    if len(photo_values) > 1 and field_fpt:
        rel = (pstdev(photo_values) * math.sqrt(len(photo_values) / (len(photo_values) - 1))
               / math.sqrt(len(photo_values))) / field_fpt  # standard error of the photo mean
        range_basis = f"± one standard error of {len(photo_values)} photo samples"
    else:
        rel, range_basis = 0.3, "± 30 % (fewer than 2 photo samples)"
    kg_range = [round(kg * max(0.0, 1 - rel)), round(kg * (1 + rel))]
    first_dates = [r["first_ripe"]["date"] for r in rows_out if r["first_ripe"]]
    first = min(first_dates) if first_dates else None

    # --- alerts (most important first)
    for r in rows_out:
        if r["moisture_state"] == "dry":
            last = r["last_irrigation"]
            age = f", last watered {last['occurred_at'][:16].replace('T', ' ')}" if last else ", no watering recorded"
            alerts.append({"level": "high", "row": r["row"], "kind": "dry", "moisture_pct": r["moisture_pct"],
                           "threshold_pct": threshold, "last_irrigation": last,
                           "text": f"Row {r['row']} is dry: {r['moisture_pct']:.1f}% (review level {threshold:.1f}%){age}."})
    for r in rows_out:
        for n in r["notes"]:
            alerts.append({"level": "medium", "row": r["row"], "kind": "note", "note": n["note"],
                           "event_id": n["event_id"],
                           "text": f"Row {r['row']}: {n['note']} (observation #{n['event_id']})."})
    forecast = _forecast_block(conn, as_of, rows_out)
    if forecast:
        for f in forecast["rows"]:
            if f["dry_now"]:
                continue
            when = f["below_threshold_at"] or f["below_threshold_at_earliest"]
            if when:
                alerts.append({"level": "medium" if f["below_threshold_at"] else "low", "row": f["row"],
                               "kind": "dry_soon", "at": when, "likely": bool(f["below_threshold_at"]),
                               "text": f"Row {f['row']} may drop below the review level around {when[:16]} "
                                       f"if not watered ({'likely' if f['below_threshold_at'] else 'possible'})."})
    if status.get("status") == "stale":
        alerts.append({"level": "high", "row": None, "kind": "sensor", "text": status.get("message", "Sensor data is stale.")})
    wx = _weather_block(conn, as_of, status)
    if wx:
        rain = sum(d["rain_mm"] for d in wx["days"])
        hottest = max((d["tmax_c"] for d in wx["days"]), default=None)
        if rain >= 5:
            alerts.append({"level": "low", "row": None, "kind": "rain", "rain_mm": round(rain, 1),
                           "text": f"Rain expected: {rain:.0f} mm in the next 3 days."})
        if hottest is not None and hottest >= 33:
            alerts.append({"level": "medium", "row": None, "kind": "heat", "tmax_c": hottest,
                           "text": f"Heat ahead: up to {hottest:.0f} °C."})
    if first:
        days_left = (date.fromisoformat(first) - as_of.date()).days
        if days_left <= 3:
            alerts.append({"level": "low", "row": None, "kind": "harvest", "days": days_left,
                           "text": "First ripe fruit expected now." if days_left <= 0 else f"First ripe fruit in about {days_left} days."})

    return {
        "as_of": clock.iso(as_of),
        "method_version": METHOD_VERSION,
        "field": {"name": profile.get("name"), "cultivar": cultivar, "transplant_date": profile.get("transplant_date"),
                  **{k: geo[k] for k in ("rows", "row_length_m", "plants_per_row", "trusses_per_plant")},
                  "assumed_defaults": geo["assumed"]},
        "weather": wx,
        "moisture": {"field_pct": base, "review_threshold_pct": threshold, "sensor_status": status.get("status"),
                     "change_24h": status.get("last_24h", {}).get("soil_moisture_change"),
                     "dry_rows": [r["row"] for r in rows_out if r["moisture_state"] == "dry"]},
        "harvest": {"cultivar_target_fdd": target, "accumulated_fdd": round(acc_today, 1),
                    "photo_offset_fdd": round(field_offset, 1), "photo_offset_days": to_days(field_offset),
                    "photo_samples": len(offset_values),
                    "recent_fdd_per_day": round(dd_per_day, 1) if dd_per_day else None,
                    "progress": round((acc_today + field_offset) / target, 3) if target else None,
                    "temperature_only_progress": round(acc_today / target, 3) if target else None,
                    "first_ripe_date": first,
                    "days_to_first_ripe": (date.fromisoformat(first) - as_of.date()).days if first else None},
        "totals": {**totals, "mass_kg": round(kg), "mass_range_kg": kg_range, "range_basis": range_basis,
                   "photo_samples": len(photo_values), "mean_fruit_mass_g": mass_g,
                   "mass_source": mass_source},
        "rows": rows_out,
        "moisture_forecast": forecast,
        "watering_plan": plan.watering_plan(conn, as_of, forecast) if status.get("status") == "ok" else None,
        "alerts": alerts,
        "notes": notes,
        "how_it_works": ("Field average moisture is the sensor; rows differ by row-specific watering. Crop stages "
                         "follow degree-days since transplant (OSU targets), shifted per row when analysed photos "
                         "show the fruit to be more or less coloured than the temperature model expects "
                         "(photo_offset_fdd). Fruit per truss comes from analysed photos where available. "
                         "All counts are estimates, not direct counts: only rows listed with photo_samples have "
                         "photo evidence; other rows borrow the field average. estimate_first_harvest is the "
                         "temperature-only model."),
    }


def _forecast_block(conn: sqlite3.Connection, as_of: datetime, rows_out: list[dict]) -> dict | None:
    """48 h moisture forecast for the field map; None if the forecast model is unavailable."""
    from . import moisture_forecast
    try:
        f = moisture_forecast.forecast_rows(conn, as_of, 48)
    except (NisabaError, ImportError, OSError):  # model files or package missing: map without forecast
        return None
    by_row = {x["row"]: x for x in f["rows"]}
    for r in rows_out:
        x = by_row.get(r["row"])
        if x:
            r["forecast"] = {k: x[k] for k in ("below_threshold_at", "below_threshold_at_earliest",
                                               "in_24h_pct", "end_pct")}
    return {"model": f["model"], "source": f["source"], "horizon_hours": f["horizon_hours"], "field": f["field"],
            "rows": f["rows"], "assumption": f["assumption"]}


def row_summary(snap: dict) -> list[dict]:
    """Compact per-row view for the assistant."""
    return [{"row": r["row"], "moisture_pct": r["moisture_pct"], "moisture_state": r["moisture_state"],
             "last_irrigation": r["last_irrigation"], "fruit": r["fruit"], "mass_kg": r["mass_kg"],
             "fruit_per_truss": r["fruit_per_truss"], "fruit_per_truss_source": r["fruit_per_truss_source"],
             "stage_source": r["stage_source"], "photo_offset_fdd": r["photo_offset_fdd"],
             "photo_offset_days": r["photo_offset_days"], "forecast_48h": r.get("forecast"),
             "first_ripe": r["first_ripe"], "photos": r["photos"], "notes": r["notes"]} for r in snap["rows"]]
