"""Digital twin, row-level records, photo coverage scaling, schema migration and handbook search."""
import sqlite3
from statistics import mean

import pytest
from fastapi.testclient import TestClient

from nisaba import analysis, clock, db, estimates, knowledge, media, records, twin, worker
from nisaba.errors import InvalidInput

FIELD = {"cultivar": "New Girl", "transplant_date": "2025-01-10", "row_count": 6, "row_length_m": 20,
         "plants_per_row": 50, "trusses_per_plant": 6}


@pytest.fixture
def field(conn):
    records.update_profile(conn, FIELD, source="t")
    return conn


def _analysed_photo(conn, jpeg_bytes, stub, color, count, **coverage):
    item = media.save_media(conn, jpeg_bytes(color), kind_hint="fruit", **coverage)
    analysis.enqueue(conn, item["id"], "fruit")
    worker.drain(conn, lambda task: stub(count=count))
    return item


def test_twin_is_deterministic_and_row_mean_matches_sensor(field):
    a, b = twin.snapshot(field), twin.snapshot(field)
    assert a == b
    rows = a["rows"]
    assert len(rows) == 6 and a["field"]["assumed_defaults"] == []
    assert mean(r["moisture_pct"] for r in rows) == pytest.approx(a["moisture"]["field_pct"], abs=0.02)
    assert a["harvest"]["first_ripe_date"] is not None
    assert a["totals"]["total"] == sum(r["fruit"]["total"] for r in rows)


def test_skipped_row_is_driest_and_flagged(field):
    t = clock.replay_now(field)
    for hours in (60, 36, 12):
        records.record_event(field, "irrigation", {"litres": 500, "rows": [1, 2, 3, 4, 6]}, source="t",
                             occurred_at=clock.iso(t - __import__("datetime").timedelta(hours=hours)))
    records.record_event(field, "observation", {"note": "leaf spots", "rows": [5]}, source="t")
    snap = twin.snapshot(field)
    by_row = {r["row"]: r for r in snap["rows"]}
    assert min(by_row, key=lambda r: by_row[r]["moisture_pct"]) == 5
    assert by_row[5]["last_irrigation"] is None
    assert by_row[1]["last_irrigation"]["rows"] == [1, 2, 3, 4, 6]
    assert [n["note"] for n in by_row[5]["notes"]] == ["leaf spots"]
    assert any(a["kind"] == "note" and a["row"] == 5 for a in snap["alerts"])


def test_rows_are_validated_against_the_field(field):
    with pytest.raises(InvalidInput):
        records.record_event(field, "irrigation", {"litres": 10, "rows": [7]}, source="t")
    with pytest.raises(InvalidInput):
        records.record_event(field, "irrigation", {"litres": 10, "rows": ["x"]}, source="t")
    ev = records.record_event(field, "harvest", {"crates": 3, "rows": "2"}, source="t")
    assert ev["data"]["rows"] == [2]


def test_photo_coverage_scales_counts(field, jpeg_bytes, stub):
    # 2 trusses with 10 fruit and 1 truss with 4 fruit -> 5 and 4 per truss
    a = _analysed_photo(field, jpeg_bytes, stub, (200, 40, 40), 10, sample_unit="truss", sample_amount=2,
                        row_number=1)
    b = _analysed_photo(field, jpeg_bytes, stub, (40, 200, 40), 4, sample_unit="truss", sample_amount=1,
                        row_number=2)
    runs = [r["id"] for r in analysis.list_runs(field, "fruit")]
    est = estimates.estimate_quantity(field, runs, unit="truss")["result"]
    assert est["units_in_field"] == 6 * 50 * 6
    assert est["mean_visible_fruit_per_unit"] == 4.5
    assert est["estimated_visible_fruit"] == round(4.5 * 1800)
    snap = twin.snapshot(field)
    r1, r3 = snap["rows"][0], snap["rows"][2]
    assert r1["photo_samples"][0]["fruit_per_truss"] == 5 and r1["photo_samples"][0]["media_id"] == a["id"]
    assert r1["fruit_per_truss"] == pytest.approx((5 + 4.5) / 2)  # blended with the field mean
    assert r3["fruit_per_truss"] == 4.5 and r3["fruit_per_truss_source"] == "average of photographed rows"
    assert b["row_number"] == 2


