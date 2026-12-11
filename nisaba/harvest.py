"""Training-free OSU Croptime tomato phenology calculator.

Source: OSU EM 9305, Table 6 (accessed 2026-11-04).
https://extension.oregonstate.edu/catalog/em-9305-vegetable-degree-day-models-introduction-farmers-gardeners

This estimates FIRST RIPE HARVEST from transplant at 3-5 true leaves.
It does not predict the remaining life of an arbitrary photographed fruit.
Parameters were established in western Oregon; use elsewhere is an
uncalibrated transfer, not field validation. All degree-day quantities below
are FAHRENHEIT degree-days; temperature inputs alone are Celsius.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from math import acos, isfinite, pi, sqrt

MODEL_VERSION = 'osu-em9305-table6-single-sine-horizontal-v1'
HARVEST_FDD = {'Big Beef': 1970.0, 'Indigo Rose': 2010.0,
               'Monica': 1976.0, 'New Girl': 1844.0}
LOW_F, HIGH_F = 45.0, 92.0


def positive_sine_mean(mean: float, amplitude: float, threshold: float) -> float:
    """Daily integral of max(mean + amplitude*cos(t) - threshold, 0)."""
    if mean + amplitude <= threshold:
        return 0.0
    if mean - amplitude >= threshold:
        return mean - threshold
    z = (threshold - mean) / amplitude
    return ((mean-threshold)*acos(z) + amplitude*sqrt(max(0.0, 1-z*z))) / pi


def degree_days(tmin_c: float, tmax_c: float) -> float:
    """Single-sine integration with horizontal upper cutoff; returns F-DD."""
    if not all(isfinite(x) for x in (tmin_c, tmax_c)) or tmin_c > tmax_c:
        raise ValueError('Finite ordered daily minimum/maximum temperatures required')
    lo, hi = tmin_c * 1.8 + 32, tmax_c * 1.8 + 32
    mean, amplitude = (lo+hi)/2, (hi-lo)/2
    return positive_sine_mean(mean, amplitude, LOW_F) - positive_sine_mean(mean, amplitude, HIGH_F)


@dataclass(frozen=True)
class WeatherDay:
    day: date
    tmin_c: float
    tmax_c: float
    provenance: str  # observation, forecast:<run-id>, or explicitly labelled scenario


def estimate_first_harvest(cultivar: str, transplant_date: date,
                           days: list[WeatherDay]) -> dict:
    """Accumulate a continuous dated history plus explicitly sourced future days.

    Missing days are errors. If the supplied weather horizon is too short,
    return beyond_available_horizon; do not invent temperatures or a date.
    """
    if cultivar not in HARVEST_FDD:
        raise ValueError('Cultivar must have a documented model profile')
    total = 0.0
    expected = transplant_date
    for row in days:
        if row.day != expected:
            raise ValueError(f'Expected {expected}, got {row.day}; gap/duplicate/ordering error')
        if not row.provenance:
            raise ValueError('Weather provenance required')
        total += degree_days(row.tmin_c, row.tmax_c)
        if total >= HARVEST_FDD[cultivar]:
            return {'status': 'threshold_reached', 'estimated_first_harvest': str(row.day),
                    'cultivar': cultivar, 'accumulated_fdd': round(total, 3),
                    'target_fdd': HARVEST_FDD[cultivar], 'model_version': MODEL_VERSION,
                    'interpretation': 'model first-ripe-harvest threshold; not a guaranteed field date'}
        expected += timedelta(days=1)
    return {'status': 'beyond_available_horizon', 'estimated_first_harvest': None,
            'accumulated_fdd': round(total, 3), 'target_fdd': HARVEST_FDD[cultivar],
            'remaining_fdd': round(HARVEST_FDD[cultivar]-total, 3),
            'cultivar': cultivar, 'model_version': MODEL_VERSION}


