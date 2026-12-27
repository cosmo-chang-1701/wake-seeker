import json
from pathlib import Path
from typing import Any

import pytest

from api.db import Database
from api.pipeline.config import load_pipeline_config
from api.pipeline.messages import RawBatch, RawMessage
from api.pipeline.runner import run_pipeline, run_single_stage
from api.tests.factories import ais, heartbeat, make_batch, message, rf, table_counts

CONFIG = load_pipeline_config()
_RECEIVED = "2026-01-01T00:00:05.000Z"


def _run(
    database: Database, tmp_path: Path, messages: list[RawMessage], name: str = "batch.jsonl"
) -> RawBatch:
    batch = make_batch(tmp_path, messages, name)
    run_pipeline(database, batch, CONFIG)
    return batch


def test_keeps_earliest_receipt(database: Database, tmp_path: Path) -> None:
    batch = _run(
        database,
        tmp_path,
        [message("ais", ais(), f"2026-01-01T00:00:0{second}.000Z") for second in (3, 1, 2)],
    )

    counts = table_counts(database)
    assert (counts["raw_messages"], counts["deduped_messages"], counts["ais_positions"]) == (
        3,
        1,
        1,
    )
    kept = database.fetch_all("SELECT raw_id FROM ais_positions")[0]["raw_id"]
    assert kept == f"{batch.batch_id}:000002"


def test_same_message_in_second_batch_adds_nothing(database: Database, tmp_path: Path) -> None:
    first = _run(database, tmp_path, [message("ais", ais(), _RECEIVED)])
    second = make_batch(
        tmp_path, [message("ais", ais(), "2026-01-01T00:00:01.000Z")], "second.jsonl"
    )
    result = run_pipeline(database, second, CONFIG)

    dedupe = next(s.counts for s in result.stages if s.stage == "dedupe_validate")
    assert (dedupe.input_count, dedupe.output_count, dedupe.new_count) == (1, 0, 0)
    assert table_counts(database)["ais_positions"] == 1
    assert database.fetch_all("SELECT batch_id FROM deduped_messages") == [
        {"batch_id": first.batch_id}
    ]


@pytest.mark.parametrize(
    ("source", "payload", "expected"),
    [
        ("ais", "{broken", ("malformed_payload", "")),
        ("ais", ais(sog=None), ("missing_value", "sog")),
        ("ais", ais(timestamp="yesterday"), ("invalid_timestamp", "timestamp")),
        ("ais", ais(timestamp=1.5), ("invalid_value", "timestamp")),
        ("ais", ais(mmsi="123"), ("invalid_value", "mmsi")),
        ("ais", ais(lat=True), ("invalid_value", "lat")),
        ("ais", ais(lat=90.1), ("out_of_range", "lat")),
        ("ais", ais(lon=-180.1), ("out_of_range", "lon")),
        ("ais", ais(sog=102.3), ("out_of_range", "sog")),
        ("ais", ais(cog=360), ("out_of_range", "cog")),
        ("ais", ais(ship_type=""), ("invalid_value", "ship_type")),
        ("rf", rf(freq_mhz=0), ("out_of_range", "freq_mhz")),
        ("rf", rf(position_uncertainty_m=-1), ("out_of_range", "position_uncertainty_m")),
        ("rf", rf(signal_strength_dbm=10**400), ("out_of_range", "signal_strength_dbm")),
        ("rf", rf(fingerprint_id=7), ("invalid_value", "fingerprint_id")),
        ("rf", rf(event_id=None), ("missing_value", "detection_id")),
        ("rf", rf(signal_strength_dbm=-200.1), ("out_of_range", "signal_strength_dbm")),
        ("rf", rf(signal_strength_dbm=100.1), ("out_of_range", "signal_strength_dbm")),
        ("rf", rf(freq_mhz=300000.1), ("out_of_range", "freq_mhz")),
        (
            "rf",
            rf(position_uncertainty_m=100000.1),
            ("out_of_range", "position_uncertainty_m"),
        ),
        ("ais", ais(ship_type="x" * 129), ("too_long", "ship_type")),
        ("ais", ais(station_id="x" * 129), ("too_long", "station_id")),
        ("rf", rf(fingerprint_id="x" * 129), ("too_long", "fingerprint_id")),
        ("heartbeat", heartbeat(station_id="x" * 129), ("too_long", "station_id")),
        ("heartbeat", heartbeat(status="asleep"), ("invalid_value", "status")),
        ("heartbeat", heartbeat(clock_offset_ms=1.0), ("invalid_value", "clock_offset_ms")),
        ("heartbeat", heartbeat(clock_offset_ms=2**63), ("out_of_range", "clock_offset_ms")),
        ("heartbeat", heartbeat(buffered_records=-1), ("out_of_range", "buffered_records")),
    ],
)
def test_quarantine_reasons(
    database: Database,
    tmp_path: Path,
    source: str,
    payload: dict[str, Any] | str,
    expected: tuple[str, str],
) -> None:
    _run(database, tmp_path, [message(source, payload, _RECEIVED)])

    reasons = database.fetch_all("SELECT reason, field FROM quarantine_reasons")
    assert [(row["reason"], row["field"]) for row in reasons] == [expected]
    counts = table_counts(database)
    assert counts["quarantine"] == 1
    assert counts["ais_positions"] + counts["rf_detections"] + counts["station_heartbeats"] == 0


