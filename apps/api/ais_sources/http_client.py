"""共用可 mock 的 HTTP 傳輸層與 AIS 外部回應解析輔助函式。"""

from __future__ import annotations

import gzip
import io
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol, runtime_checkable

from api.ais_sources.models import AisBatch, AisBatchMetadata, ensure_utc

DEFAULT_USER_AGENT = "HarborSignalPlatform/1.0"
DEFAULT_TIMEOUT_S = 15.0
# 預設解壓縮上限 64 MiB，防止畸形或壓縮炸彈回應耗盡記憶體
MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
# 退避秒數上限 24 小時，避免極端 Retry-After 導致 timedelta 溢位
MAX_RETRY_AFTER_SEC = 86_400

_DECOMPRESS_CHUNK_BYTES = 64 * 1024
_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
_GZIP_CONTENT_ENCODINGS = frozenset({"gzip", "x-gzip"})

_MIN_LAT = -90.0
_MAX_LAT = 90.0
_MIN_LON = -180.0
_MAX_LON = 180.0


def utc_now(now: datetime | None) -> datetime:
    """統一將參考時間正規化為 UTC；未提供時取目前 UTC 時間。"""
    if now is None:
        return datetime.now(timezone.utc)
    return ensure_utc(now)


def parse_retry_after_sec(
    raw_value: str | None,
    *,
    now: datetime | None = None,
) -> int | None:
    """解析 HTTP Retry-After 標頭（整數秒或 HTTP-date）；負值歸零並限制上限，無效回傳 None。"""
    if raw_value is None:
        return None
    text = raw_value.strip()
    if not text:
        return None
    try:
        seconds = int(text)
    except ValueError:
        pass
    else:
        return min(MAX_RETRY_AFTER_SEC, max(0, seconds))

    try:
        target = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if target.tzinfo is None or target.utcoffset() is None:
        target = target.replace(tzinfo=timezone.utc)
    else:
        target = target.astimezone(timezone.utc)
    delta_s = (target - utc_now(now)).total_seconds()
    return min(MAX_RETRY_AFTER_SEC, max(0, math.ceil(delta_s)))


@dataclass(frozen=True)
class HttpRequest:
    """不可變的 HTTP 請求描述物件，便於單元測試以假傳輸層驗證標頭與內容。"""

    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S


@dataclass(frozen=True)
class HttpResponse:
    """不可變的 HTTP 回應物件，提供不分大小寫標頭查詢與 Retry-After 解析。"""

    status_code: int
    headers: dict[str, str]
    body: bytes

    def header(self, name: str) -> str | None:
        """不分大小寫查詢指定回應標頭值。"""
        target = name.lower()
        for key, value in self.headers.items():
            if key.lower() == target:
                return value
        return None

    def retry_after_sec(self, now: datetime | None = None) -> int | None:
        """解析回應中的 Retry-After 標頭秒數。"""
        return parse_retry_after_sec(self.header("Retry-After"), now=now)


@runtime_checkable
class HttpTransport(Protocol):
    """可替換的同步 HTTP 傳輸層協定（測試時不應發出真實網路請求）。"""

    def send(self, request: HttpRequest) -> HttpResponse: ...


def _is_gzip_encoded(headers: Mapping[str, str]) -> bool:
    """嚴格比對 Content-Encoding 逗號分隔詞元，避免子字串誤判非 gzip 編碼。"""
    for key, value in headers.items():
        if key.lower() != "content-encoding":
            continue
        for token in value.split(","):
            if token.strip().lower() in _GZIP_CONTENT_ENCODINGS:
                return True
    return False


