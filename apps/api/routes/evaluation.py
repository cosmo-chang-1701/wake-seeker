"""單一批次的事件偵測評估端點（合成資料）。"""

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.pipeline.queries import (
    StagePrerequisiteError,
    in_batch_content,
    require_landed_batch,
    require_stages_current,
    stale_rf_message,
    stale_rf_owner,
)
from api.pipeline.reconcile import find_ground_truth
from api.pipeline.station_episodes import station_owners
from api.routes.quality import get_ground_truth_dir
from api.schemas.evaluation import (
    EvaluationGroundTruth,
    EvaluationReport,
    EvaluationThresholds,
    EventScore,
)
from api.schemas.pipeline import BATCH_ID_PATTERN
from eval.config import EvalConfig, load_eval_config
from eval.metrics import EVENT_TYPES, Score, SeedResult
from eval.results import collect_result

router = APIRouter()

_STAGES = ("normalize", "dedupe_validate", "enrich_correlate", "serve")


@router.get(
    "/evaluation/report",
    responses=error_responses(
        "host_not_allowed",
        "batch_not_found",
        "stage_prerequisite",
        "invalid_request",
        "ground_truth_invalid",
        "internal_error",
        "database_unavailable",
    ),
)
def evaluation_report(
    batch_id: Annotated[str, Query(pattern=BATCH_ID_PATTERN)],
    database: Annotated[Database, Depends(get_database, scope="function")],
    ground_truth_dir: Annotated[Path, Depends(get_ground_truth_dir)],
) -> EvaluationReport:
    # 另行檢查批次是否存在：直接攔截 LookupError 會把程式內的 KeyError 也誤報為 404
    try:
        require_landed_batch(database, batch_id)
    except LookupError as error:
        raise ApiError(404, "batch_not_found", str(error)) from None
    config = load_eval_config()
    # 階段檢查與評分須看到同一份資料，避免評到重跑中的結果
    with database.snapshot():
        _require_processed(database, batch_id)
        _require_owners_processed(database, batch_id)
        _require_station_correlations(database, batch_id)
        _require_current_rf(database, batch_id)
        document, unreadable = find_ground_truth(
            ground_truth_dir, _content_sha256(database, batch_id)
        )
        if document is None:
            return _report(batch_id, config, None, unreadable)
        truth = _parse_ground_truth(document)
        result = collect_result(
            database,
            batch_id,
            truth.seed,
            truth.model_dump(exclude_unset=True),
            config.gap_min_iou,
        )
    return _report(batch_id, config, result, [])


def _require_processed(database: Database, batch_id: str) -> None:
    try:
        require_stages_current(database, batch_id, _STAGES)
    except StagePrerequisiteError:
        # 共用檢查的訊息以品質報告為對象，此處改用評估報告的說法
        message = f"批次 {batch_id} 的管線階段尚未全部成功或已過期，請重跑管線後再取得評估報告"
        raise ApiError(409, "stage_prerequisite", message) from None


def _require_current_rf(database: Database, batch_id: str) -> None:
    owner = stale_rf_owner(database, batch_id)
    if owner is not None:
        raise ApiError(409, "stage_prerequisite", stale_rf_message(owner))


def _require_owners_processed(database: Database, batch_id: str) -> None:
    """共用內容的事件只由持有批次寫入，持有批次未就緒時本批次會把這些事件誤算為漏報。"""
    rows = database.fetch_all(
        "SELECT DISTINCT batch_id FROM raw_messages"
        f" WHERE {in_batch_content('raw_id')} AND batch_id <> ? ORDER BY batch_id",
        (batch_id, batch_id),
    )
    for row in rows:
        owner = str(row["batch_id"])
        try:
            require_stages_current(database, owner, _STAGES)
        except StagePrerequisiteError:
            message = (
                f"批次 {owner} 持有本批次的部分內容，其管線階段尚未全部成功或已過期，"
                "請重跑該批次的管線後再取得評估報告"
            )
            raise ApiError(409, "stage_prerequisite", message) from None


def _require_station_correlations(database: Database, batch_id: str) -> None:
    """升級後未重跑的資料庫階段紀錄仍顯示成功，但沒有站台關聯與事件，照常評分會全數誤算為漏報。"""
    owner = next(
        (o.batch_id for o in station_owners(database, batch_id) if not o.correlated), None
    )
    if owner is not None:
        message = (
            f"批次 {owner} 持有的非 online 心跳缺少現行站台關聯，"
            f"請對批次 {owner} 依序執行 enrich_correlate 與 serve 後再取得評估報告"
        )
        raise ApiError(409, "stage_prerequisite", message)


def _content_sha256(database: Database, batch_id: str) -> str:
    rows = database.fetch_all(
        "SELECT content_sha256 FROM ingest_batches WHERE batch_id = ?", (batch_id,)
    )
    return str(rows[0]["content_sha256"])


def _parse_ground_truth(document: dict[str, Any]) -> EvaluationGroundTruth:
    try:
        return EvaluationGroundTruth.model_validate(document)
    except ValidationError as error:
        # 只回報欄位位置：錯誤內容可能回顯對帳檔的值
        fields = "、".join(
            ".".join(str(part) for part in item["loc"]) for item in error.errors()[:5]
        )
        raise ApiError(500, "ground_truth_invalid", f"對帳檔無法使用：{fields}") from None


def _report(
    batch_id: str, config: EvalConfig, result: SeedResult | None, unreadable: list[str]
) -> EvaluationReport:
    scores = (
        []
        if result is None
        else [
            _event_score(name, result.scores[name], config)
            for name in EVENT_TYPES
            if name in result.scores
        ]
    )
    return EvaluationReport(
        synthetic=True,
        batch_id=batch_id,
        status="no_ground_truth" if result is None else "available",
        seed=None if result is None else result.seed,
        thresholds=EvaluationThresholds(
            min_precision=config.min_precision,
            min_recall=config.min_recall,
            gap_min_iou=config.gap_min_iou,
        ),
        scores=scores,
        dark_targets_injected=None if result is None else result.dark_targets_injected,
        dark_targets_found=None if result is None else result.dark_targets_found,
        untraceable_events=None if result is None else result.untraceable_events,
        unreadable_files=unreadable,
    )


def _event_score(event_type: str, score: Score, config: EvalConfig) -> EventScore:
    precision, recall = score.precision, score.recall
    # 比值無法計算代表沒有可評估的對象，不可視為通過
    passed = (
        precision is not None
        and recall is not None
        and precision >= config.min_precision
        and recall >= config.min_recall
    )
    return EventScore.model_validate(
        {
            "event_type": event_type,
            "tp": score.tp,
            "fp": score.fp,
            "fn": score.fn,
            "precision": precision,
            "recall": recall,
            "passed": passed,
        }
    )
