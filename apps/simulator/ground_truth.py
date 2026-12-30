"""由注入標籤建立對帳檔；刻意不從輸出內容反推異常。"""

import hashlib
from typing import Any

from simulator import settings
from simulator.messages import Message
from simulator.scenario import Scenario
from simulator.timefmt import format_utc, to_datetime

SOURCES = ("ais", "rf", "heartbeat")
LABELS = ("late_arrival", "missing_value", "time_corrected", "format_normalized")


def content_hash(payload_text: str) -> str:
    return hashlib.sha256(payload_text.encode("utf-8")).hexdigest()


def _has_label(message: Message, label: str) -> bool:
    return message.late if label == "late_arrival" else getattr(message, label)


def _source_members(messages: list[Message]) -> dict[str, Any]:
    hashes: dict[str, list[str]] = {label: [] for label in LABELS}
    duplicate: dict[str, int] = {}
    for message in messages:
        digest = content_hash(message.text)
        for label in LABELS:
            if _has_label(message, label):
                hashes[label].append(digest)
        if message.copy_delays_ms:
            duplicate[digest] = len(message.copy_delays_ms)
    members: dict[str, Any] = {label: sorted(values) for label, values in hashes.items()}
    # 缺值是唯一會被驗證拒絕的注入
    members["quarantined"] = list(members["missing_value"])
    members["duplicate"] = duplicate
    return members


def _source_counts(messages: list[Message], members: dict[str, Any]) -> dict[str, int]:
    unique = len({content_hash(m.text) for m in messages})
    # 兩則不同訊息內容相同會使計數與標籤失準，寧可中止
    if unique != len(messages):
        raise RuntimeError("出現內容完全相同的兩則訊息，無法建立對帳檔")
    duplicate = sum(members["duplicate"].values())
    counts = {"received": unique + duplicate, "unique": unique, "duplicate": duplicate}
    for label in (*LABELS, "quarantined"):
        counts[label] = len(members[label])
    return counts


def _true_time(time_s: int) -> str:
    return format_utc(to_datetime(time_s))


def _injections(scenario: Scenario) -> dict[str, Any]:
    detections = sorted(
        (m for m in scenario.messages if m.source == "rf"),
        key=lambda m: str(m.payload["event_id"]),
    )
    ais_gap = [
        {
            "mmsi": gap.mmsi,
            "last_ais_before": _true_time(gap.last_ais_s),
            "first_ais_after": _true_time(gap.first_ais_s),
            "rf_event_ids": [
                m.payload["event_id"]
                for m in detections
                if m.emitter == gap.mmsi and gap.last_ais_s < m.true_s < gap.first_ais_s
            ],
        }
        for gap in sorted(scenario.gaps, key=lambda g: g.mmsi)
    ]
    dark_target = [
        {
            "target_id": target_id,
            "placement": placement,
            "rf_event_ids": [
                m.payload["event_id"] for m in detections if m.emitter == target_id
            ],
        }
        for target_id, placement in (
            (f"DT-{number:02d}", placement)
            for number, placement in enumerate(settings.DARK_PLACEMENTS, start=1)
        )
    ]
    jumps = [
        {
            "mmsi": jump.mmsi,
            "event_time": _true_time(jump.time_s),
            "content_hash": content_hash(message.text),
        }
        for jump, message in sorted(scenario.jumps, key=lambda pair: pair[0].mmsi)
    ]
    # 中斷窗取自注入計畫（真實時間）；end 不含在窗內，即第一筆恢復的心跳
    station_degraded = [
        {
            "station_id": outage.station_id,
            "start": _true_time(outage.start_s),
            "end": _true_time(outage.start_s + settings.OUTAGE_DURATION_S),
        }
        for outage in sorted(scenario.outages, key=lambda o: o.start_s)
    ]
    return {
        "clock_offset": [
            {
                "station_id": settings.OFFSET_STATION_ID,
                "offset_ms": settings.OFFSET_MS,
                "start": _true_time(settings.OFFSET_START_S),
                "end": _true_time(settings.PERIOD_SECONDS),
            }
        ],
        "ais_gap": ais_gap,
        "dark_target": dark_target,
        "implausible_jump": jumps,
        "station_degraded": station_degraded,
    }


def build_ground_truth(
    seed: int, scenario: Scenario, raw_file: str, raw_bytes: bytes
) -> dict[str, Any]:
    members: dict[str, dict[str, Any]] = {}
    counts: dict[str, dict[str, int]] = {}
    for source in SOURCES:
        messages = [m for m in scenario.messages if m.source == source]
        members[source] = _source_members(messages)
        counts[source] = _source_counts(messages, members[source])
    counts["total"] = {
        key: sum(counts[source][key] for source in SOURCES) for key in counts["ais"]
    }
    return {
        "schema_version": 1,
        "synthetic": True,
        "seed": seed,
        "period": {
            "start": _true_time(0),
            "end": _true_time(settings.PERIOD_SECONDS),
        },
        "raw_file": raw_file,
        "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "counts": counts,
        "members": members,
        "injections": _injections(scenario),
    }
