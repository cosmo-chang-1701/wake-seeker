"""M6 融合特徵、推論稽核、預測與異常資料表存取（雙重方言 SQLite + PostgreSQL）。"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any

from api.db import Database
from api.fusion.anomalies import AnomalyCandidate
from api.fusion.features import FeatureRecord, serialize_features
from api.fusion.prediction import PredictionPoint, TrackFixInput
from api.fusion.risk import RiskAssessment
from api.pipeline.timeutil import now_text


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def save_feature_record(
    database: Database,
    record: FeatureRecord,
    *,
    feature_record_id: str | None = None,
    created_at: str | None = None,
) -> str:
    record_id = feature_record_id or _new_id("ftr")
    timestamp = created_at or now_text()
    database.execute(
        "INSERT INTO fusion_feature_records ("
        " feature_record_id, track_id, mmsi, feature_version, mode, data_mode,"
        " rf_available, rf_missing, source, station, position_at, age_s,"
        " features_json, created_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            record_id,
            record.track_id,
            record.mmsi,
            record.feature_version,
            record.mode,
            record.data_mode,
            1 if record.rf_available else 0,
            record.rf_missing,
            record.source,
            record.station,
            record.position_at,
            record.age_s,
            serialize_features(record.features),
            timestamp,
        ),
    )
    return record_id


def save_inference_record(
    database: Database,
    assessment: RiskAssessment,
    *,
    inference_id: str | None = None,
    inferred_at: str | None = None,
) -> str:
    """以純 INSERT 寫入不可變之推論稽核紀錄（fusion_inference_records 為 append-only）。"""
    record_id = inference_id or _new_id("inf")
    timestamp = inferred_at or now_text()
    explanation_payload = {
        "disclaimer": assessment.disclaimer,
        "contributing_factors": [
            {
                "factor": item.factor,
                "value": item.value,
                "weight": item.weight,
                "contribution": item.contribution,
                "note": item.note,
            }
            for item in assessment.contributing_factors
        ],
    }
    explanation_json = json.dumps(
        explanation_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    database.execute(
        "INSERT INTO fusion_inference_records ("
        " inference_id, model_name, model_version, feature_version, mode, data_mode,"
        " rf_available, source, station, position_at, age_s, input_hash,"
        " risk_score, risk_level, threshold_used, confidence,"
        " performance_claim_allowed, explanation_json, inferred_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            record_id,
            assessment.model_name,
            assessment.model_version,
            assessment.feature_version,
            assessment.mode,
            assessment.data_mode,
            1 if assessment.rf_available else 0,
            assessment.source,
            assessment.station,
            assessment.position_at,
            assessment.age_s,
            assessment.input_hash,
            assessment.risk_score,
            assessment.risk_level,
            assessment.threshold_used,
            assessment.confidence,
            1 if assessment.performance_claim_allowed else 0,
            explanation_json,
            timestamp,
        ),
    )
    return record_id


def list_inference_records(
    database: Database,
    *,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    total_row = database.fetch_all("SELECT COUNT(*) AS cnt FROM fusion_inference_records")[0]
    total = int(total_row["cnt"])
    rows = database.fetch_all(
        "SELECT inference_id, model_name, model_version, feature_version, mode, data_mode,"
        " rf_available, source, station, position_at, age_s, input_hash,"
        " risk_score, risk_level, threshold_used, confidence,"
        " performance_claim_allowed, explanation_json, inferred_at"
        " FROM fusion_inference_records"
        " ORDER BY inferred_at DESC, inference_id DESC"
        " LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return rows, total


def save_prediction_points(
    database: Database,
    fix: TrackFixInput,
    points: Sequence[PredictionPoint],
    *,
    is_coasting: bool = False,
    created_at: str | None = None,
) -> list[str]:
    timestamp = created_at or now_text()
    ids: list[str] = []
    for point in points:
        prediction_id = _new_id("prd")
        database.execute(
            "INSERT INTO fusion_predictions ("
            " prediction_id, track_id, mmsi, horizon_s, predicted_lat, predicted_lon,"
            " semi_major_m, semi_minor_m, bearing_deg, is_coasting,"
            " source, station, position_at, age_s, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                prediction_id,
                fix.track_id,
                fix.mmsi,
                point.horizon_s,
                point.predicted_lat,
                point.predicted_lon,
                point.semi_major_m,
                point.semi_minor_m,
                point.bearing_deg,
                1 if is_coasting else 0,
                fix.source,
                fix.station,
                fix.position_at,
                fix.age_s,
                timestamp,
            ),
        )
        ids.append(prediction_id)
    return ids


def save_anomalies(
    database: Database,
    anomalies: Sequence[AnomalyCandidate],
    *,
    created_at: str | None = None,
) -> list[str]:
    timestamp = created_at or now_text()
    ids: list[str] = []
    for anomaly in anomalies:
        details_json = json.dumps(
            {"summary": anomaly.summary},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        database.execute(
            "INSERT INTO fusion_anomalies ("
            " anomaly_id, anomaly_type, mmsi, secondary_mmsi, started_at, ended_at,"
            " lat, lon, score, details_json, source, station, position_at, age_s,"
            " data_mode, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                anomaly.anomaly_id,
                anomaly.anomaly_type,
                anomaly.mmsi,
                anomaly.secondary_mmsi,
                anomaly.started_at,
                anomaly.ended_at,
                anomaly.lat,
                anomaly.lon,
                anomaly.score,
                details_json,
                anomaly.source,
                anomaly.station,
                anomaly.position_at,
                anomaly.age_s,
                anomaly.data_mode,
                timestamp,
            ),
        )
        ids.append(anomaly.anomaly_id)
    return ids
