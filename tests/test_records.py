import pytest

from nisaba import clock, records
from nisaba.errors import InvalidInput


def test_irrigation_is_saved_with_field_timezone(conn):
    event = records.record_event(conn, "irrigation", {"litres": 120}, occurred_at="2025-03-01T07:00",
                                 source="test")
    assert event["data"] == {"litres": 120.0}
    assert event["occurred_at"] == "2025-03-01T07:00:00+05:30"


def test_idempotency_key_prevents_duplicates(conn):
    first = records.record_event(conn, "irrigation", {"litres": 50}, source="test", idempotency_key="k")
    again = records.record_event(conn, "irrigation", {"litres": 50}, source="test", idempotency_key="k")
    assert again["duplicate"] and again["id"] == first["id"]
    assert len(records.list_events(conn, "irrigation")) == 1


@pytest.mark.parametrize("payload", [{"litres": 0}, {"litres": -3}, {"litres": "lots"}, {}, {"litres": 5, "x": 1}])
def test_invalid_irrigation_rejected(conn, payload):
    with pytest.raises(InvalidInput):
        records.record_event(conn, "irrigation", payload, source="test")


def test_future_events_rejected(conn):
    with pytest.raises(InvalidInput, match="after the current field time"):
        records.record_event(conn, "irrigation", {"litres": 10}, occurred_at="2025-03-02T07:00", source="test")


def test_correction_keeps_history(conn):
    event = records.record_event(conn, "irrigation", {"litres": 120}, source="test")
    fixed = records.correct_event(conn, event["id"], {"litres": 100}, reason="typo", source="test")
    assert fixed["data"]["litres"] == 100 and fixed["revision"] == 2
    history = records.event_corrections(conn, event["id"])
    assert history[0]["previous"]["data"]["litres"] == 120
    deleted = records.correct_event(conn, event["id"], {"delete": True}, reason="test entry", source="test")
    assert deleted["status"] == "deleted"
    assert records.list_events(conn, "irrigation") == []


def test_irrigation_summary_totals(conn):
    records.record_event(conn, "irrigation", {"litres": 100}, occurred_at="2025-02-27T07:00", source="t")
    records.record_event(conn, "irrigation", {"litres": 40}, occurred_at="2025-03-01T07:00", source="t")
    summary = records.irrigation_summary(conn, start="2025-02-28T00:00")
    assert summary["total_litres"] == 40 and summary["event_count"] == 1
    assert records.irrigation_summary(conn)["last_irrigation"]["data"]["litres"] == 40


def test_sample_weight_derives_mean(conn):
    event = records.record_event(conn, "sample_weight", {"sampled_fruit_count": 8, "total_mass_g": 1000},
                                 source="t")
    assert event["data"]["mean_fruit_mass_g"] == 125.0


def test_profile_update_records_history(conn):
    profile = records.update_profile(conn, {"row_count": 12, "cultivar": "Unknown Hybrid"}, source="t")
    assert profile["row_count"] == 12 and "warning" in profile
    records.update_profile(conn, {"row_count": 14}, source="t")
    history = records.profile_history(conn)
    assert history[0]["old_value"] == "12" and history[0]["new_value"] == "14"
    with pytest.raises(InvalidInput):
        records.update_profile(conn, {"row_count": 2.5}, source="t")
    with pytest.raises(InvalidInput):
        records.update_profile(conn, {"transplant_date": "2025-04-01"}, source="t")


def test_replay_clock(conn):
    assert clock.iso(clock.replay_now(conn)) == "2025-03-01T08:00:00+05:30"
    clock.advance_replay(conn, 6)
    assert clock.iso(clock.replay_now(conn)) == "2025-03-01T14:00:00+05:30"
