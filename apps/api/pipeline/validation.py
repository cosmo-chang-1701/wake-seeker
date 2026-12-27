"""欄位驗證：列出一筆訊息所有適用的隔離原因。"""

import math
import re
from collections.abc import Callable
from typing import Any

from api.pipeline.config import PipelineConfig
from api.pipeline.messages import is_storable_text
from api.pipeline.timeutil import parse_timestamp_ms

Reason = tuple[str, str]
"""(隔離原因, 欄位名稱)；沒有單一欄位可指時欄位為空字串。"""

_Check = Callable[[object, PipelineConfig], str | None]

_STATUSES = ("online", "degraded", "offline")
_MMSI = re.compile(r"[0-9]{9}")
# BIGINT 可保存的上限
_BIGINT_MIN, _BIGINT_MAX = -(2**63), 2**63 - 1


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
        return None if minimum <= value <= _BIGINT_MAX else "out_of_range"

    return check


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
        "clock_offset_ms": _integer(_BIGINT_MIN),
        "buffered_records": _integer(0),
    },
}
_OPTIONAL_FIELDS = {"fingerprint_id"}


def find_reasons(
    source: str,
    fields: dict[str, Any],
    normalize_error: str | None,
    config: PipelineConfig,
) -> list[Reason]:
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
    return reasons
