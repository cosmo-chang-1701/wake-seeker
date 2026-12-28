"""Enrich & Correlate：讀取本批次內容列計算，只寫入本批次持有的列。"""

import json
from dataclasses import asdict

from api.db import Database
from api.pipeline.config import CorrelationConfig, PipelineConfig
from api.pipeline.correlate import RfCorrelation, correlate_rf
from api.pipeline.enrich import (
    AisEnrichment,
    AisFix,
    RfDetection,
    RfEnrichment,
    enrich_ais,
    enrich_rf,
)
from api.pipeline.features import FEATURE_VERSION, build_vectors
from api.pipeline.messages import StageCounts
from api.pipeline.queries import (
    count_rows,
    in_batch_content,
    require_landed_batch,
    require_stages_current,
)
from api.pipeline.station_episodes import OwnedEpisode, load_heartbeats, owned_episodes

_REQUIRED_STAGES = ("normalize", "dedupe_validate")

_COUNT_CORRELATIONS = "SELECT COUNT(*) AS total FROM correlations WHERE batch_id = ?"
_COUNT_CURRENT = _COUNT_CORRELATIONS + " AND is_current = 1"

_CORRELATION_COLUMNS = (
    "correlation_id",
    "batch_id",
    "kind",
    "anchor_raw_id",
    "matched_raw_id",
    "mmsi",
    "status",
    "candidate_count",
    "time_delta_ms",
    "distance_m",
    "gate_m",
    "confidence",
    "confidence_level",
    "components_json",
    "fingerprint_mmsi",
    "fingerprint_support",
    "fingerprint_share",
    "is_current",
)
# 不刪除關聯列：下游事件以 correlation_id 回溯，失效者僅標記 is_current = 0
_UPSERT_CORRELATION = (
    f"INSERT INTO correlations ({', '.join(_CORRELATION_COLUMNS)})"
    f" VALUES ({', '.join('?' for _ in _CORRELATION_COLUMNS)})"
    " ON CONFLICT (correlation_id) DO UPDATE SET "
    + ", ".join(f"{column} = excluded.{column}" for column in _CORRELATION_COLUMNS[1:])
)


def enrich_correlate_batch(
    database: Database, batch_id: str, config: PipelineConfig
) -> StageCounts:
    with database.transaction():
        require_landed_batch(database, batch_id)
        require_stages_current(database, batch_id, _REQUIRED_STAGES)
        before = count_rows(database, _COUNT_CORRELATIONS, batch_id)
        fixes = _load_ais(database, batch_id)
        detections = _load_rf(database, batch_id)
        ais_rows = [r for r in enrich_ais(fixes, config.enrichment) if r.batch_id == batch_id]
        rf_rows = [r for r in enrich_rf(detections, config.enrichment) if r.batch_id == batch_id]
        correlations = correlate_rf(detections, fixes, config.correlation)
        heartbeats = load_heartbeats(database, batch_id)
        episodes = owned_episodes(heartbeats, batch_id, config.enrichment.heartbeat_silence_s)
        _write_ais_enrichments(database, batch_id, ais_rows)
        _write_rf_enrichments(database, batch_id, rf_rows)
        _write_correlations(
            database, batch_id, correlations, ais_rows, episodes, config.correlation
        )
        _write_features(database, batch_id, correlations)
        counts = StageCounts(
            input_count=len(ais_rows)
            + len(rf_rows)
            + sum(h.batch_id == batch_id for h in heartbeats),
            output_count=count_rows(database, _COUNT_CURRENT, batch_id),
            new_count=count_rows(database, _COUNT_CORRELATIONS, batch_id) - before,
        )
    return counts


def _load_ais(database: Database, batch_id: str) -> list[AisFix]:
    rows = database.fetch_all(
        "SELECT raw_id, batch_id, mmsi, event_time_ms, lat, lon, sog, cog, ship_type"
        f" FROM ais_positions WHERE {in_batch_content('raw_id')}",
        (batch_id,),
    )
    return [AisFix(**row) for row in rows]


def _load_rf(database: Database, batch_id: str) -> list[RfDetection]:
    rows = database.fetch_all(
        "SELECT raw_id, batch_id, event_time_ms, lat, lon, signal_strength_dbm,"
        " position_uncertainty_m, fingerprint_id"
        f" FROM rf_detections WHERE {in_batch_content('raw_id')}",
        (batch_id,),
    )
    return [RfDetection(**row) for row in rows]


def _write_ais_enrichments(database: Database, batch_id: str, rows: list[AisEnrichment]) -> None:
    database.execute("DELETE FROM ais_enrichments WHERE batch_id = ?", (batch_id,))
    database.execute_many(
        "INSERT INTO ais_enrichments (raw_id, batch_id, prev_raw_id, elapsed_ms, distance_m,"
        " implied_speed_kn, distance_to_shore_m, is_gap, is_jump, segment_break)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                r.raw_id,
                r.batch_id,
                r.prev_raw_id,
                r.elapsed_ms,
                r.distance_m,
                r.implied_speed_kn,
                r.distance_to_shore_m,
                int(r.is_gap),
                int(r.is_jump),
                int(r.segment_break),
            )
            for r in rows
        ],
    )


