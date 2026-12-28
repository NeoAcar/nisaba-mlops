"""Fail if a rebuilt model differs from the committed one.  python scripts/compare_model.py old.json new.json"""
import json
import sys

old, new = (json.load(open(p)) for p in sys.argv[1:3])
same = ("kind", "trained_through", "data_version", "rows", "features", "horizons")
problems = [f"{k}: {old[k]} -> {new[k]}" for k in same if old[k] != new[k]]
if abs(old["expected_mae"] - new["expected_mae"]) > 0.005:  # tiny floating-point differences between CPUs are fine
    problems.append(f"expected_mae: {old['expected_mae']} -> {new['expected_mae']}")
print("\n".join(problems) or f"Rebuilt model matches (expected MAE {new['expected_mae']}).")
sys.exit(bool(problems))
