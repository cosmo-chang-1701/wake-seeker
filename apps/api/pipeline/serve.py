"""Serve：更新船舶最新位置、記錄推論並寫入候選事件。

計算讀取本批次內容列，寫入僅限錨點由本批次持有者（vessels 為全域最新值，不在此限）。
"""

import hashlib
import json
import time
from collections.abc import Sequence
from typing import Any

from api.db import Database
from api.pipeline.classifier import Classifier, Prediction, RuleBaselineClassifier
from api.pipeline.config import PipelineConfig
from api.pipeline.events import (
    EventDraft,
    RfObservation,
    TrackBreak,
    TrackFix,
    detect_ais_gaps,
    detect_dark_targets,
    detect_jumps,
    detect_station_degraded,
)
from api.pipeline.messages import StageCounts
from api.pipeline.queries import (
    StagePrerequisiteError,
    count_rows,
    in_batch_content,
    require_landed_batch,
    require_stages_current,
)
from api.pipeline.station_episodes import OwnedEpisode, load_heartbeats, owned_episodes
from api.pipeline.timeutil import now_text

_REQUIRED_STAGES = ("normalize", "dedupe_validate", "enrich_correlate")

_COUNT_CORRELATIONS = (
    "SELECT COUNT(*) AS total FROM correlations WHERE batch_id = ? AND is_current = 1"
)
_COUNT_EVENTS = "SELECT COUNT(*) AS total FROM events WHERE batch_id = ?"
_COUNT_CURRENT_EVENTS = _COUNT_EVENTS + " AND is_current = 1"

_VESSEL_COLUMNS = (
    "mmsi",
    "ship_type",
    "last_raw_id",
    "batch_id",
    "last_event_time",
    "last_event_time_ms",
    "lat",
    "lon",
    "sog",
    "cog",
)
_UPSERT_VESSEL = (
    f"INSERT INTO vessels ({', '.join(_VESSEL_COLUMNS)})"
    f" VALUES ({', '.join('?' for _ in _VESSEL_COLUMNS)})"
    " ON CONFLICT (mmsi) DO UPDATE SET "
    + ", ".join(f"{column} = excluded.{column}" for column in _VESSEL_COLUMNS[1:])
)

_EVENT_COLUMNS = (
    "event_id",
    "batch_id",
    "event_type",
    "anchor_raw_id",
    "mmsi",
    "started_at",
    "started_at_ms",
    "ended_at",
    "ended_at_ms",
    "lat",
    "lon",
    "position_uncertainty_m",
    "confidence",
    "details_json",
    "detected_at",
    "is_current",
    "station_id",
)
# status 由操作員決定、detected_at 為首次偵測時間，重跑一律不覆寫
_EVENT_PRESERVED = ("event_id", "detected_at")
_UPSERT_EVENT = (
    f"INSERT INTO events ({', '.join(_EVENT_COLUMNS)})"
    f" VALUES ({', '.join('?' for _ in _EVENT_COLUMNS)})"
    " ON CONFLICT (event_id) DO UPDATE SET "
    + ", ".join(
        f"{column} = excluded.{column}"
        for column in _EVENT_COLUMNS
        if column not in _EVENT_PRESERVED
    )
)

_FIX_COLUMNS = ("raw_id", "mmsi", "event_time", "event_time_ms", "lat", "lon", "ship_type")


def serve_batch(
    database: Database,
    batch_id: str,
    config: PipelineConfig,
    classifier: Classifier | None = None,
) -> StageCounts:
    model = classifier or RuleBaselineClassifier(config.classifier)
    with database.transaction():
        require_landed_batch(database, batch_id)
        require_stages_current(database, batch_id, _REQUIRED_STAGES)
        _require_correlated(database, batch_id)
        before = count_rows(database, _COUNT_EVENTS, batch_id)
        _write_vessels(database, batch_id)
        predictions = _infer(database, batch_id, model)
        _write_events(database, batch_id, config, model, predictions)
        counts = StageCounts(
            input_count=count_rows(database, _COUNT_CORRELATIONS, batch_id),
            output_count=count_rows(database, _COUNT_CURRENT_EVENTS, batch_id),
            new_count=count_rows(database, _COUNT_EVENTS, batch_id) - before,
        )
    return counts


