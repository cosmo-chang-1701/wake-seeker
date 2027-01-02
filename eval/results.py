"""由資料庫事件與 ground truth 組出單一批次的評分結果。"""

from datetime import datetime
from typing import Any

from api.db import Database
from api.pipeline.queries import in_batch_content
from eval.metrics import (
    PlacementRecall,
    Score,
    SeedResult,
    TimeSpan,
    count_found_targets,
    recall_by_placement,
    score_spans,
    score_units,
)

# 資料庫可能含多個批次，只評該批次內容列所錨定的紀錄
_EVENT_IN_BATCH = in_batch_content("e.anchor_raw_id")
_DARK_EVENTS = (
    "SELECT COALESCE(d.detection_id, e.anchor_raw_id) AS unit FROM events e"
    " LEFT JOIN rf_detections d ON d.raw_id = e.anchor_raw_id"
    " WHERE e.is_current = 1 AND e.event_type = 'dark_target'"
    f" AND {_EVENT_IN_BATCH} ORDER BY e.event_id"
)
_GAP_EVENTS = (
    "SELECT e.mmsi AS identity, e.started_at_ms, e.ended_at_ms FROM events e"
    " WHERE e.is_current = 1 AND e.event_type = 'ais_gap'"
    f" AND {_EVENT_IN_BATCH} ORDER BY e.event_id"
)
_STATION_EVENTS = (
    "SELECT e.station_id AS identity, e.started_at_ms, e.ended_at_ms FROM events e"
    " WHERE e.is_current = 1 AND e.event_type = 'station_degraded'"
    f" AND {_EVENT_IN_BATCH} ORDER BY e.event_id"
)
_JUMP_EVENTS = (
    "SELECT r.content_hash, e.mmsi FROM events e"
    " JOIN raw_messages r ON r.raw_id = e.anchor_raw_id"
    " WHERE e.is_current = 1 AND e.event_type = 'implausible_jump'"
    f" AND {_EVENT_IN_BATCH} ORDER BY e.event_id"
)
# 追溯鏈：event → 關聯 → 正規化紀錄 → 原始訊息
_REACHES_RAW = (
    "SELECT 1 FROM event_correlations l"
    " JOIN correlations c ON c.correlation_id = l.correlation_id"
    " JOIN normalized_messages n ON n.raw_id = c.anchor_raw_id"
    " JOIN raw_messages r ON r.raw_id = n.raw_id"
    " WHERE l.event_id = e.event_id AND l.role = "
)
# ais_gap 以 RF 佐證才成立，佐證斷鏈時只追得到中斷本身，同樣視為無法追溯
_UNTRACEABLE = (
    "SELECT COUNT(*) AS total FROM events e WHERE e.is_current = 1"
    f" AND {_EVENT_IN_BATCH} AND (NOT EXISTS ({_REACHES_RAW}'subject')"
    f" OR (e.event_type = 'ais_gap' AND NOT EXISTS ({_REACHES_RAW}'evidence')))"
)
_CORRELATION_RATE = (
    "SELECT COUNT(*) AS total,"
    " COALESCE(SUM(CASE WHEN status = 'matched' THEN 1 ELSE 0 END), 0) AS matched"
    " FROM correlations WHERE kind = 'rf_ais' AND is_current = 1"
    f" AND {in_batch_content('anchor_raw_id')}"
)


def collect_result(
    database: Database,
    batch_id: str,
    seed: int,
    ground_truth: dict[str, Any],
    gap_min_iou: float,
) -> SeedResult:
    injections = ground_truth["injections"]
    targets = [target["rf_event_ids"] for target in injections["dark_target"]]
    dark_ids = [row["unit"] for row in database.fetch_all(_DARK_EVENTS, (batch_id,))]
    scores = {
        "dark_target": _score_dark(dark_ids, targets),
        "ais_gap": _score_time_events(
            database,
            batch_id,
            _GAP_EVENTS,
            [
                _span(g["mmsi"], g["last_ais_before"], g["first_ais_after"])
                for g in injections["ais_gap"]
            ],
            gap_min_iou,
        ),
        "implausible_jump": _score_jumps(database, batch_id, injections["implausible_jump"]),
    }
    # 舊版對帳檔沒有站台標籤：沒有答案可比，不評分，而非全數視為漏報或誤報
    if "station_degraded" in injections:
        scores["station_degraded"] = _score_time_events(
            database,
            batch_id,
            _STATION_EVENTS,
            [
                _span(o["station_id"], o["start"], o["end"])
                for o in injections["station_degraded"]
            ],
            gap_min_iou,
        )
    return SeedResult(
        seed=seed,
        scores=scores,
        dark_targets_injected=len(targets),
        dark_targets_found=count_found_targets(targets, set(dark_ids)),
        correlation_success_rate=_correlation_success_rate(database, batch_id),
        untraceable_events=int(database.fetch_all(_UNTRACEABLE, (batch_id,))[0]["total"]),
        dark_target_by_placement=_placement_recall(injections["dark_target"], set(dark_ids)),
    )


def _placement_recall(
    targets: list[dict[str, Any]], detected_ids: set[str]
) -> dict[str, PlacementRecall]:
    # 舊版對帳檔沒有放置類別；只要有目標缺少就整段留空，避免分項加總與總數不符
    if not all("placement" in target for target in targets):
        return {}
    return recall_by_placement(
        ((target["placement"], target["rf_event_ids"]) for target in targets), detected_ids
    )


def _score_dark(detected_ids: list[str], targets: list[list[str]]) -> Score:
    truth = {event_id: event_id for ids in targets for event_id in ids}
    return score_units([(i, i) for i in detected_ids], truth)


def _score_time_events(
    database: Database, batch_id: str, query: str, truth: list[TimeSpan], min_iou: float
) -> Score:
    detected = [
        TimeSpan(row["identity"], row["started_at_ms"], row["ended_at_ms"])
        for row in database.fetch_all(query, (batch_id,))
    ]
    return score_spans(detected, truth, min_iou)


def _span(identity: str, start: str, end: str) -> TimeSpan:
    return TimeSpan(identity, _to_ms(start), _to_ms(end))


def _score_jumps(database: Database, batch_id: str, jumps: list[dict[str, Any]]) -> Score:
    rows = database.fetch_all(_JUMP_EVENTS, (batch_id,))
    detected = [(row["content_hash"], row["mmsi"]) for row in rows]
    return score_units(detected, {j["content_hash"]: j["mmsi"] for j in jumps})


def _to_ms(text: str) -> int:
    return round(datetime.fromisoformat(text).timestamp() * 1000)


def _correlation_success_rate(database: Database, batch_id: str) -> float | None:
    row = database.fetch_all(_CORRELATION_RATE, (batch_id,))[0]
    total = int(row["total"])
    return int(row["matched"]) / total if total else None
