"""時間字串與 epoch 毫秒的轉換；全程以整數運算避免浮點誤差。"""

import re
from datetime import UTC, datetime, timedelta

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECOND = timedelta(milliseconds=1)
MIN_EPOCH_MS = (datetime.min.replace(tzinfo=UTC) - _EPOCH) // _MILLISECOND
MAX_EPOCH_MS = (datetime.max.replace(tzinfo=UTC) - _EPOCH) // _MILLISECOND

# fromisoformat 接受任意分隔字元與無時區字串，故先限制外形
_ISO_WITH_ZONE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?"
    r"(Z|[+-][0-9]{2}(:?[0-9]{2})?)"
)
_CANONICAL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_PLATFORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")


def is_representable(epoch_ms: int) -> bool:
    return MIN_EPOCH_MS <= epoch_ms <= MAX_EPOCH_MS


def parse_iso_ms(text: str) -> int | None:
    if _ISO_WITH_ZONE.fullmatch(text) is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    epoch_ms = (moment - _EPOCH) // _MILLISECOND
    return epoch_ms if is_representable(epoch_ms) else None


def parse_timestamp_ms(value: object, milliseconds_threshold: int) -> int | None:
    """接受 ISO 8601 字串或整數 epoch（秒或毫秒）；無法解析回傳 None。"""
    if isinstance(value, str):
        return parse_iso_ms(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    epoch_ms = value if value >= milliseconds_threshold else value * 1000
    return epoch_ms if is_representable(epoch_ms) else None


def is_canonical_timestamp(value: object) -> bool:
    return isinstance(value, str) and _CANONICAL.fullmatch(value) is not None


def is_platform_time(text: str) -> bool:
    return _PLATFORM.fullmatch(text) is not None and parse_iso_ms(text) is not None


def format_ms(epoch_ms: int) -> str:
    moment = _EPOCH + timedelta(milliseconds=epoch_ms)
    # strftime 在部分平台不會為四位數以下的年份補零
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T"
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}."
        f"{moment.microsecond // 1000:03d}Z"
    )


def now_text() -> str:
    return format_ms((datetime.now(UTC) - _EPOCH) // _MILLISECOND)