def _require_correlated(database: Database, batch_id: str) -> None:
    """跨批次內容由持有批次負責關聯；缺漏時事件判斷會默默少算。"""
    rows = database.fetch_all(
        "SELECT d.batch_id FROM rf_detections d"
        f" WHERE {in_batch_content('d.raw_id')} AND NOT EXISTS ("
        "SELECT 1 FROM correlations c WHERE c.kind = 'rf_ais'"
        " AND c.anchor_raw_id = d.raw_id AND c.is_current = 1)"
        " ORDER BY d.batch_id LIMIT 1",
        (batch_id,),
    )
    if rows:
        owner = rows[0]["batch_id"]
        raise StagePrerequisiteError(
            f"批次 {owner} 持有的 RF 偵測缺少現行關聯，請先對批次 {owner} 執行 enrich_correlate"
        )


def _write_vessels(database: Database, batch_id: str) -> None:
    """最新定位取自全部批次，匯入舊批次才不會讓船舶位置倒退。

    vessels 是衍生資料：重跑可能把定位移入隔離區，指向它的列須改指仍存在的定位，
    已無任何定位的船舶則移除。
    """
    database.execute(
        "DELETE FROM vessels WHERE NOT EXISTS ("
        "SELECT 1 FROM ais_positions p WHERE p.mmsi = vessels.mmsi)"
    )
    rows = database.fetch_all(
        "SELECT mmsi, ship_type, raw_id AS last_raw_id, batch_id,"
        " event_time AS last_event_time, event_time_ms AS last_event_time_ms,"
        " lat, lon, sog, cog FROM ("
        "SELECT p.*, ROW_NUMBER() OVER (PARTITION BY p.mmsi"
        " ORDER BY p.event_time_ms DESC, p.raw_id DESC) AS position_rank"
        " FROM ais_positions p WHERE p.mmsi IN ("
        f"SELECT mmsi FROM ais_positions WHERE {in_batch_content('raw_id')}"
        # 移出的定位已不在 ais_positions，不論原屬哪個批次，前一個子查詢都無法憑它找到船舶
        " UNION SELECT v.mmsi FROM vessels v WHERE NOT EXISTS ("
        "SELECT 1 FROM ais_positions f WHERE f.raw_id = v.last_raw_id))"
        ") ranked WHERE position_rank = 1",
        (batch_id,),
    )
    database.execute_many(
        _UPSERT_VESSEL, [tuple(row[column] for column in _VESSEL_COLUMNS) for row in rows]
    )


def _infer(database: Database, batch_id: str, model: Classifier) -> dict[str, Prediction]:
    """對本批次持有的每筆 RF 偵測推論並留下紀錄，回傳以 raw_id 為鍵的結果。"""
    rows = database.fetch_all(
        "SELECT d.raw_id, f.vector_json FROM rf_detections d"
        " LEFT JOIN features f ON f.raw_id = d.raw_id AND f.feature_version = ?"
        " WHERE d.batch_id = ? ORDER BY d.raw_id",
        (model.feature_version, batch_id),
    )
    last_sequences = _last_inference_sequences(database, batch_id, model)
    predictions: dict[str, Prediction] = {}
    records: list[tuple[object, ...]] = []
    for row in rows:
        raw_id, vector = row["raw_id"], row["vector_json"]
        if vector is None:
            raise RuntimeError(
                f"偵測 {raw_id} 沒有版本 {model.feature_version} 的特徵，與分類器要求不符"
            )
        features = json.loads(vector)
        started = time.perf_counter()
        prediction = model.predict(features)
        duration_ms = (time.perf_counter() - started) * 1000
        predictions[raw_id] = prediction
        features_hash = hashlib.sha256(vector.encode("utf-8")).hexdigest()
        # 每次執行都是一次新的推論，以序號而非特徵內容區分
        sequence = last_sequences.get(raw_id, 0) + 1
        key = (raw_id, model.name, model.version, model.feature_version)
        identity = "|".join((*key, str(sequence)))
        inference_id = "inf-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        records.append(
            (
                inference_id,
                batch_id,
                *key,
                features_hash,
                prediction.label,
                json.dumps(prediction.probabilities, sort_keys=True),
                duration_ms,
                now_text(),
                sequence,
            )
        )
    # 不忽略衝突：序號重複代表有並行寫入或邏輯錯誤，須讓階段失敗回滾
    database.execute_many(
        "INSERT INTO inference_records (inference_id, batch_id, raw_id, model_name,"
        " model_version, feature_version, features_hash, label, probabilities_json,"
        " duration_ms, inferred_at, inference_seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        records,
    )
    return predictions


