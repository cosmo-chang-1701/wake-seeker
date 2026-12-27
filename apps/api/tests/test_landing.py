import hashlib
import json
from pathlib import Path

import pytest

from api.db import Database
from api.pipeline.landing import land_batch
from api.pipeline.messages import parse_batch, read_batch_file
from api.tests.factories import make_batch, message, table_counts

_PAYLOAD = '{ "mmsi" : "999000001",\t"note": "港口\u2028x" }'


def test_keeps_payload_bytes_and_duplicate_receipts(database: Database, tmp_path: Path) -> None:
    receipt = message("ais", _PAYLOAD, "2026-01-01T00:00:01.000Z")
    batch = make_batch(tmp_path, [receipt, receipt, message("rf", "not json", receipt.received_at)])

    first = land_batch(database, batch)
    second = land_batch(database, batch)

    assert (first.input_count, first.output_count, first.new_count) == (3, 3, 3)
    assert (second.input_count, second.output_count, second.new_count) == (3, 3, 0)
    rows = database.fetch_all("SELECT * FROM raw_messages ORDER BY seq")
    assert [row["raw_id"] for row in rows] == [f"{batch.batch_id}:{n:06d}" for n in (1, 2, 3)]
    assert rows[0]["payload"] == _PAYLOAD
    assert rows[0]["content_hash"] == hashlib.sha256(_PAYLOAD.encode()).hexdigest()
    assert table_counts(database)["ingest_batches"] == 1


def test_batch_identity_comes_from_file_bytes(tmp_path: Path) -> None:
    batch = make_batch(tmp_path, [message("ais", "{}", "2026-01-01T00:00:01.000Z")])
    digest = hashlib.sha256((tmp_path / "batch.jsonl").read_bytes()).hexdigest()

    assert batch.batch_id == f"batch-{digest[:16]}"
    assert batch.source_name == "batch.jsonl"


def test_parsing_bytes_matches_reading_the_file(tmp_path: Path) -> None:
    make_batch(tmp_path, [message("ais", _PAYLOAD, "2026-01-01T00:00:01.000Z")])
    path = tmp_path / "batch.jsonl"

    assert parse_batch(path.read_bytes(), path.name) == read_batch_file(path)


@pytest.mark.parametrize(
    "bad_line",
    [
        "not json",
        "",
        "[]",
        json.dumps({"source": "ais", "payload": "{}"}),
        json.dumps({"source": "x", "received_at": "2026-01-01T00:00:01.000Z", "payload": "{}"}),
        json.dumps({"source": "ais", "received_at": "2026-01-01T00:00:01Z", "payload": "{}"}),
        json.dumps({"source": "ais", "received_at": "2026-01-01T00:00:01.000Z", "payload": {}}),
    ],
)
def test_bad_envelope_fails_before_writing(
    database: Database, tmp_path: Path, bad_line: str
) -> None:
    good = json.dumps(
        {"source": "ais", "received_at": "2026-01-01T00:00:01.000Z", "payload": "{}"}
    )
    path = tmp_path / "bad.jsonl"
    path.write_text(f"{good}\n{bad_line}\n{good}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="第 2 行"):
        land_batch(database, read_batch_file(path))
    assert set(table_counts(database).values()) == {0}