def _decompress_gzip_bounded(body: bytes, max_bytes: int) -> bytes:
    """以串流分塊方式解壓 gzip，超過 max_bytes 即刻中止並拋出 ValueError。"""
    chunks: list[bytes] = []
    total_read = 0
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
        while True:
            remaining = max_bytes - total_read
            chunk = stream.read(min(_DECOMPRESS_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                raise ValueError(
                    f"decompressed gzip payload exceeds {max_bytes} bytes"
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _decompress_if_gzip(
    body: bytes,
    headers: Mapping[str, str],
    *,
    max_bytes: int,
) -> bytes:
    """urllib 不會自動解壓 gzip 回應，故依 Content-Encoding 詞元主動執行有上限解壓。"""
    if _is_gzip_encoded(headers) and body:
        return _decompress_gzip_bounded(body, max_bytes)
    return body


def _validate_http_url(url: str) -> None:
    """僅允許 http / https 協定，拒絕 file:// 等本機或非預期協定請求。"""
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in _ALLOWED_URL_SCHEMES:
        raise ValueError(f"unsupported URL scheme: {scheme!r}")


class UrllibHttpTransport:
    """以 Python 標準函式庫 urllib.request 實作的 HTTP 傳輸層。"""

    def __init__(
        self,
        *,
        max_decompressed_bytes: int = MAX_DECOMPRESSED_BYTES,
    ) -> None:
        if (
            isinstance(max_decompressed_bytes, bool)
            or not isinstance(max_decompressed_bytes, int)
            or max_decompressed_bytes <= 0
        ):
            raise ValueError("max_decompressed_bytes must be a positive integer")
        self._max_decompressed_bytes = max_decompressed_bytes

    def send(self, request: HttpRequest) -> HttpResponse:
        _validate_http_url(request.url)
        req = urllib.request.Request(
            url=request.url,
            data=request.body,
            headers=request.headers,
            method=request.method,
        )
        try:
            with urllib.request.urlopen(req, timeout=request.timeout_s) as resp:
                headers = dict(resp.headers.items())
                raw_body = resp.read()
                body = _decompress_if_gzip(
                    raw_body, headers, max_bytes=self._max_decompressed_bytes
                )
                return HttpResponse(
                    status_code=int(resp.status),
                    headers=headers,
                    body=body,
                )
        except urllib.error.HTTPError as exc:
            with exc:
                headers = dict(exc.headers.items()) if exc.headers is not None else {}
                raw_body = exc.read()
                try:
                    body = _decompress_if_gzip(
                        raw_body, headers, max_bytes=self._max_decompressed_bytes
                    )
                except ValueError:
                    # 錯誤回應解壓超限時捨棄本文，但保留狀態碼與 Retry-After 供上層退避
                    body = b""
                except (gzip.BadGzipFile, EOFError, OSError):
                    # 錯誤回應本文截斷或畸形時保留原始位元組，避免遺失 429/5xx 標頭
                    body = raw_body
                return HttpResponse(
                    status_code=int(exc.code),
                    headers=headers,
                    body=body,
                )


def parse_json_payload(body: bytes) -> object | None:
    """安全解碼 UTF-8 JSON 回應；格式錯誤時回傳 None 交由呼叫端處理。"""
    try:
        text = body.decode("utf-8")
        result: object = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return result


def parse_optional_float(value: object) -> float | None:
    """解析可選有限浮點數；拒絕布林值與 NaN/Inf，缺失或無效時回傳 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    if not math.isfinite(result):
        return None
    return result


def parse_optional_str(value: object) -> str | None:
    """解析可選非空字串並去除前後空白。"""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def parse_mmsi(value: object) -> str | None:
    """將整數或字串型別的 MMSI 正規化為非空字串，拒絕布林值。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return parse_optional_str(value)


def parse_ship_type(value: object) -> str | None:
    """將 AIS 船型代碼（整數）或文字正規化為字串；不推測未知代碼意義。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return parse_optional_str(value)


def parse_iso_utc(value: object) -> datetime | None:
    """解析含時區的 ISO 8601 時間字串並轉為 UTC；拒絕 naive 時間避免時區誤判。"""
    text = parse_optional_str(value)
    if text is None:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def parse_epoch_ms_utc(value: object) -> datetime | None:
    """將 Unix epoch 毫秒時間戳轉換為 UTC datetime；拒絕布林與溢位值。"""
    ms = parse_optional_float(value)
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def parse_geojson_point_coords(geometry: object) -> tuple[float, float] | None:
    """自 GeoJSON Point 物件擷取 (lat, lon)；GeoJSON 座標順序為 [lon, lat]。"""
    if not isinstance(geometry, dict):
        return None
    if geometry.get("type") != "Point":
        return None
    coords = geometry.get("coordinates")
    if not isinstance(coords, list) or len(coords) < 2:
        return None
    lon = parse_optional_float(coords[0])
    lat = parse_optional_float(coords[1])
    if lat is None or lon is None:
        return None
    if not (_MIN_LAT <= lat <= _MAX_LAT and _MIN_LON <= lon <= _MAX_LON):
        return None
    return lat, lon


def validate_lat_lon(lat: float | None, lon: float | None) -> tuple[float, float] | None:
    """確認經緯度皆存在且落於合法範圍。"""
    if lat is None or lon is None:
        return None
    if not (_MIN_LAT <= lat <= _MAX_LAT and _MIN_LON <= lon <= _MAX_LON):
        return None
    return lat, lon


def http_status_severity(status: int | None) -> tuple[int, int]:
    """多段查詢彙整狀態碼時的嚴重度排序：429 > 非 2xx > 2xx > None。"""
    if status is None:
        return (0, 0)
    if status == 429:
        return (3, status)
    if not (200 <= status < 300):
        return (2, status)
    return (1, status)


def join_attributions(values: Iterable[str]) -> str:
    """去重並以 ' | ' 串接歸屬聲明字串，保留各段原文不改寫。"""
    unique: list[str] = []
    for raw in values:
        cleaned = raw.strip()
        if cleaned and cleaned not in unique:
            unique.append(cleaned)
    return " | ".join(unique)


def empty_batch(
    *,
    http_status: int | None,
    attribution: str,
    retry_after_sec: int | None = None,
    truncated: bool = False,
) -> AisBatch:
    """建立空的標準化批次，保留狀態碼、退避秒數與歸屬聲明。"""
    return AisBatch(
        records=(),
        metadata=AisBatchMetadata(
            truncated=truncated,
            http_status=http_status,
            retry_after_sec=retry_after_sec,
            attribution=attribution,
        ),
    )


def validate_positive_timeout(timeout_s: float) -> float:
    """驗證 HTTP 逾時秒數為有限正數。"""
    timeout = parse_optional_float(timeout_s)
    if timeout is None or timeout <= 0.0:
        raise ValueError("timeout_s must be a positive finite number")
    return timeout


def validate_non_empty_str(value: str, field_name: str) -> str:
    """驗證設定字串非空白並回傳去除前後空白後的內容。"""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    return cleaned