def _last_inference_sequences(
    database: Database, batch_id: str, model: Classifier
) -> dict[str, int]:
    """本批次各偵測在此模型與特徵版本下已用過的最大序號。"""
    rows = database.fetch_all(
        "SELECT raw_id, MAX(inference_seq) AS last_seq FROM inference_records"
        " WHERE batch_id = ? AND model_name = ? AND model_version = ? AND feature_version = ?"
        " GROUP BY raw_id",
        (batch_id, model.name, model.version, model.feature_version),
    )
    return {row["raw_id"]: row["last_seq"] for row in rows}


def _write_events(
    database: Database,
    batch_id: str,
    config: PipelineConfig,
    model: Classifier,
    predictions: dict[str, Prediction],
) -> None:
    # 不刪除事件：不再成立者僅標記失效，保留處置狀態與關聯
    database.execute("UPDATE events SET is_current = 0 WHERE batch_id = ?", (batch_id,))
    breaks = _load_breaks(database, batch_id)
    detections = _load_observations(database, batch_id)
    gaps = detect_ais_gaps(
        breaks, detections, _load_tracks(database, batch_id), config.events, config.enrichment
    )
    evidence = _current_gap_evidence(database) | {
        link.correlation_id for gap in gaps for link in gap.links if link.role == "evidence"
    }
    owned = [d for d in detections if d.raw_id in predictions]
    dark = detect_dark_targets(
        owned, predictions, (model.name, model.version), evidence, config.events
    )
    stations = detect_station_degraded(
        _load_episodes(database, batch_id, config.enrichment.heartbeat_silence_s), config.events
    )
    jumps = detect_jumps(breaks, config.enrichment)
    _upsert_events(database, batch_id, [*gaps, *dark, *jumps, *stations])


def _current_gap_evidence(database: Database) -> set[str]:
    """本批次事件此時已標記失效，查得的即是其他批次仍成立的佐證。"""
    rows = database.fetch_all(
        "SELECT l.correlation_id FROM event_correlations l"
        " JOIN events e ON e.event_id = l.event_id"
        " WHERE e.event_type = 'ais_gap' AND e.is_current = 1 AND l.role = 'evidence'"
    )
    return {row["correlation_id"] for row in rows}


def _load_observations(database: Database, batch_id: str) -> list[RfObservation]:
    rows = database.fetch_all(
        "SELECT c.correlation_id, d.raw_id, d.detection_id, d.event_time, d.event_time_ms,"
        " d.lat, d.lon, d.position_uncertainty_m, d.signal_strength_dbm, d.fingerprint_id,"
        " c.status, c.fingerprint_mmsi, c.gate_m, c.candidate_count, c.mmsi AS matched_mmsi"
        " FROM rf_detections d JOIN correlations c"
        " ON c.kind = 'rf_ais' AND c.anchor_raw_id = d.raw_id AND c.is_current = 1"
        f" WHERE {in_batch_content('d.raw_id')} ORDER BY d.event_time_ms, d.raw_id",
        (batch_id,),
    )
    return [RfObservation(**row) for row in rows]


def _load_breaks(database: Database, batch_id: str) -> list[TrackBreak]:
    """僅取錨點由本批次持有的軌跡中斷與跳變。

    任一端定位已被移出時須中止：內部連接會讓該筆默默消失，使既有事件無故失效。
    """
    columns = ", ".join(
        f"{alias}.{column} AS {prefix}_{column}"
        for alias, prefix in (("p", "before"), ("a", "after"))
        for column in _FIX_COLUMNS
    )
    rows = database.fetch_all(
        "SELECT c.correlation_id, e.is_gap, e.is_jump, e.elapsed_ms, e.distance_m,"
        f" e.implied_speed_kn, {columns}"
        " FROM correlations c"
        " LEFT JOIN ais_positions a ON a.raw_id = c.anchor_raw_id"
        " LEFT JOIN ais_positions p ON p.raw_id = c.matched_raw_id"
        " JOIN ais_enrichments e ON e.raw_id = c.anchor_raw_id"
        " WHERE c.kind = 'ais_track' AND c.is_current = 1 AND c.batch_id = ?"
        " ORDER BY a.event_time_ms, a.raw_id",
        (batch_id,),
    )
    if any(row["before_raw_id"] is None or row["after_raw_id"] is None for row in rows):
        raise StagePrerequisiteError(
            f"批次 {batch_id} 的軌跡關聯參照到已移出的 AIS 定位，"
            f"請先對批次 {batch_id} 重跑 enrich_correlate"
        )
    return [_track_break(row) for row in rows]


