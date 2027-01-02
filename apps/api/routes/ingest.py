"""原始訊息批次匯入端點。"""

import asyncio
import contextlib
import threading
from collections.abc import AsyncIterator
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request
from starlette.requests import ClientDisconnect

from api.db import Database
from api.dependencies import get_database, get_service_config
from api.errors import ApiError, error_responses
from api.pipeline.messages import is_storable_text, parse_batch
from api.pipeline.runner import PipelineBusyError, run_landing
from api.schemas.ingest import IngestResult
from api.service_config import ServiceConfig

router = APIRouter()

_MEDIA_TYPE = "application/x-ndjson"
_SOURCE_NAME_MAX_LENGTH = 200
# 上傳內容整個放在記憶體，每個行程同時只收一個批次，用量才不會隨並行數成長
_UPLOAD_SLOT = threading.Lock()


def _source_name(
    request: Request,
    source_name: Annotated[str, Query(max_length=_SOURCE_NAME_MAX_LENGTH)] = "api-upload",
) -> str:
    # 框架解碼查詢字串時會把不合法的位元組換成替代字元，需以原始字串嚴格解碼才擋得下
    try:
        values = parse_qs(
            request.scope["query_string"].decode("latin-1"),
            keep_blank_values=True,
            errors="surrogatepass",
        ).get("source_name", [])
    except UnicodeDecodeError:
        values = None
    if values is None or not all(is_storable_text(value) for value in values):
        raise ApiError(422, "invalid_request", "source_name 含有無法保存的字元")
    return source_name


async def _upload_content(
    request: Request, config: Annotated[ServiceConfig, Depends(get_service_config)]
) -> AsyncIterator[bytes]:
    """持有上傳名額直到端點處理完畢。"""
    # 限定媒體類型也使瀏覽器必須先送 preflight，其他網站因此無法對本機服務投遞批次
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != _MEDIA_TYPE:
        raise ApiError(415, "unsupported_media_type", f"Content-Type 必須是 {_MEDIA_TYPE}")
    limit = config.ingest.max_upload_bytes
    timeout_s = config.ingest.upload_timeout_s
    if _declared_length(request) > limit:
        raise _too_large(limit)
    if not _UPLOAD_SLOT.acquire(blocking=False):
        await _discard_body(request, limit, timeout_s)
        raise ApiError(409, "pipeline_busy", "另一個批次正在上傳中，請稍後再試")
    try:
        yield await _read_body(request, limit, timeout_s)
    finally:
        _UPLOAD_SLOT.release()


def _declared_length(request: Request) -> int:
    """Content-Length 宣告的大小；缺少或格式不合時回傳 0，由讀取時的累計檢查把關。"""
    value = request.headers.get("content-length", "")
    if not (value.isascii() and value.isdigit()):
        return 0
    try:
        return int(value)
    except ValueError:
        # 位數超過 Python 的整數轉換上限
        return 0


def _too_large(limit: int) -> ApiError:
    return ApiError(413, "payload_too_large", f"批次檔超過上限 {limit} 位元組")


async def _read_body(request: Request, limit: int, timeout_s: float) -> bytes:
    content = bytearray()
    try:
        async with asyncio.timeout(timeout_s):
            # 逐段讀取，超過上限即停止，避免先把過大的內容整個收進記憶體
            async for chunk in request.stream():
                content += chunk
                if len(content) > limit:
                    raise _too_large(limit)
    except TimeoutError:
        raise ApiError(408, "upload_timeout", "上傳逾時，請重新上傳") from None
    except ClientDisconnect:
        # 呼叫端已離線，回應送不出去；以預期錯誤結束，伺服器才不會記一份 traceback，
        # 收到一半的內容也不匯入
        raise ApiError(400, "upload_incomplete", "上傳中斷，批次未匯入") from None
    return bytes(content)


async def _discard_body(request: Request, limit: int, timeout_s: float) -> None:
    """讀掉遭拒的內容但不保留。

    反向代理還在傳送時就回應並關閉連線，呼叫端收到的會是 502 而非原本的錯誤。
    """
    received = 0
    # 呼叫端中途離線時沒有可讀的內容了，仍照常回報遭拒原因
    with contextlib.suppress(TimeoutError, ClientDisconnect):
        async with asyncio.timeout(timeout_s):
            async for chunk in request.stream():
                received += len(chunk)
                if received > limit:
                    return


# 一般的 def：解析與寫入皆為阻塞操作，需在執行緒池執行
@router.post(
    "/ingest/batch",
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "NDJSON 格式的原始訊息批次檔（每行一筆 JSON 物件）",
            "content": {
                _MEDIA_TYPE: {
                    "schema": {"type": "string", "format": "binary"},
                }
            },
        }
    },
    responses=error_responses(
        "host_not_allowed",
        "upload_incomplete",
        "upload_timeout",
        "pipeline_busy",
        "payload_too_large",
        "unsupported_media_type",
        "invalid_request",
        "invalid_batch",
        "internal_error",
        "database_unavailable",
    ),
)
def ingest_batch(
    source_name: Annotated[str, Depends(_source_name)],
    # scope="function"：回應送出前就釋放名額，呼叫端收到結果後可立即上傳下一批
    content: Annotated[bytes, Depends(_upload_content, scope="function")],
    database: Annotated[Database, Depends(get_database, scope="function")],
) -> IngestResult:
    try:
        batch = parse_batch(content, source_name)
    except ValueError as error:
        raise ApiError(422, "invalid_batch", str(error)) from None
    if not batch.messages:
        raise ApiError(422, "invalid_batch", "批次檔沒有任何訊息")
    # 整批寫入的語句可能超過一般請求的期限；鎖等待期限維持不變
    database.set_timeouts(statement_s=0)
    try:
        run = run_landing(database, batch)
    except PipelineBusyError as error:
        raise ApiError(409, "pipeline_busy", str(error)) from None
    counts = run.stages[0].counts
    return IngestResult(
        batch_id=batch.batch_id,
        content_sha256=batch.content_sha256,
        message_count=counts.input_count,
        new_count=counts.new_count,
        run_id=run.run_id,
    )
