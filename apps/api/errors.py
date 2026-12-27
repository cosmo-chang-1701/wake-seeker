"""統一錯誤格式：所有錯誤皆回應 {"error": {"code": ..., "message": ...}}。"""

from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.db import is_sqlite_busy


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
    app.add_exception_handler(ApiError, _handle_api_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    # 註冊 Starlette 基底類別，路由層自行拋出的 404／405 才會一併套用
    app.add_exception_handler(StarletteHTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)


def _error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorBody(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status_code, headers=headers)


async def _handle_api_error(request: Request, error: ApiError) -> JSONResponse:
    return _error_response(error.status_code, error.code, error.message)


async def _handle_validation_error(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    # 只取欄位位置；pydantic 的 msg 與 input 可能回顯使用者送入的內容
    fields = dict.fromkeys(".".join(str(part) for part in item["loc"]) for item in error.errors())
    return _error_response(422, "invalid_request", f"請求參數不符規定：{'、'.join(fields)}")


async def _handle_http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_ERRORS.get(error.status_code, ("http_error", "請求無法處理"))
    # 保留 headers，例如 405 的 Allow
    return _error_response(error.status_code, code, message, error.headers)


async def _handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    if is_sqlite_busy(error):
        return _error_response(503, "database_unavailable", "資料庫忙碌中，請稍後再試")
    # 例外內容可能含連線資訊；回應只給通用訊息，細節由伺服器重新拋出後記入日誌
    return _error_response(500, "internal_error", "伺服器發生未預期的錯誤")
