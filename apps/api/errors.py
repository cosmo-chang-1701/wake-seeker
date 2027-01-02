"""統一錯誤格式：所有錯誤皆回應 {"error": {"code": ..., "message": ...}}。"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.db import is_database_busy, redact_connection_secrets

_logger = logging.getLogger(__name__)
# 日誌中呼叫端可控部分的長度上限；經驗值
_LOG_TARGET_MAX_CHARS = 200
_LOG_CAUSE_MAX_CHARS = 500
# 這些代碼的原因已在拋出處連同 traceback 記錄
_ALREADY_LOGGED_CODES = frozenset({"pipeline_failed"})


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorBody(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    """端點要回報給呼叫端的預期錯誤；message 會原樣送出，不得含機密。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ErrorSpec:
    # status_code 為 None 代表沒有固定狀態碼（如框架例外的備援代碼 http_error）
    status_code: int | None
    description: str


# 所有非測試程式碼會回傳的錯誤代碼對照表，供 OpenAPI 回應定義與測試對帳共用
ERROR_CATALOG: dict[str, ErrorSpec] = {
    "host_not_allowed": ErrorSpec(400, "不允許以此主機名稱存取本服務"),
    "upload_incomplete": ErrorSpec(400, "上傳中斷，批次未匯入"),
    "permission_denied": ErrorSpec(403, "權限不足，無法執行此工作流操作"),
    "batch_not_found": ErrorSpec(404, "找不到指定的批次"),
    "event_not_found": ErrorSpec(404, "找不到指定的事件"),
    "disposition_not_found": ErrorSpec(404, "找不到指定的處置紀錄"),
    "vessel_not_found": ErrorSpec(404, "找不到此船舶的定位資料"),
    "track_not_found": ErrorSpec(404, "找不到指定的航跡"),
    "association_not_found": ErrorSpec(404, "找不到指定的身分關聯建議"),
    "lineage_event_not_found": ErrorSpec(404, "找不到指定的系譜事件"),
    "workflow_not_found": ErrorSpec(404, "找不到指定的工作流案件、計畫或任務"),
    "not_found": ErrorSpec(404, "找不到指定的路徑或資源"),
    "method_not_allowed": ErrorSpec(405, "此路徑不支援所用的 HTTP 方法"),
    "upload_timeout": ErrorSpec(408, "上傳逾時，請重新上傳"),
    "pipeline_busy": ErrorSpec(409, "另一個批次或管線作業正在執行中，請稍後再試"),
    "stage_prerequisite": ErrorSpec(409, "管線階段前置條件尚未滿足或結果已過期"),
    "event_not_current": ErrorSpec(409, "此事件已不是現行事件，無法處置"),
    "event_status_conflict": ErrorSpec(409, "事件狀態已被更新，請重新整理後再處置"),
    "ontology_conflict": ErrorSpec(409, "本體層操作與現行狀態衝突"),
    "invalid_track_transition": ErrorSpec(409, "不允許的航跡狀態轉移"),
    "workflow_conflict": ErrorSpec(409, "工作流狀態或決策已被更新，請重新整理後再試"),
    "invalid_workflow_transition": ErrorSpec(409, "不允許的工作流狀態轉移"),
    "payload_too_large": ErrorSpec(413, "批次檔超過大小上限"),
    "unsupported_media_type": ErrorSpec(415, "Content-Type 必須是 application/x-ndjson"),
    "invalid_request": ErrorSpec(422, "請求參數不符規定"),
    "invalid_batch": ErrorSpec(422, "批次檔格式不符規定或沒有任何訊息"),
    "ground_truth_invalid": ErrorSpec(500, "對帳檔無法使用"),
    "pipeline_failed": ErrorSpec(500, "管線執行失敗，詳情請查看管線執行紀錄"),
    "internal_error": ErrorSpec(500, "伺服器發生未預期的錯誤"),
    "database_unavailable": ErrorSpec(503, "目前無法連線資料庫或資料庫忙碌中，請稍後再試"),
    "http_error": ErrorSpec(None, "其他 HTTP 錯誤（狀態碼沿用框架例外）"),
}


