"""時間格式轉換。"""

from datetime import datetime, timedelta

from simulator import settings


def to_datetime(time_s: int) -> datetime:
    """將距期間起點的秒數轉為 UTC 時間。"""
    return settings.PERIOD_START + timedelta(seconds=time_s)


def format_utc(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def format_received(received_ms: int) -> str:
    moment = settings.PERIOD_START + timedelta(milliseconds=received_ms)
    return f"{moment.strftime('%Y-%m-%dT%H:%M:%S')}.{moment.microsecond // 1000:03d}Z"
