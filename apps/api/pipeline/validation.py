"""欄位驗證：列出一筆訊息所有適用的隔離原因。"""

import math
import re
from collections.abc import Callable
from typing import Any

from api.pipeline.config import BIGINT_MAX, PipelineConfig
from api.pipeline.messages import is_storable_text
from api.pipeline.timeutil import parse_iso_ms, parse_timestamp_ms

Reason = tuple[str, str]
"""(隔離原因, 欄位名稱)；沒有單一欄位可指時欄位為空字串。"""

_Check = Callable[[object, PipelineConfig], str | None]

_STATUSES = ("online", "degraded", "offline")
_MMSI = re.compile(r"[0-9]{9}")


def as_finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _number(accepts: Callable[[float, PipelineConfig], bool]) -> _Check:
    def check(value: object, config: PipelineConfig) -> str | None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            return "invalid_value"
        number = as_finite_float(value)
        return None if number is not None and accepts(number, config) else "out_of_range"

    return check


def _integer(minimum: int) -> _Check:
    def check(value: object, config: PipelineConfig) -> str | None:
        if isinstance(value, bool) or not isinstance(value, int):
            return "invalid_value"
        return None if minimum <= value <= BIGINT_MAX else "out_of_range"

    return check


def _clock_offset(value: object, config: PipelineConfig) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return "invalid_value"
    return None if abs(value) <= config.clock_offset_max_ms else "out_of_range"


def _text(value: object, config: PipelineConfig) -> str | None:
    return "invalid_value" if value == "" else _optional_text(value, config)


def _optional_text(value: object, config: PipelineConfig) -> str | None:
    if not isinstance(value, str) or not is_storable_text(value):
        return "invalid_value"
    # 過長的值會超出索引上限，使整批寫入失敗
    return "too_long" if len(value) > config.text_max_length else None


def _mmsi(value: object, config: PipelineConfig) -> str | None:
    ok = isinstance(value, str) and _MMSI.fullmatch(value) is not None
    return None if ok else "invalid_value"


def _status(value: object, config: PipelineConfig) -> str | None:
    return None if value in _STATUSES else "invalid_value"


def _timestamp(value: object, config: PipelineConfig) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return "invalid_value"
    parsed = parse_timestamp_ms(value, config.epoch_milliseconds_threshold)
    return "invalid_timestamp" if parsed is None else None


_LATITUDE = _number(lambda v, c: c.latitude_min <= v <= c.latitude_max)
_LONGITUDE = _number(lambda v, c: c.longitude_min <= v <= c.longitude_max)

# 鍵為統一後的欄位名稱
_CHECKS: dict[str, dict[str, _Check]] = {
    "ais": {
        "mmsi": _mmsi,
        "timestamp": _timestamp,
        "lat": _LATITUDE,
        "lon": _LONGITUDE,
        "sog": _number(lambda v, c: c.sog_min <= v <= c.sog_max),
        "cog": _number(lambda v, c: c.cog_min <= v < c.cog_max_exclusive),
        "ship_type": _text,
        "station_id": _text,
    },
    "rf": {
        "detection_id": _text,
        "timestamp": _timestamp,
        "station_id": _text,
        "freq_mhz": _number(lambda v, c: c.freq_mhz_min_exclusive < v <= c.freq_mhz_max),
        "signal_strength_dbm": _number(
            lambda v, c: c.signal_strength_dbm_min <= v <= c.signal_strength_dbm_max
        ),
        "lat": _LATITUDE,
        "lon": _LONGITUDE,
        "position_uncertainty_m": _number(
            lambda v, c: c.position_uncertainty_m_min_exclusive
            < v
            <= c.position_uncertainty_m_max
        ),
        "fingerprint_id": _optional_text,
    },
    "heartbeat": {
        "station_id": _text,
        "timestamp": _timestamp,
        "status": _status,
        "clock_offset_ms": _clock_offset,
        "buffered_records": _integer(0),
    },
}
_OPTIONAL_FIELDS = {"fingerprint_id"}


def _heartbeat_lag_ms(
    fields: dict[str, Any], received_at: str, config: PipelineConfig
) -> int | None:
    """心跳以自身回報的偏移校正後，接收時間減事件時間的毫秒數。

    不用正規化資料列的 arrival_lag_ms：未通過驗證的心跳不套用自身偏移，
    若據該值判定，正規化與驗證兩階段會對同一筆心跳得出相反結論。
    """
    received_ms = parse_iso_ms(received_at)
    reported_ms = parse_timestamp_ms(fields.get("timestamp"), config.epoch_milliseconds_threshold)
    if received_ms is None or reported_ms is None:
        return None
    offset = fields.get("clock_offset_ms")
    # 不合格的偏移量不可信，未來判定視同未回報偏移
    # isinstance 僅供型別收窄：_clock_offset 接受的值必定是整數
    if not isinstance(offset, int) or _clock_offset(offset, config) is not None:
        offset = 0
    return received_ms - (reported_ms - offset)


def find_reasons(
    source: str,
    fields: dict[str, Any],
    normalize_error: str | None,
    config: PipelineConfig,
    *,
    received_at: str,
    arrival_lag_ms: int | None,
) -> list[Reason]:
    """arrival_lag_ms 為時鐘校正後的到達延遲；心跳改由自身欄位推算，不讀此值。"""
    if normalize_error is not None:
        return [(normalize_error, "")]
    reasons: list[Reason] = []
    for name, check in _CHECKS[source].items():
        value = fields.get(name)
        if value is None:
            if name not in _OPTIONAL_FIELDS:
                reasons.append(("missing_value", name))
            continue
        reason = check(value, config)
        if reason is not None:
            reasons.append((reason, name))
    if source == "heartbeat":
        arrival_lag_ms = _heartbeat_lag_ms(fields, received_at, config)
    # 以接收時間而非系統時鐘為基準，重跑結果才可重現
    if arrival_lag_ms is not None and arrival_lag_ms < -config.future_tolerance_s * 1000:
        reasons.append(("future_timestamp", "timestamp"))
    return reasons
