"""M5 本體層與航跡資料表存取輔助（SQLite 與 PostgreSQL 共用）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, cast

from api.db import Database
from api.ontology.models import (
    AssetAvailability,
    AssetType,
    AssetView,
    AssociationStatus,
    AssociationView,
    DetectionView,
    EmitterView,
    LineageEventKind,
    LineageEventView,
    LinkedEventView,
    TrackStatus,
    TrackSummary,
    UncertaintyEllipse,
)

TRACK_COLUMNS = (
    "track_id",
    "status",
    "vessel_mmsi",
    "emitter_id",
    "last_lat",
    "last_lon",
    "last_sog",
    "last_cog",
    "last_position_at",
    "last_position_at_ms",
    "last_source",
    "last_station",
    "last_age_s",
    "uncertainty_semi_major_m",
    "uncertainty_semi_minor_m",
    "uncertainty_bearing_deg",
    "confidence",
    "created_by",
    "created_at",
    "updated_at",
    "reason",
    "merged_into_track_id",
    "schema_version",
)

DETECTION_COLUMNS = (
    "detection_id",
    "raw_id",
    "source",
    "station",
    "position_at",
    "position_at_ms",
    "received_at",
    "age_s",
    "lat",
    "lon",
    "sog",
    "cog",
    "confidence",
    "original_track_id",
    "current_track_id",
    "emitter_id",
    "mmsi",
    "created_at",
    "schema_version",
)

_TRACK_SELECT = ", ".join(TRACK_COLUMNS)
_DETECTION_SELECT = ", ".join(DETECTION_COLUMNS)


def row_to_track(row: dict[str, Any], *, detection_count: int = 0) -> TrackSummary:
    return TrackSummary(
        track_id=str(row["track_id"]),
        status=cast(TrackStatus, str(row["status"])),
        vessel_mmsi=str(row["vessel_mmsi"]) if row["vessel_mmsi"] is not None else None,
        emitter_id=str(row["emitter_id"]) if row["emitter_id"] is not None else None,
        last_lat=float(row["last_lat"]),
        last_lon=float(row["last_lon"]),
        last_sog=float(row["last_sog"]) if row["last_sog"] is not None else None,
        last_cog=float(row["last_cog"]) if row["last_cog"] is not None else None,
        last_position_at=str(row["last_position_at"]),
        last_position_at_ms=int(row["last_position_at_ms"]),
        last_source=str(row["last_source"]),
        last_station=str(row["last_station"]) if row["last_station"] is not None else None,
        last_age_s=float(row["last_age_s"]) if row["last_age_s"] is not None else None,
        uncertainty=UncertaintyEllipse(
            semi_major_m=float(row["uncertainty_semi_major_m"]),
            semi_minor_m=float(row["uncertainty_semi_minor_m"]),
            bearing_deg=float(row["uncertainty_bearing_deg"]),
        ),
        confidence=float(row["confidence"]),
        created_by=str(row["created_by"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        reason=str(row["reason"]),
        merged_into_track_id=(
            str(row["merged_into_track_id"])
            if row["merged_into_track_id"] is not None
            else None
        ),
        schema_version=int(row["schema_version"]),
        detection_count=detection_count,
    )


def row_to_detection(row: dict[str, Any]) -> DetectionView:
    return DetectionView(
        detection_id=str(row["detection_id"]),
        raw_id=str(row["raw_id"]),
        source=str(row["source"]),
        station=str(row["station"]) if row["station"] is not None else None,
        position_at=str(row["position_at"]),
        position_at_ms=int(row["position_at_ms"]),
        received_at=str(row["received_at"]),
        age_s=float(row["age_s"]) if row["age_s"] is not None else None,
        lat=float(row["lat"]),
        lon=float(row["lon"]),
        sog=float(row["sog"]) if row["sog"] is not None else None,
        cog=float(row["cog"]) if row["cog"] is not None else None,
        confidence=float(row["confidence"]) if row["confidence"] is not None else None,
        original_track_id=(
            str(row["original_track_id"]) if row["original_track_id"] is not None else None
        ),
        current_track_id=(
            str(row["current_track_id"]) if row["current_track_id"] is not None else None
        ),
        emitter_id=str(row["emitter_id"]) if row["emitter_id"] is not None else None,
        mmsi=str(row["mmsi"]) if row["mmsi"] is not None else None,
        created_at=str(row["created_at"]),
        schema_version=int(row["schema_version"]),
    )


def row_to_lineage(row: dict[str, Any]) -> LineageEventView:
    det_ids_raw = json.loads(str(row["detection_ids_json"]))
    prev_raw = json.loads(str(row["previous_snapshot_json"]))
    new_raw = json.loads(str(row["new_snapshot_json"]))
    return LineageEventView(
        lineage_id=str(row["lineage_id"]),
        event_kind=cast(LineageEventKind, str(row["event_kind"])),
        primary_track_id=str(row["primary_track_id"]),
        secondary_track_id=(
            str(row["secondary_track_id"]) if row["secondary_track_id"] is not None else None
        ),
        detection_ids=tuple(str(item) for item in det_ids_raw),
        previous_snapshot=dict(prev_raw) if isinstance(prev_raw, dict) else {},
        new_snapshot=dict(new_raw) if isinstance(new_raw, dict) else {},
        reverted_lineage_id=(
            str(row["reverted_lineage_id"]) if row["reverted_lineage_id"] is not None else None
        ),
        actor=str(row["actor"]),
        reason=str(row["reason"]),
        confidence=float(row["confidence"]) if row["confidence"] is not None else None,
        created_at=str(row["created_at"]),
        schema_version=int(row["schema_version"]),
    )


def row_to_association(row: dict[str, Any]) -> AssociationView:
    evidence_raw = json.loads(str(row["evidence_json"]))
    return AssociationView(
        association_id=str(row["association_id"]),
        track_id=str(row["track_id"]),
        vessel_mmsi=str(row["vessel_mmsi"]) if row["vessel_mmsi"] is not None else None,
        emitter_id=str(row["emitter_id"]) if row["emitter_id"] is not None else None,
        status=cast(AssociationStatus, str(row["status"])),
        confidence=float(row["confidence"]),
        reason=str(row["reason"]),
        evidence=dict(evidence_raw) if isinstance(evidence_raw, dict) else {},
        proposed_by=str(row["proposed_by"]),
        proposed_at=str(row["proposed_at"]),
        decided_by=str(row["decided_by"]) if row["decided_by"] is not None else None,
        decided_at=str(row["decided_at"]) if row["decided_at"] is not None else None,
        decision_reason=(
            str(row["decision_reason"]) if row["decision_reason"] is not None else None
        ),
        schema_version=int(row["schema_version"]),
    )


def row_to_emitter(row: dict[str, Any]) -> EmitterView:
    return EmitterView(
        emitter_id=str(row["emitter_id"]),
        fingerprint_id=str(row["fingerprint_id"]),
        freq_band_mhz=str(row["freq_band_mhz"]) if row["freq_band_mhz"] is not None else None,
        feature_version=str(row["feature_version"]),
        schema_version=int(row["schema_version"]),
        created_at=str(row["created_at"]),
        created_by=str(row["created_by"]),
    )


def row_to_asset(row: dict[str, Any]) -> AssetView:
    return AssetView(
        asset_id=str(row["asset_id"]),
        name=str(row["name"]),
        asset_type=cast(AssetType, str(row["asset_type"])),
        availability=cast(AssetAvailability, str(row["availability"])),
        lat=float(row["lat"]) if row["lat"] is not None else None,
        lon=float(row["lon"]) if row["lon"] is not None else None,
        synthetic_cost=float(row["synthetic_cost"]),
        is_synthetic=bool(row["is_synthetic"]),
        updated_at=str(row["updated_at"]),
        schema_version=int(row["schema_version"]),
    )


def row_to_linked_event(row: dict[str, Any]) -> LinkedEventView:
    return LinkedEventView(
        event_id=str(row["event_id"]),
        event_type=str(row["event_type"]),
        status=str(row["status"]),
        started_at=str(row["started_at"]),
        ended_at=str(row["ended_at"]),
        lat=float(row["lat"]) if row["lat"] is not None else None,
        lon=float(row["lon"]) if row["lon"] is not None else None,
        confidence=float(row["confidence"]) if row["confidence"] is not None else None,
        is_current=bool(row["is_current"]),
    )


def batch_exists(database: Database, batch_id: str) -> bool:
    rows = database.fetch_all(
        "SELECT 1 AS present FROM ingest_batches WHERE batch_id = ?", (batch_id,)
    )
    return bool(rows)


def fetch_track_row(database: Database, track_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        f"SELECT {_TRACK_SELECT} FROM tracks WHERE track_id = ?", (track_id,)
    )
    return rows[0] if rows else None


def fetch_track_detection_rows(database: Database, track_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        f"SELECT {_DETECTION_SELECT} FROM detections"
        " WHERE current_track_id = ? ORDER BY position_at_ms ASC, detection_id ASC",
        (track_id,),
    )


def fetch_detection_counts_by_track(
    database: Database, track_ids: Sequence[str]
) -> dict[str, int]:
    if not track_ids:
        return {}
    placeholders = ", ".join("?" for _ in track_ids)
    rows = database.fetch_all(
        "SELECT current_track_id, COUNT(*) AS total FROM detections"
        f" WHERE current_track_id IN ({placeholders}) GROUP BY current_track_id",
        list(track_ids),
    )
    return {str(row["current_track_id"]): int(row["total"]) for row in rows}


def fetch_rf_uncertainties_for_detections(
    database: Database, raw_ids: Sequence[str]
) -> list[float]:
    if not raw_ids:
        return []
    placeholders = ", ".join("?" for _ in raw_ids)
    rows = database.fetch_all(
        "SELECT position_uncertainty_m FROM rf_detections"
        f" WHERE raw_id IN ({placeholders})",
        list(raw_ids),
    )
    return [float(row["position_uncertainty_m"]) for row in rows]


def insert_track_row(database: Database, row: dict[str, Any]) -> None:
    placeholders = ", ".join("?" for _ in TRACK_COLUMNS)
    values = [row[column] for column in TRACK_COLUMNS]
    database.execute(
        f"INSERT INTO tracks ({_TRACK_SELECT}) VALUES ({placeholders})", values
    )


def update_track_row(database: Database, row: dict[str, Any]) -> None:
    assignments = ", ".join(f"{column} = ?" for column in TRACK_COLUMNS if column != "track_id")
    values = [row[column] for column in TRACK_COLUMNS if column != "track_id"]
    values.append(row["track_id"])
    database.execute(f"UPDATE tracks SET {assignments} WHERE track_id = ?", values)


def insert_lineage_event(
    database: Database,
    *,
    lineage_id: str,
    event_kind: LineageEventKind,
    primary_track_id: str,
    secondary_track_id: str | None,
    detection_ids: Sequence[str],
    previous_snapshot: dict[str, object],
    new_snapshot: dict[str, object],
    reverted_lineage_id: str | None,
    actor: str,
    reason: str,
    confidence: float | None,
    created_at: str,
    schema_version: int = 1,
) -> None:
    database.execute(
        "INSERT INTO track_lineage_events ("
        "lineage_id, event_kind, primary_track_id, secondary_track_id,"
        " detection_ids_json, previous_snapshot_json, new_snapshot_json,"
        " reverted_lineage_id, actor, reason, confidence, created_at, schema_version"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            lineage_id,
            event_kind,
            primary_track_id,
            secondary_track_id,
            json.dumps(list(detection_ids), ensure_ascii=False, separators=(",", ":")),
            json.dumps(previous_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            json.dumps(new_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            reverted_lineage_id,
            actor,
            reason,
            confidence,
            created_at,
            schema_version,
        ),
    )


def fetch_lineage_row(database: Database, lineage_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        "SELECT * FROM track_lineage_events WHERE lineage_id = ?", (lineage_id,)
    )
    return rows[0] if rows else None


def lineage_already_reverted(database: Database, lineage_id: str) -> bool:
    rows = database.fetch_all(
        "SELECT 1 AS present FROM track_lineage_events"
        " WHERE event_kind = 'revert' AND reverted_lineage_id = ?",
        (lineage_id,),
    )
    return bool(rows)


def fetch_track_lineage_rows(database: Database, track_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT * FROM track_lineage_events"
        " WHERE primary_track_id = ? OR secondary_track_id = ?"
        " ORDER BY created_at ASC, lineage_id ASC",
        (track_id, track_id),
    )


def fetch_track_association_rows(database: Database, track_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT * FROM track_associations WHERE track_id = ?"
        " ORDER BY proposed_at ASC, association_id ASC",
        (track_id,),
    )


def fetch_track_event_rows(database: Database, track_id: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT event_id, event_type, status, started_at, ended_at,"
        " lat, lon, confidence, is_current"
        " FROM events WHERE track_id = ? ORDER BY started_at_ms ASC, event_id ASC",
        (track_id,),
    )


def fetch_association_row(database: Database, association_id: str) -> dict[str, Any] | None:
    rows = database.fetch_all(
        "SELECT * FROM track_associations WHERE association_id = ?", (association_id,)
    )
    return rows[0] if rows else None


def list_tracks(
    database: Database,
    *,
    status: TrackStatus | None = None,
    include_closed: bool = False,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[TrackSummary], int]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    elif not include_closed:
        clauses.append("status != 'closed'")
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(
        database.fetch_all(f"SELECT COUNT(*) AS total FROM tracks{where}", params)[0]["total"]
    )
    rows = database.fetch_all(
        f"SELECT {_TRACK_SELECT} FROM tracks{where}"
        " ORDER BY last_position_at_ms DESC, track_id ASC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    counts = fetch_detection_counts_by_track(
        database, [str(row["track_id"]) for row in rows]
    )
    items = [
        row_to_track(row, detection_count=counts.get(str(row["track_id"]), 0))
        for row in rows
    ]
    return items, total


def list_associations(
    database: Database,
    *,
    status: AssociationStatus | None = None,
    track_id: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[AssociationView], int]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if track_id is not None:
        clauses.append("track_id = ?")
        params.append(track_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(
        database.fetch_all(
            f"SELECT COUNT(*) AS total FROM track_associations{where}", params
        )[0]["total"]
    )
    rows = database.fetch_all(
        f"SELECT * FROM track_associations{where}"
        " ORDER BY proposed_at DESC, association_id ASC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    return [row_to_association(row) for row in rows], total


def list_emitters(
    database: Database, *, limit: int = 200, offset: int = 0
) -> tuple[list[EmitterView], int]:
    total = int(database.fetch_all("SELECT COUNT(*) AS total FROM emitters")[0]["total"])
    rows = database.fetch_all(
        "SELECT * FROM emitters ORDER BY created_at DESC, emitter_id ASC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [row_to_emitter(row) for row in rows], total


def list_assets(
    database: Database, *, limit: int = 200, offset: int = 0
) -> tuple[list[AssetView], int]:
    total = int(database.fetch_all("SELECT COUNT(*) AS total FROM assets")[0]["total"])
    rows = database.fetch_all(
        "SELECT * FROM assets ORDER BY asset_id ASC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [row_to_asset(row) for row in rows], total
