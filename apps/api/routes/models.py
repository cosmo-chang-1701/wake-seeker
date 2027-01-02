"""模型版本與推論統計端點。"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from api.db import Database
from api.dependencies import get_database, get_pipeline_config
from api.errors import error_responses
from api.pipeline.classifier import Classifier, RuleBaselineClassifier
from api.pipeline.config import PipelineConfig
from api.schemas.models import LabelCounts, ModelItem, ModelList

router = APIRouter()

# 次數、耗時與時間涵蓋每一次推論；標籤分布只取各偵測最新一次，重跑才不會重複計入
_MODEL_STATS = (
    "SELECT model_name, model_version, feature_version, COUNT(*) AS inference_count,"
    " COUNT(CASE WHEN recency = 1 THEN 1 END) AS detection_count,"
    " COUNT(CASE WHEN recency = 1 AND label = 'known_vessel' THEN 1 END) AS known_vessel,"
    " COUNT(CASE WHEN recency = 1 AND label = 'unknown_target' THEN 1 END) AS unknown_target,"
    " COUNT(CASE WHEN recency = 1 AND label = 'noise' THEN 1 END) AS noise,"
    " AVG(duration_ms) AS avg_duration_ms, MAX(duration_ms) AS max_duration_ms,"
    " MIN(inferred_at) AS first_inferred_at, MAX(inferred_at) AS last_inferred_at"
    " FROM (SELECT model_name, model_version, feature_version, label, duration_ms,"
    " inferred_at, ROW_NUMBER() OVER ("
    "PARTITION BY raw_id, model_name, model_version, feature_version"
    " ORDER BY inference_seq DESC) AS recency"
    " FROM inference_records) ranked"
    " GROUP BY model_name, model_version, feature_version"
)

_ModelKey = tuple[str, str, str]


@router.get(
    "/models",
    responses=error_responses("host_not_allowed", "internal_error", "database_unavailable"),
)
def list_models(
    database: Annotated[Database, Depends(get_database, scope="function")],
    config: Annotated[PipelineConfig, Depends(get_pipeline_config)],
) -> ModelList:
    active = RuleBaselineClassifier(config.classifier)
    stats = {_row_key(row): row for row in database.fetch_all(_MODEL_STATS)}
    active_key = _model_key(active)
    # 使用中的模型固定排第一，即使尚無推論紀錄也要列出
    keys = [active_key, *sorted(key for key in stats if key != active_key)]
    items = [_model_item(key, stats.get(key), key == active_key) for key in keys]
    return ModelList(items=items, total=len(items))


def _model_key(model: Classifier) -> _ModelKey:
    return (model.name, model.version, model.feature_version)


def _row_key(row: dict[str, Any]) -> _ModelKey:
    return (row["model_name"], row["model_version"], row["feature_version"])


def _model_item(key: _ModelKey, row: dict[str, Any] | None, is_active: bool) -> ModelItem:
    name, version, feature_version = key
    values = row or {}
    return ModelItem(
        model_name=name,
        model_version=version,
        feature_version=feature_version,
        is_active=is_active,
        inference_count=values.get("inference_count", 0),
        detection_count=values.get("detection_count", 0),
        label_counts=LabelCounts(
            known_vessel=values.get("known_vessel", 0),
            unknown_target=values.get("unknown_target", 0),
            noise=values.get("noise", 0),
        ),
        avg_duration_ms=values.get("avg_duration_ms"),
        max_duration_ms=values.get("max_duration_ms"),
        first_inferred_at=values.get("first_inferred_at"),
        last_inferred_at=values.get("last_inferred_at"),
    )