def _track_break(row: dict[str, Any]) -> TrackBreak:
    def fix(prefix: str) -> TrackFix:
        return TrackFix(**{column: row[f"{prefix}_{column}"] for column in _FIX_COLUMNS})

    return TrackBreak(
        correlation_id=row["correlation_id"],
        before=fix("before"),
        after=fix("after"),
        is_gap=bool(row["is_gap"]),
        is_jump=bool(row["is_jump"]),
        elapsed_ms=row["elapsed_ms"],
        distance_m=row["distance_m"],
        implied_speed_kn=row["implied_speed_kn"],
    )


def _load_tracks(database: Database, batch_id: str) -> dict[str, list[TrackFix]]:
    rows = database.fetch_all(
        f"SELECT {', '.join(_FIX_COLUMNS)} FROM ais_positions"
        f" WHERE {in_batch_content('raw_id')}",
        (batch_id,),
    )
    tracks: dict[str, list[TrackFix]] = {}
    for row in sorted(rows, key=lambda r: (r["event_time_ms"], r["raw_id"])):
        tracks.setdefault(row["mmsi"], []).append(TrackFix(**row))
    return tracks


def _load_episodes(database: Database, batch_id: str, silence_s: int) -> list[OwnedEpisode]:
    """重新分組並與現行站台關聯核對。

    關聯缺漏或過期（含升級後只重跑 serve 的資料庫）時須中止，否則既有事件會無故失效。
    """
    episodes = owned_episodes(load_heartbeats(database, batch_id), batch_id, silence_s)
    rows = database.fetch_all(
        "SELECT anchor_raw_id, matched_raw_id, candidate_count FROM correlations"
        " WHERE kind = 'station_heartbeat' AND is_current = 1 AND batch_id = ?",
        (batch_id,),
    )
    recorded = {
        (row["anchor_raw_id"], row["matched_raw_id"], row["candidate_count"]) for row in rows
    }
    expected = {
        (
            owned.anchor.raw_id,
            None if owned.matched is None else owned.matched.raw_id,
            len(owned.episode.abnormal),
        )
        for owned in episodes
    }
    if recorded != expected:
        raise StagePrerequisiteError(
            f"批次 {batch_id} 的站台關聯缺漏或已過期，請先對批次 {batch_id} 重跑 enrich_correlate"
        )
    return episodes


def _upsert_events(database: Database, batch_id: str, drafts: Sequence[EventDraft]) -> None:
    detected_at = now_text()
    database.execute_many(
        _UPSERT_EVENT,
        [_event_row(draft, batch_id, detected_at) for draft in drafts],
    )
    database.execute_many(
        "DELETE FROM event_correlations WHERE event_id = ?",
        [(draft.event_id,) for draft in drafts],
    )
    database.execute_many(
        "INSERT INTO event_correlations (event_id, correlation_id, role) VALUES (?, ?, ?)",
        [
            (draft.event_id, link.correlation_id, link.role)
            for draft in drafts
            for link in draft.links
        ],
    )


def _event_row(draft: EventDraft, batch_id: str, detected_at: str) -> tuple[object, ...]:
    row: dict[str, object] = {
        "event_id": draft.event_id,
        "batch_id": batch_id,
        "event_type": draft.event_type,
        "anchor_raw_id": draft.anchor_raw_id,
        "mmsi": draft.mmsi,
        "started_at": draft.started_at,
        "started_at_ms": draft.started_at_ms,
        "ended_at": draft.ended_at,
        "ended_at_ms": draft.ended_at_ms,
        "lat": draft.lat,
        "lon": draft.lon,
        "position_uncertainty_m": draft.position_uncertainty_m,
        "confidence": draft.confidence,
        "details_json": json.dumps(draft.details, sort_keys=True),
        "detected_at": detected_at,
        "is_current": 1,
        "station_id": draft.station_id,
    }
    return tuple(row[column] for column in _EVENT_COLUMNS)