def test_oversized_values_do_not_fail_the_batch(database: Database, tmp_path: Path) -> None:
    messages = [
        message("ais", ais(), _RECEIVED),
        message("rf", rf(event_id="x" * 3000), _RECEIVED),
        message("rf", rf(event_id="RF-HUGE", signal_strength_dbm=1e308), _RECEIVED),
        message("rf", rf(event_id="RF-OK"), _RECEIVED),
        message("heartbeat", heartbeat(), _RECEIVED),
    ]
    batch = make_batch(tmp_path, messages)

    result = run_pipeline(database, batch, CONFIG)

    assert [stage.stage for stage in result.stages] == [
        "landing",
        "normalize",
        "dedupe_validate",
        "enrich_correlate",
        "serve",
    ]
    reasons = database.fetch_all(
        "SELECT reason, field FROM quarantine_reasons ORDER BY raw_id"
    )
    assert [(row["reason"], row["field"]) for row in reasons] == [
        ("too_long", "detection_id"),
        ("out_of_range", "signal_strength_dbm"),
    ]
    counts = table_counts(database)
    assert (counts["ais_positions"], counts["rf_detections"], counts["station_heartbeats"]) == (
        1,
        1,
        1,
    )


def test_values_on_the_bounds_are_accepted(database: Database, tmp_path: Path) -> None:
    longest = "港" * CONFIG.text_max_length
    messages = [
        message(
            "rf",
            rf(
                event_id=longest,
                station_id=longest,
                fingerprint_id=longest,
                signal_strength_dbm=CONFIG.signal_strength_dbm_min,
                freq_mhz=CONFIG.freq_mhz_max,
                position_uncertainty_m=CONFIG.position_uncertainty_m_max,
            ),
            _RECEIVED,
        ),
        message(
            "rf",
            rf(event_id="RF-2", signal_strength_dbm=CONFIG.signal_strength_dbm_max),
            _RECEIVED,
        ),
    ]
    _run(database, tmp_path, messages)

    counts = table_counts(database)
    assert (counts["rf_detections"], counts["quarantine"]) == (2, 0)


def test_two_missing_fields_and_duplicated_invalid(database: Database, tmp_path: Path) -> None:
    payload = ais(lon=None)
    del payload["lat"]
    receipt = message("ais", payload, _RECEIVED)
    _run(database, tmp_path, [receipt, receipt])

    counts = table_counts(database)
    assert (counts["quarantine"], counts["quarantine_reasons"]) == (1, 2)


def test_mixed_batch_balances_per_source(database: Database, tmp_path: Path) -> None:
    messages = [
        message("ais", ais(), _RECEIVED),
        message("ais", ais(), _RECEIVED),
        message("ais", ais(lat=None), _RECEIVED),
        message("rf", rf(), _RECEIVED),
        message("rf", rf(fingerprint_id="FP-1", event_id="RF-2"), _RECEIVED),
        message("rf", "{broken", _RECEIVED),
        message("heartbeat", heartbeat(), _RECEIVED),
        message("heartbeat", heartbeat(), _RECEIVED),
    ]
    _run(database, tmp_path, messages)

    for source, table in (
        ("ais", "ais_positions"),
        ("rf", "rf_detections"),
        ("heartbeat", "station_heartbeats"),
    ):
        raw = database.fetch_all(
            "SELECT content_hash, payload, raw_id FROM raw_messages WHERE source = ?", (source,)
        )
        duplicates = len(raw) - len({row["content_hash"] for row in raw})
        valid = database.fetch_all(f"SELECT raw_id FROM {table}")
        quarantined = database.fetch_all(
            "SELECT raw_id FROM quarantine WHERE source = ?", (source,)
        )
        assert len(raw) == duplicates + len(valid) + len(quarantined)

        joined = database.fetch_all(
            f"SELECT t.*, r.payload FROM {table} t JOIN raw_messages r ON r.raw_id = t.raw_id"
        )
        assert len(joined) == len(valid)
        for row in joined:
            assert json.loads(row["payload"])["station_id"] == row["station_id"]


def test_changed_verdict_moves_between_tables(database: Database, tmp_path: Path) -> None:
    batch = _run(database, tmp_path, [message("ais", ais(sog=30.0), _RECEIVED)])
    strict = type(CONFIG)(**(vars(CONFIG) | {"sog_max": 20.0}))

    for config, valid, quarantined in ((strict, 0, 1), (CONFIG, 1, 0)):
        run_single_stage(database, "dedupe_validate", batch.batch_id, config)
        counts = table_counts(database)
        assert (counts["ais_positions"], counts["quarantine"]) == (valid, quarantined)
        assert counts["quarantine_reasons"] == quarantined