def error_responses(*codes: str) -> dict[int | str, dict[str, Any]]:
    """將錯誤代碼依 HTTP 狀態碼分組，產生附有 ErrorBody 與範例的 FastAPI responses。"""
    grouped: dict[int, list[str]] = {}
    for code in dict.fromkeys(codes):
        spec = ERROR_CATALOG[code]
        if spec.status_code is None:
            raise ValueError(f"錯誤代碼 {code} 沒有固定狀態碼，無法列於 OpenAPI 回應")
        grouped.setdefault(spec.status_code, []).append(code)
    return {
        status_code: {
            "model": ErrorBody,
            "description": "；".join(ERROR_CATALOG[code].description for code in status_codes),
            "content": {
                "application/json": {
                    "examples": {
                        code: {
                            "summary": ERROR_CATALOG[code].description,
                            "value": {
                                "error": {
                                    "code": code,
                                    "message": ERROR_CATALOG[code].description,
                                }
                            },
                        }
                        for code in status_codes
                    }
                }
            },
        }
        for status_code, status_codes in sorted(grouped.items())
    }


_HTTP_ERRORS: dict[int, tuple[str, str]] = {
    404: ("not_found", "找不到指定的路徑或資源"),
    405: ("method_not_allowed", "此路徑不支援所用的 HTTP 方法"),
}


def register_error_handlers(app: FastAPI) -> None:
    # add_exception_handler 只接受參數型別為 Exception 的處理函式，故用裝飾器形式；
    # 例外與處理函式的配對不受型別檢查
    app.exception_handler(ApiError)(_handle_api_error)
    app.exception_handler(RequestValidationError)(_handle_validation_error)
    # 註冊 Starlette 基底類別，路由層自行拋出的 404／405 才會一併套用
    app.exception_handler(StarletteHTTPException)(_handle_http_error)
    app.exception_handler(Exception)(_handle_unexpected_error)


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorBody(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status_code, headers=headers)


async def _handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    if error.status_code >= 500 and error.code not in _ALREADY_LOGGED_CODES:
        _log_server_error(request, error)
    return error_response(error.status_code, error.code, error.message)


async def _handle_validation_error(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    # 只取欄位位置；pydantic 的 msg 與 input 可能回顯使用者送入的內容
    fields = dict.fromkeys(
        # 多餘欄位的最後一段是呼叫端自訂的鍵名，只指出所在位置
        f"{_location(item['loc'][:-1])}（含有未定義的欄位）"
        if item["type"] == "extra_forbidden"
        else _location(item["loc"])
        for item in error.errors()
    )
    return error_response(422, "invalid_request", f"請求參數不符規定：{'、'.join(fields)}")


async def _handle_http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_ERRORS.get(error.status_code, ("http_error", "請求無法處理"))
    # 保留 headers，例如 405 的 Allow
    return error_response(error.status_code, code, message, error.headers)


async def _handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    if is_database_busy(error):
        return error_response(503, "database_unavailable", "資料庫忙碌中，請稍後再試")
    # 例外內容可能含連線資訊；回應只給通用訊息，細節由伺服器重新拋出後記入日誌
    return error_response(500, "internal_error", "伺服器發生未預期的錯誤")


def _location(parts: Sequence[object]) -> str:
    return ".".join(str(part) for part in parts)


def _log_server_error(request: Request, error: ApiError) -> None:
    """回應只給通用訊息，底層原因須留在伺服器端供追查。"""
    # raise ... from None 只清掉 __cause__，原始例外仍在 __context__
    cause = error.__cause__ or error.__context__
    _logger.error(
        "%s %s %s",
        # url.path 會默默刪掉換行與定位字元，需記錄路由實際收到的路徑
        _single_line(f"{request.method} {request.scope['path']}", _LOG_TARGET_MAX_CHARS),
        error.code,
        _single_line(_describe_cause(cause), _LOG_CAUSE_MAX_CHARS),
    )


def _describe_cause(cause: BaseException | None) -> str:
    if cause is None:
        return "沒有底層例外"
    if isinstance(cause, ValidationError):
        # pydantic 的訊息會帶出輸入值，只記欄位位置
        locations = "、".join(_location(item["loc"]) for item in cause.errors())
        return f"{type(cause).__name__}: {locations}"
    if isinstance(cause, psycopg.ProgrammingError) and cause.sqlstate is None:
        # 網址解析失敗時 psycopg 的訊息可能回顯未通過編碼檢查的密碼片段，
        # redact_connection_secrets 無法解析該網址而漏遮蔽，故不記錄訊息本文
        return f"{type(cause).__name__}（訊息已省略，避免洩漏連線資訊）"
    return f"{type(cause).__name__}: {redact_connection_secrets(str(cause))}"


def _single_line(text: str, max_chars: int) -> str:
    # 路徑與例外訊息可能含換行或終端機控制碼，不跳脫即可偽造日誌行
    escaped = "".join(
        char if char.isprintable() else repr(char)[1:-1] for char in text[:max_chars]
    )
    return escaped[:max_chars]
