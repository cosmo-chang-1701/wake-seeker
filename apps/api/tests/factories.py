"""測試用的手寫小批次。"""

import json
from pathlib import Path
from typing import Any

from api.db import Database
from api.pipeline.messages import RawBatch, RawMessage, read_batch_file

DATA_TABLES = (
    "ingest_batches",
    "raw_messages",
    "normalized_messages",
    "deduped_messages",
    "ais_positions",
    "rf_detections",
    "station_heartbeats",
    "quarantine",
    "quarantine_reasons",
    "ais_enrichments",
    "rf_enrichments",
    "correlations",
    "features",
    "vessels",
    "inference_records",
    "events",
    "event_correlations",
)


def message(source: str, payload: dict[str, Any] | str, received_at: str) -> RawMessage:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return RawMessage(source=source, received_at=received_at, payload=text)


def make_batch(directory: Path, messages: list[RawMessage], name: str = "batch.jsonl") -> RawBatch:
    path = directory / name
    path.write_text(
        "".join(
            json.dumps(
                {"source": m.source, "received_at": m.received_at, "payload": m.payload}
            )
            + "\n"
            for m in messages
        ),
        encoding="utf-8",
    )
    return read_batch_file(path)


def ais(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "mmsi": "999000001",
        "timestamp": "2026-01-01T00:00:00Z",
        "lat": 10.5,
        "lon": 20.5,
        "sog": 12.0,
        "cog": 90.0,
        "ship_type": "cargo",
        "station_id": "ST-1",
    }
    return payload | overrides


def rf(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "RF-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "station_id": "ST-1",
        "freq_mhz": 161.975,
        "signal_strength_dbm": -80.0,
        "estimated_lat": 10.5,
        "estimated_lon": 20.5,
        "position_uncertainty_m": 150.0,
        "fingerprint_id": None,
    }
    return payload | overrides


def heartbeat(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "station_id": "ST-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "status": "online",
        "clock_offset_ms": 0,
        "buffered_records": 0,
    }
    return payload | overrides


def table_counts(database: Database) -> dict[str, int]:
    return {
        table: database.fetch_all(f"SELECT COUNT(*) AS total FROM {table}")[0]["total"]
        for table in DATA_TABLES
    }
