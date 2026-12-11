"""Deterministic count/mass scaling from representative photo samples.

estimate = mean(visible fruit per sampled unit) x number of units in the field
mass     = estimate x mean fruit mass from a weighed sample

The result is conditional on the samples being representative; foliage hides
fruit, so it is a visible-fruit estimate for the current crop, not a season yield.
"""
from __future__ import annotations

from statistics import mean, pstdev

from .errors import InvalidInput

METHOD_VERSION = "visible-sample-scaling-v2"
UNITS = ("row", "plant", "truss", "meter")


def scale_samples(sample_counts: list[dict], *, unit: str, units_in_field: int,
                  mean_fruit_mass_g: float | None = None) -> dict:
    """sample_counts: [{"run_id", "count", "ripe_count"?, "sample_id", "amount"?, "corrected": bool}]

    "amount" is how many units the photo covers (2 trusses, 1.5 m); counts are divided by it.
    """
    if unit not in UNITS:
        raise InvalidInput(f"unit must be one of {UNITS}")
    if not sample_counts:
        raise InvalidInput("At least one analysed sample is required")
    if units_in_field is None or int(units_in_field) <= 0:
        raise InvalidInput("units_in_field must be a positive whole number")
    units_in_field = int(units_in_field)
    sample_ids = [s["sample_id"] for s in sample_counts]
    if len(set(sample_ids)) != len(sample_ids):
        raise InvalidInput("Two runs describe the same sample; use one run per sample to avoid double counting")

    counts = [s["count"] / (s.get("amount") or 1) for s in sample_counts]
    per_unit = mean(counts)
    estimate = per_unit * units_in_field
    result = {
        "method_version": METHOD_VERSION,
        "unit": unit,
        "units_in_field": units_in_field,
        "samples_used": len(counts),
        "mean_visible_fruit_per_unit": round(per_unit, 3),
        "sample_std": round(pstdev(counts), 3) if len(counts) > 1 else None,
        "estimated_visible_fruit": round(estimate),
        "scenario_range_fruit": [round(min(counts) * units_in_field), round(max(counts) * units_in_field)],
        "corrected_samples": sum(1 for s in sample_counts if s.get("corrected")),
    }
    ripe = [None if s.get("ripe_count") is None else s["ripe_count"] / (s.get("amount") or 1)
            for s in sample_counts]
    if all(r is not None for r in ripe):
        ripe_per_unit = mean(ripe)
        result["estimated_ripe_fruit_now"] = round(ripe_per_unit * units_in_field)
    if mean_fruit_mass_g is not None:
        if mean_fruit_mass_g <= 0:
            raise InvalidInput("mean_fruit_mass_g must be positive")
        result["mean_fruit_mass_g"] = round(mean_fruit_mass_g, 2)
        result["estimated_visible_mass_kg"] = round(estimate * mean_fruit_mass_g / 1000, 2)
        lo, hi = result["scenario_range_fruit"]
        result["scenario_range_kg"] = [round(lo * mean_fruit_mass_g / 1000, 2),
                                       round(hi * mean_fruit_mass_g / 1000, 2)]
    assumptions = [
        f"Counts are per {unit} (each photo's count divided by how many {unit}s it covers); the samples are "
        f"assumed representative of all {units_in_field} {unit}s in the field.",
        "Only visible fruit is counted; fruit hidden by leaves is missed, so this tends to under-count.",
        "The range is min/max of the samples scaled up, a scenario range rather than a statistical interval.",
    ]
    if len(counts) < 3:
        assumptions.append("Fewer than 3 samples: treat this as a coarse scenario.")
    if mean_fruit_mass_g is None:
        assumptions.append("No weighed sample: mass not estimated.")
    result["assumptions"] = assumptions
    return result
