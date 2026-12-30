"""統一錯誤格式：所有錯誤皆回應 {"error": {"code": ..., "message": ...}}。"""

import logging
from collections.abc import Mapping, Sequence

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
    return f"{type(cause).__name__}: {redact_connection_secrets(str(cause))}"


def _single_line(text: str, max_chars: int) -> str:
    # 路徑與例外訊息可能含換行或終端機控制碼，不跳脫即可偽造日誌行
    escaped = "".join(
        char if char.isprintable() else repr(char)[1:-1] for char in text[:max_chars]
    )
    return escaped[:max_chars]
