"""Would "do not water, rain is coming" have been good advice on this field?

    python scripts/check_rain_forecast.py

Every morning at 06:00 from 21 February to 23 April it takes the forecast run that was published by then. If the run
promises at least plan.RAIN_MM within 48 hours, it looks whether the probe got wetter in those hours. Mornings in a row
belong to the same spell. Runs after 20 March are downloaded once (Open-Meteo) and cached.
Writes reports/ml/rain_check.json.
"""
import json
from datetime import timedelta

import pandas as pd

from nisaba import clock, db, sensors, weather
from nisaba.ml import params
from nisaba.plan import RAIN_MM
from nisaba.settings import PROJECT_ROOT

HOURS = 48


def main() -> None:
    conn = db.connect()
    db.init_db(conn)
    rise = sensors.frame()["soil_moisture_pct"].resample("1h").mean().diff()
    jump = params()["features"]["jump_pct"]
    mornings, spells, checked, wettings = [], [], 0, []
    for day in pd.date_range("2025-02-21 06:00", "2025-04-23 06:00", freq="D", tz=clock.field_tz()):
        at, end = day.to_pydatetime(), day.to_pydatetime() + timedelta(hours=HOURS)
        rain = sum(h["precipitation_mm"] or 0 for h in weather.forecast(conn, at, HOURS)["hourly"])
        checked += 1
        window = rise.loc[pd.Timestamp(at):pd.Timestamp(end)]
        wetter = round(float(window[window > jump].sum()), 2)
        if rain < RAIN_MM:
            continue
        m = {"morning": str(day.date()), "forecast_mm": round(rain, 1), "soil_rose_by": wetter}
        if mornings and (day.date() - pd.Timestamp(mornings[-1]["morning"]).date()).days == 1:
            spells[-1].append(m)
        else:
            spells.append([m])
        mornings.append(m)
    result = {"rain_mm": RAIN_MM, "hours": HOURS, "mornings_checked": checked, "mornings_with_rain_forecast": len(mornings),
              "of_these_soil_got_wetter": sum(m["soil_rose_by"] > 0 for m in mornings), "spells": len(spells),
              "spells_soil_got_wetter": sum(any(m["soil_rose_by"] > 0 for m in s) for s in spells),
              "detail": mornings,
              "note": "The probe also rises after watering, which the data set does not record, so this is an upper bound."}
    (PROJECT_ROOT / "reports" / "ml" / "rain_check.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