def test_meter_unit_and_coverage_validation(field, jpeg_bytes, stub):
    _analysed_photo(field, jpeg_bytes, stub, (200, 40, 40), 15, sample_unit="meter", sample_amount=1.5)
    runs = [r["id"] for r in analysis.list_runs(field, "fruit")]
    est = estimates.estimate_quantity(field, runs, unit="meter")["result"]
    assert est["units_in_field"] == 120 and est["estimated_visible_fruit"] == 1200
    with pytest.raises(InvalidInput):
        media.save_media(field, jpeg_bytes((1, 2, 3)), row_number=9)
    with pytest.raises(InvalidInput):
        media.save_media(field, jpeg_bytes((1, 2, 4)), sample_amount=0)


def test_schema_v1_database_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA.replace("    row_length_m REAL,\n", "")
                      .replace("    sample_amount REAL,\n    row_number INTEGER,\n", ""))
    old.execute("INSERT INTO schema_info(version) VALUES (1)")
    old.commit()
    old.close()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    assert conn.execute("SELECT version FROM schema_info").fetchone()[0] == db.SCHEMA_VERSION
    assert "row_length_m" in {r["name"] for r in conn.execute("PRAGMA table_info(field_profile)")}
    assert {"sample_amount", "row_number"} <= {r["name"] for r in conn.execute("PRAGMA table_info(media)")}


def test_handbook_search_turkish_folding():
    assert knowledge.tokens("İLAÇLAMA ilaçlama ilaclama") == ["ilacl"] * 3
    res = knowledge.search("domateste beyaz sinek")
    assert res["results"] and all({"title", "page", "excerpt"} <= set(r) for r in res["results"])
    with pytest.raises(InvalidInput):
        knowledge.search("ve ile")


def test_twin_api(field):
    from nisaba import api
    api._local.__dict__.clear()
    with TestClient(api.app) as client:
        r = client.get("/twin")
        assert r.status_code == 200 and len(r.json()["rows"]) == 6
        h = client.get("/handbook/search", params={"q": "erken yaprak yanıklığı"})
        assert h.status_code == 200 and h.json()["results"]


def test_photo_ripeness_shifts_row_stage(field, jpeg_bytes, stub):
    before = {r["row"]: r for r in twin.snapshot(field)["rows"]}
    assert before[1]["stage_source"] == "temperature model" and before[1]["fruit"]["ripe"] == 0
    # stub: 3 fruit, 1 ripe -> one third coloured on the two lowest trusses, far ahead of the model on 1 March
    _analysed_photo(field, jpeg_bytes, stub, (200, 40, 40), 3, sample_unit="truss", sample_amount=2, row_number=1)
    snap = twin.snapshot(field)
    rows = {r["row"]: r for r in snap["rows"]}
    sample = rows[1]["photo_samples"][0]
    assert sample["coloured"] == 1 and sample["dd_offset"] > 0
    assert rows[1]["stage_source"].startswith("photo of this row")
    assert rows[2]["stage_source"] == "photos of other rows"
    assert rows[1]["first_ripe"]["date"] < before[1]["first_ripe"]["date"]
    assert rows[1]["fruit"]["half_ripe"] + rows[1]["fruit"]["ripe"] > 0
    assert snap["harvest"]["photo_offset_days"] > 0


def test_calibration_matches_observed_share_and_no_colour_pulls_back():
    target, trusses = 1844.0, 6
    acc = 0.6 * target
    offset = twin._calibrate(0.4, acc, target, trusses, 2)
    assert twin._coloured_share(acc + offset, target, trusses, 2) == pytest.approx(0.4, abs=0.01)
    late = 1.1 * target  # model says coloured, photo shows none -> pull back, never forward
    assert twin._calibrate(0.0, late, target, trusses, 2) < 0
    assert twin._calibrate(0.0, 0.3 * target, target, trusses, 2) == 0


def test_photo_taken_after_field_time_is_ignored(field, jpeg_bytes, stub):
    item = _analysed_photo(field, jpeg_bytes, stub, (200, 40, 40), 3, sample_unit="truss", sample_amount=1,
                           row_number=1)
    earlier = clock.replay_now(field) - __import__("datetime").timedelta(days=3)
    assert twin.snapshot(field, earlier)["rows"][0]["photo_samples"] == []
    with pytest.raises(InvalidInput):
        media.update_media(field, item["id"], {"capture_time": "2030-01-01T00:00:00"})


def test_crates_only_harvest_does_not_break_twin(field):
    records.record_event(field, "harvest", {"crates": 4, "rows": [1]}, source="t")
    assert twin.snapshot(field)["rows"][0]["fruit"]["harvested"] == 0
