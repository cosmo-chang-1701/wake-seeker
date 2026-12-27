"""原始批次檔的讀取，以及各階段共用的資料型別。"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from api.pipeline.timeutil import is_platform_time

SOURCES = ("ais", "rf", "heartbeat")
_ENVELOPE_KEYS = {"source", "received_at", "payload"}


@dataclass(frozen=True)
class RawMessage:
    source: str
    received_at: str
    payload: str


@dataclass(frozen=True)
class RawBatch:
    batch_id: str
    content_sha256: str
    source_name: str
    messages: list[RawMessage]


@dataclass(frozen=True)
class StageCounts:
    input_count: int
    output_count: int
    new_count: int


def is_storable_text(value: str) -> bool:
    """PostgreSQL 的 TEXT 不接受 NUL，且兩種資料庫都無法寫入落單的 surrogate。"""
    if "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def read_batch_file(path: Path) -> RawBatch:
    return parse_batch(path.read_bytes(), path.name)


def parse_batch(content: bytes, source_name: str) -> RawBatch:
    """任一行信封不合法即整批失敗，確保寫入前就擋下。

    接受原始位元組而非文字：批次識別與對帳檔比對都以位元組的雜湊為準。
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"批次檔 {source_name} 不是 UTF-8 編碼：{error}") from error
    # 不用 splitlines：JSON 字串內可合法出現 U+2028 等字元
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    messages = [_parse_envelope(line, source_name, number) for number, line in enumerate(lines, 1)]
    digest = hashlib.sha256(content).hexdigest()
    return RawBatch(
        batch_id=f"batch-{digest[:16]}",
        content_sha256=digest,
        source_name=source_name,
        messages=messages,
    )


def _parse_envelope(line: str, source_name: str, number: int) -> RawMessage:
    location = f"批次檔 {source_name} 第 {number} 行"
    try:
        envelope = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{location}不是合法的 JSON：{error}") from error
    if not isinstance(envelope, dict) or set(envelope) != _ENVELOPE_KEYS:
        raise ValueError(f"{location}必須是恰好含 source、received_at、payload 的物件")
    source, received_at, payload = envelope["source"], envelope["received_at"], envelope["payload"]
    if source not in SOURCES:
        raise ValueError(f"{location}的 source 必須是 {'、'.join(SOURCES)} 之一")
    if not isinstance(received_at, str) or not is_platform_time(received_at):
        raise ValueError(f"{location}的 received_at 必須是 YYYY-MM-DDTHH:MM:SS.mmmZ")
    if not isinstance(payload, str) or not is_storable_text(payload):
        raise ValueError(f"{location}的 payload 必須是不含 NUL 或落單 surrogate 的字串")
    return RawMessage(source=source, received_at=received_at, payload=payload)
