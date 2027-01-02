"""資料品質報告端點。"""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.pipeline.queries import StagePrerequisiteError, require_landed_batch
from api.pipeline.reconcile import DEFAULT_GROUND_TRUTH_DIR, GroundTruthError, build_report
from api.schemas.pipeline import BATCH_ID_PATTERN
from api.schemas.quality import QualityReport

router = APIRouter()


def get_ground_truth_dir() -> Path:
    """以相依項目提供，測試才能換成自己的對帳目錄。"""
    return DEFAULT_GROUND_TRUTH_DIR


@router.get(
    "/quality/report",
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
def quality_report(
    batch_id: Annotated[str, Query(pattern=BATCH_ID_PATTERN)],
    database: Annotated[Database, Depends(get_database, scope="function")],
    ground_truth_dir: Annotated[Path, Depends(get_ground_truth_dir)],
) -> QualityReport:
    # 另行檢查批次是否存在：直接攔截 LookupError 會把程式內的 KeyError 也誤報為 404
    try:
        require_landed_batch(database, batch_id)
    except LookupError as error:
        raise ApiError(404, "batch_not_found", str(error)) from None
    try:
        report = build_report(database, batch_id, ground_truth_dir)
    except StagePrerequisiteError as error:
        raise ApiError(409, "stage_prerequisite", str(error)) from None
    except GroundTruthError as error:
        raise ApiError(500, "ground_truth_invalid", f"對帳檔無法使用：{error}") from None
    return QualityReport.model_validate(report)
