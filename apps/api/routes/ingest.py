"""原始訊息批次匯入端點。"""

from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request

from api.db import Database
from api.dependencies import get_database, get_service_config
from api.errors import ApiError
from api.pipeline.messages import is_storable_text, parse_batch
from api.pipeline.runner import PipelineBusyError, run_landing
from api.schemas.ingest import IngestResult
from api.service_config import ServiceConfig

router = APIRouter()

_MEDIA_TYPE = "application/x-ndjson"
_SOURCE_NAME_MAX_LENGTH = 200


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
) -> bytes:
    # 限定媒體類型也使瀏覽器必須先送 preflight，其他網站因此無法對本機服務投遞批次
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != _MEDIA_TYPE:
        raise ApiError(415, "unsupported_media_type", f"Content-Type 必須是 {_MEDIA_TYPE}")
    limit = config.ingest.max_upload_bytes
    content = bytearray()
    # 逐段讀取，超過上限即停止，避免先把過大的內容整個收進記憶體
    async for chunk in request.stream():
        content += chunk
        if len(content) > limit:
            raise ApiError(413, "payload_too_large", f"批次檔超過上限 {limit} 位元組")
    return bytes(content)


# 一般的 def：解析與寫入皆為阻塞操作，需在執行緒池執行
@router.post("/ingest/batch")
def ingest_batch(
    source_name: Annotated[str, Depends(_source_name)],
    content: Annotated[bytes, Depends(_upload_content)],
    database: Annotated[Database, Depends(get_database)],
) -> IngestResult:
    try:
        batch = parse_batch(content, source_name)
    except ValueError as error:
        raise ApiError(422, "invalid_batch", str(error)) from None
    if not batch.messages:
        raise ApiError(422, "invalid_batch", "批次檔沒有任何訊息")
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
