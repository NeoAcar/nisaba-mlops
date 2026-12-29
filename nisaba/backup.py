"""Copy the live database to <var>/backups, also while the product is running.

    python -m nisaba.backup [label]

scripts/deploy.sh does this before every update. The ten newest copies are kept. To restore one, stop the services
and put it in place of nisaba.db. Photos and trained models are files next to the database and are not copied.
"""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

from . import clock
from .settings import get_settings

KEEP = 10


def backup(label: str = "manual") -> Path:
    source_path = get_settings().db_path
    if not source_path.is_file():
        raise SystemExit(f"No database at {source_path}")
    folder = source_path.parent / "backups"
    folder.mkdir(exist_ok=True)
    name = re.sub(r"[^\w.-]", "_", label)
    target = folder / f"nisaba-{clock.utc_now():%Y%m%dT%H%M%S%f}-{name}.db"
    source, copy = sqlite3.connect(source_path), sqlite3.connect(target)
    try:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit(f"The copy {target} is damaged")
    finally:
        copy.close()
        source.close()
    for old in sorted(folder.glob("nisaba-*.db"))[:-KEEP]:
        old.unlink()
    return target


if __name__ == "__main__":
    print(backup(*sys.argv[1:2]))