def _write_rf_enrichments(database: Database, batch_id: str, rows: list[RfEnrichment]) -> None:
    database.execute("DELETE FROM rf_enrichments WHERE batch_id = ?", (batch_id,))
    database.execute_many(
        "INSERT INTO rf_enrichments"
        " (raw_id, batch_id, prev_raw_id, signal_delta_db, distance_to_shore_m)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            (r.raw_id, r.batch_id, r.prev_raw_id, r.signal_delta_db, r.distance_to_shore_m)
            for r in rows
        ],
    )


def _write_correlations(
    database: Database,
    batch_id: str,
    correlations: list[RfCorrelation],
    ais_rows: list[AisEnrichment],
    episodes: list[OwnedEpisode],
    config: CorrelationConfig,
) -> None:
    database.execute("UPDATE correlations SET is_current = 0 WHERE batch_id = ?", (batch_id,))
    rows = [_rf_row(c, config) for c in correlations if c.detection.batch_id == batch_id]
    rows += [_track_row(r) for r in ais_rows if r.is_gap or r.is_jump]
    rows += [_station_row(episode) for episode in episodes]
    database.execute_many(
        _UPSERT_CORRELATION,
        [tuple(row.get(column) for column in _CORRELATION_COLUMNS) for row in rows],
    )


def _components_json(correlation: RfCorrelation, config: CorrelationConfig) -> str:
    """同時記錄各項分數與權重，操作員才能檢視信心值如何組成。"""
    if correlation.components is None:
        return "{}"
    return json.dumps(
        {
            name: {"value": round(value, 6), "weight": getattr(config, f"weight_{name}")}
            for name, value in asdict(correlation.components).items()
        },
        sort_keys=True,
    )


def _rf_row(correlation: RfCorrelation, config: CorrelationConfig) -> dict[str, object]:
    """未列出的欄位寫入 NULL。"""
    detection, match = correlation.detection, correlation.match
    row: dict[str, object] = {
        "correlation_id": f"rf:{detection.raw_id}",
        "batch_id": detection.batch_id,
        "kind": "rf_ais",
        "anchor_raw_id": detection.raw_id,
        "status": "unmatched" if match is None else "matched",
        "candidate_count": correlation.candidate_count,
        "gate_m": correlation.gate_m,
        "confidence": correlation.confidence,
        "confidence_level": correlation.level,
        "components_json": _components_json(correlation, config),
        "fingerprint_mmsi": correlation.fingerprint_mmsi,
        "fingerprint_support": correlation.fingerprint_support,
        "fingerprint_share": correlation.fingerprint_share,
        "is_current": 1,
    }
    if match is not None:
        row |= {
            "matched_raw_id": match.fix.raw_id,
            "mmsi": match.fix.mmsi,
            "time_delta_ms": match.time_delta_ms,
            "distance_m": match.distance_m,
        }
    return row


def _track_row(enrichment: AisEnrichment) -> dict[str, object]:
    """AIS 軌跡中斷或跳變：關聯本筆與前一筆。"""
    assert enrichment.elapsed_ms is not None
    return {
        "correlation_id": f"track:{enrichment.raw_id}",
        "batch_id": enrichment.batch_id,
        "kind": "ais_track",
        "anchor_raw_id": enrichment.raw_id,
        "matched_raw_id": enrichment.prev_raw_id,
        "status": "matched",
        "candidate_count": 1,
        "time_delta_ms": -enrichment.elapsed_ms,
        "distance_m": enrichment.distance_m,
        "components_json": "{}",
        "fingerprint_support": 0,
        "is_current": 1,
    }


def _station_row(owned: OwnedEpisode) -> dict[str, object]:
    """站台異常期間：關聯本批次的第一筆異常心跳與收尾心跳。"""
    anchor, matched = owned.anchor, owned.matched
    return {
        "correlation_id": owned.correlation_id,
        "batch_id": anchor.batch_id,
        "kind": "station_heartbeat",
        "anchor_raw_id": anchor.raw_id,
        "matched_raw_id": None if matched is None else matched.raw_id,
        "status": "unmatched" if matched is None else "matched",
        "candidate_count": len(owned.episode.abnormal),
        "time_delta_ms": None if matched is None else matched.event_time_ms - anchor.event_time_ms,
        "components_json": "{}",
        "fingerprint_support": 0,
        "is_current": 1,
    }


def _write_features(
    database: Database, batch_id: str, correlations: list[RfCorrelation]
) -> None:
    database.execute(
        "DELETE FROM features WHERE batch_id = ? AND feature_version = ?",
        (batch_id, FEATURE_VERSION),
    )
    database.execute_many(
        "INSERT INTO features (raw_id, feature_version, batch_id, vector_json)"
        " VALUES (?, ?, ?, ?)",
        [
            (raw_id, FEATURE_VERSION, batch_id, json.dumps(vector, sort_keys=True))
            for raw_id, vector in build_vectors(correlations, batch_id).items()
        ],
    )
