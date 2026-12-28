"""DVC stage: unpack -> validate -> hourly table.  python -m nisaba.ml.prepare"""
from __future__ import annotations

import json
import sys

import pandas as pd

from ..settings import PROJECT_ROOT
from . import data


def main() -> None:
    farms = data.read_raw(data.unpack())
    report = {f"farm_{n}": data.validate(frame) for n, frame in farms.items()}
    out = PROJECT_ROOT / "reports" / "ml"
    out.mkdir(parents=True, exist_ok=True)
    (out / "data_quality.json").write_text(json.dumps(report, indent=2))
    if not all(r["ok"] for r in report.values()):
        sys.exit(f"Data rejected: {[r['problems'] for r in report.values()]}")
    hourly = [data.to_hourly(frame).assign(farm=n).rename_axis("time").reset_index() for n, frame in farms.items()]
    data.HOURLY.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(hourly).to_parquet(data.HOURLY, index=False)
    print({k: (r["rows"], "ok") for k, r in report.items()})


if __name__ == "__main__":
    main()
