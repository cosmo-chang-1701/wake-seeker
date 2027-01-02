"""M5 航跡人工操作（狀態轉移、合併、拆分、還原、關聯決策）、證據時間軸與分群準確度評估。"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, cast

from api.db import Database
from api.errors import ApiError
from api.ontology import repository
from api.ontology.models import (
    ALLOWED_TRACK_TRANSITIONS,
    ONTOLOGY_SCHEMA_VERSION,
    REVERTIBLE_LINEAGE_KINDS,
    AssociationDecision,
    AssociationView,
    LineageEventKind,
    LineageEventView,
    TimelineEntry,
    TrackDetailView,
    TrackGroupingMetrics,
    TrackStatus,
    TrackSummary,
    compute_uncertainty_ellipse,
)
from api.pipeline.timeutil import now_text, parse_iso_ms

_MAX_MISATTRIBUTED_SAMPLES = 20


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ApiError(422, "invalid_request", f"{field_name} 不可為空白")
    return cleaned


def _recompute_track_from_detections(
    database: Database,
    base_row: dict[str, Any],
    detection_rows: Sequence[dict[str, Any]],
    *,
    updated_at: str,
) -> dict[str, Any]:
    """依目前隸屬偵測重算最後定位、不確定性橢圓與來源摘要。"""
    updated = dict(base_row)
    updated["updated_at"] = updated_at
    if not detection_rows:
        return updated

    ordered = sorted(
        detection_rows, key=lambda r: (int(r["position_at_ms"]), str(r["detection_id"]))
    )
    latest = ordered[-1]
    points = [(float(r["lat"]), float(r["lon"])) for r in ordered]
    rf_unc = repository.fetch_rf_uncertainties_for_detections(
        database, [str(r["raw_id"]) for r in ordered]
    )
    ellipse = compute_uncertainty_ellipse(points, rf_uncertainties_m=rf_unc)
    updated["last_lat"] = float(latest["lat"])
    updated["last_lon"] = float(latest["lon"])
    updated["last_sog"] = latest["sog"]
    updated["last_cog"] = latest["cog"]
    updated["last_position_at"] = str(latest["position_at"])
    updated["last_position_at_ms"] = int(latest["position_at_ms"])
    updated["last_source"] = str(latest["source"])
    updated["last_station"] = latest["station"]
    updated["last_age_s"] = latest["age_s"]
    updated["uncertainty_semi_major_m"] = ellipse.semi_major_m
    updated["uncertainty_semi_minor_m"] = ellipse.semi_minor_m
    updated["uncertainty_bearing_deg"] = ellipse.bearing_deg
    mmsi_hit = next(
        (str(r["mmsi"]) for r in reversed(ordered) if r["mmsi"] is not None), None
    )
    if mmsi_hit is not None:
        vessel_exists = database.fetch_all(
            "SELECT 1 AS present FROM vessels WHERE mmsi = ?", (mmsi_hit,)
        )
        updated["vessel_mmsi"] = mmsi_hit if vessel_exists else None
    else:
        updated["vessel_mmsi"] = None

    emt_hit = next(
        (str(r["emitter_id"]) for r in reversed(ordered) if r["emitter_id"] is not None),
        None,
    )
    updated["emitter_id"] = emt_hit
    return updated


def _build_track_view(database: Database, track_row: dict[str, Any]) -> TrackSummary:
    track_id = str(track_row["track_id"])
    counts = repository.fetch_detection_counts_by_track(database, (track_id,))
    return repository.row_to_track(track_row, detection_count=counts.get(track_id, 0))


def get_track_detail(database: Database, track_id: str) -> TrackDetailView:
    track_row = repository.fetch_track_row(database, track_id)
    if track_row is None:
        raise ApiError(404, "track_not_found", "找不到指定的航跡")
    det_rows = repository.fetch_track_detection_rows(database, track_id)
    event_rows = repository.fetch_track_event_rows(database, track_id)
    assoc_rows = repository.fetch_track_association_rows(database, track_id)
    lineage_rows = repository.fetch_track_lineage_rows(database, track_id)
    return TrackDetailView(
        track=repository.row_to_track(track_row, detection_count=len(det_rows)),
        detections=tuple(repository.row_to_detection(row) for row in det_rows),
        events=tuple(repository.row_to_linked_event(row) for row in event_rows),
        associations=tuple(repository.row_to_association(row) for row in assoc_rows),
        lineage=tuple(repository.row_to_lineage(row) for row in lineage_rows),
    )


def get_track_timeline(database: Database, track_id: str) -> tuple[TimelineEntry, ...]:
    """回傳回答「哪個來源、哪個測站、position_at 與 age_s 支撐此判斷」之時間軸。"""
    detail = get_track_detail(database, track_id)
    entries: list[TimelineEntry] = []

    for det in detail.detections:
        entries.append(
            TimelineEntry(
                entry_kind="detection",
                timestamp=det.position_at,
                summary=f"{det.source} 偵測 ({det.lat:.5f}, {det.lon:.5f})",
                source=det.source,
                station=det.station,
                position_at=det.position_at,
                age_s=det.age_s,
                actor=None,
                reference_id=det.detection_id,
                details={
                    "raw_id": det.raw_id,
                    "original_track_id": det.original_track_id,
                    "current_track_id": det.current_track_id,
                    "mmsi": det.mmsi,
                    "emitter_id": det.emitter_id,
                    "confidence": det.confidence,
                },
            )
        )

    for lin in detail.lineage:
        entries.append(
            TimelineEntry(
                entry_kind="lineage",
                timestamp=lin.created_at,
                summary=f"系譜操作：{lin.event_kind}（{lin.reason}）",
                source=None,
                station=None,
                position_at=None,
                age_s=None,
                actor=lin.actor,
                reference_id=lin.lineage_id,
                details={
                    "event_kind": lin.event_kind,
                    "primary_track_id": lin.primary_track_id,
                    "secondary_track_id": lin.secondary_track_id,
                    "detection_count": len(lin.detection_ids),
                    "reverted_lineage_id": lin.reverted_lineage_id,
                },
            )
        )

    for assoc in detail.associations:
        entries.append(
            TimelineEntry(
                entry_kind="association",
                timestamp=assoc.decided_at or assoc.proposed_at,
                summary=f"AIS↔RF 關聯 {assoc.status}：{assoc.vessel_mmsi or '-'} / {assoc.emitter_id or '-'}",
                source=(
                    str(assoc.evidence["source"])
                    if assoc.evidence.get("source") is not None
                    else None
                ),
                station=str(assoc.evidence["station"]) if assoc.evidence.get("station") is not None else None,
                position_at=(
                    str(assoc.evidence["position_at"])
                    if assoc.evidence.get("position_at") is not None
                    else None
                ),
                age_s=(
                    float(cast(float | int, assoc.evidence["age_s"]))
                    if isinstance(assoc.evidence.get("age_s"), (int, float))
                    and not isinstance(assoc.evidence.get("age_s"), bool)
                    else None
                ),
                actor=assoc.decided_by or assoc.proposed_by,
                reference_id=assoc.association_id,
                details={
                    "status": assoc.status,
                    "confidence": assoc.confidence,
                    "reason": assoc.reason,
                    "decision_reason": assoc.decision_reason,
                },
            )
        )

    for ev in detail.events:
        entries.append(
            TimelineEntry(
                entry_kind="event",
                timestamp=ev.started_at,
                summary=f"事件 {ev.event_type}（{ev.status}）",
                source=None,
                station=None,
                position_at=ev.started_at,
                age_s=None,
                actor=None,
                reference_id=ev.event_id,
                details={
                    "event_type": ev.event_type,
                    "status": ev.status,
                    "ended_at": ev.ended_at,
                    "confidence": ev.confidence,
                    "is_current": ev.is_current,
                },
            )
        )

    entries.sort(
        key=lambda e: (
            parsed if (parsed := parse_iso_ms(e.timestamp)) is not None else -1,
            e.timestamp,
            e.entry_kind,
            e.reference_id,
        )
    )
    return tuple(entries)


def transition_track_status(
    database: Database,
    track_id: str,
    new_status: TrackStatus,
    *,
    actor: str,
    reason: str,
    confidence: float | None = None,
) -> tuple[TrackSummary, LineageEventView]:
    """人工確認航跡狀態轉移並寫入不可變系譜事件。

    closed 為終態，禁止直接轉回活躍狀態；若需重新開啟，必須明確執行 revert_lineage_event
    還原對應的關閉／合併系譜事件，確保稽核鏈條完整可追溯。
    """
    actor_clean = _require_non_empty(actor, "actor")
    reason_clean = _require_non_empty(reason, "reason")
    now = now_text()

    with database.transaction():
        current = repository.fetch_track_row(database, track_id)
        if current is None:
            raise ApiError(404, "track_not_found", "找不到指定的航跡")
        current_status = cast(TrackStatus, str(current["status"]))
        allowed = ALLOWED_TRACK_TRANSITIONS[current_status]
        if new_status not in allowed:
            raise ApiError(
                409,
                "invalid_track_transition",
                f"不允許將航跡狀態由 {current_status} 轉移為 {new_status}",
            )

        updated = dict(current)
        updated["status"] = new_status
        updated["updated_at"] = now
        updated["reason"] = reason_clean
        repository.update_track_row(database, updated)

        event_kind: LineageEventKind = "close" if new_status == "closed" else "status_change"
        lineage_id = _new_id("lin")
        repository.insert_lineage_event(
            database,
            lineage_id=lineage_id,
            event_kind=event_kind,
            primary_track_id=track_id,
            secondary_track_id=None,
            detection_ids=[],
            previous_snapshot={"tracks": {track_id: current}, "detections": {}},
            new_snapshot={"tracks": {track_id: updated}, "detections": {}},
            reverted_lineage_id=None,
            actor=actor_clean,
            reason=reason_clean,
            confidence=confidence,
            created_at=now,
        )
        lineage_row = repository.fetch_lineage_row(database, lineage_id)
        assert lineage_row is not None
        view = _build_track_view(database, updated)

    return view, repository.row_to_lineage(lineage_row)


def merge_tracks(
    database: Database,
    primary_track_id: str,
    secondary_track_id: str,
    *,
    actor: str,
    reason: str,
    confidence: float | None = None,
) -> tuple[TrackSummary, TrackSummary, LineageEventView]:
    """人工確認合併兩條航跡；絕不覆寫 detections.original_track_id，可完整還原。"""
    actor_clean = _require_non_empty(actor, "actor")
    reason_clean = _require_non_empty(reason, "reason")
    if primary_track_id == secondary_track_id:
        raise ApiError(422, "invalid_request", "不可將航跡合併至自身")

    now = now_text()
    with database.transaction():
        primary = repository.fetch_track_row(database, primary_track_id)
        if primary is None:
            raise ApiError(404, "track_not_found", f"找不到主航跡 {primary_track_id}")
        secondary = repository.fetch_track_row(database, secondary_track_id)
        if secondary is None:
            raise ApiError(404, "track_not_found", f"找不到次航跡 {secondary_track_id}")
        if primary["status"] == "closed" or secondary["status"] == "closed":
            raise ApiError(409, "ontology_conflict", "已關閉的航跡無法再次合併")

        sec_dets = repository.fetch_track_detection_rows(database, secondary_track_id)
        pri_dets = repository.fetch_track_detection_rows(database, primary_track_id)
        moved_ids = [str(r["detection_id"]) for r in sec_dets]
        prev_det_map = {det_id: secondary_track_id for det_id in moved_ids}
        new_det_map = {det_id: primary_track_id for det_id in moved_ids}

        for det_id in moved_ids:
            database.execute(
                "UPDATE detections SET current_track_id = ? WHERE detection_id = ?",
                (primary_track_id, det_id),
            )

        updated_secondary = dict(secondary)
        updated_secondary["status"] = "closed"
        updated_secondary["merged_into_track_id"] = primary_track_id
        updated_secondary["updated_at"] = now
        updated_secondary["reason"] = reason_clean
        repository.update_track_row(database, updated_secondary)

        updated_primary = _recompute_track_from_detections(
            database, primary, [*pri_dets, *sec_dets], updated_at=now
        )
        updated_primary["reason"] = reason_clean
        repository.update_track_row(database, updated_primary)

        lineage_id = _new_id("lin")
        repository.insert_lineage_event(
            database,
            lineage_id=lineage_id,
            event_kind="merge",
            primary_track_id=primary_track_id,
            secondary_track_id=secondary_track_id,
            detection_ids=moved_ids,
            previous_snapshot={
                "tracks": {primary_track_id: primary, secondary_track_id: secondary},
                "detections": prev_det_map,
            },
            new_snapshot={
                "tracks": {
                    primary_track_id: updated_primary,
                    secondary_track_id: updated_secondary,
                },
                "detections": new_det_map,
            },
            reverted_lineage_id=None,
            actor=actor_clean,
            reason=reason_clean,
            confidence=confidence,
            created_at=now,
        )
        lineage_row = repository.fetch_lineage_row(database, lineage_id)
        assert lineage_row is not None
        pri_view = _build_track_view(database, updated_primary)
        sec_view = _build_track_view(database, updated_secondary)

    return pri_view, sec_view, repository.row_to_lineage(lineage_row)


def split_track(
    database: Database,
    source_track_id: str,
    detection_ids: Sequence[str],
    *,
    actor: str,
    reason: str,
    confidence: float | None = None,
) -> tuple[TrackSummary, TrackSummary, LineageEventView]:
    """人工確認將航跡內嚴格非空真子集偵測拆分為新航跡；可完整還原。"""
    actor_clean = _require_non_empty(actor, "actor")
    reason_clean = _require_non_empty(reason, "reason")
    requested = list(dict.fromkeys(detection_ids))
    if not requested:
        raise ApiError(422, "invalid_request", "拆分偵測清單不可為空")

    now = now_text()
    with database.transaction():
        source_track = repository.fetch_track_row(database, source_track_id)
        if source_track is None:
            raise ApiError(404, "track_not_found", "找不到指定的航跡")
        if source_track["status"] == "closed":
            raise ApiError(409, "ontology_conflict", "已關閉的航跡無法拆分")

        all_dets = repository.fetch_track_detection_rows(database, source_track_id)
        all_det_map = {str(r["detection_id"]): r for r in all_dets}
        missing = [det_id for det_id in requested if det_id not in all_det_map]
        if missing:
            raise ApiError(
                422, "invalid_request", f"指定偵測不屬於航跡 {source_track_id}"
            )
        if len(requested) >= len(all_dets):
            raise ApiError(
                422, "invalid_request", "拆分偵測必須為原航跡的真子集，不可移出全部偵測"
            )

        selected_rows = [all_det_map[det_id] for det_id in requested]
        remaining_rows = [r for r in all_dets if str(r["detection_id"]) not in set(requested)]

        new_track_id = _new_id("trk")
        base_new: dict[str, Any] = {
            "track_id": new_track_id,
            "status": "tentative",
            "vessel_mmsi": None,
            "emitter_id": None,
            "last_lat": float(selected_rows[-1]["lat"]),
            "last_lon": float(selected_rows[-1]["lon"]),
            "last_sog": selected_rows[-1]["sog"],
            "last_cog": selected_rows[-1]["cog"],
            "last_position_at": str(selected_rows[-1]["position_at"]),
            "last_position_at_ms": int(selected_rows[-1]["position_at_ms"]),
            "last_source": str(selected_rows[-1]["source"]),
            "last_station": selected_rows[-1]["station"],
            "last_age_s": selected_rows[-1]["age_s"],
            "uncertainty_semi_major_m": 25.0,
            "uncertainty_semi_minor_m": 15.0,
            "uncertainty_bearing_deg": 0.0,
            "confidence": float(confidence) if confidence is not None else float(source_track["confidence"]),
            "created_by": actor_clean,
            "created_at": now,
            "updated_at": now,
            "reason": reason_clean,
            "merged_into_track_id": None,
            "schema_version": ONTOLOGY_SCHEMA_VERSION,
        }
        new_track = _recompute_track_from_detections(
            database, base_new, selected_rows, updated_at=now
        )
        repository.insert_track_row(database, new_track)

        for det_id in requested:
            database.execute(
                "UPDATE detections SET current_track_id = ? WHERE detection_id = ?",
                (new_track_id, det_id),
            )

        updated_source = _recompute_track_from_detections(
            database, source_track, remaining_rows, updated_at=now
        )
        updated_source["reason"] = reason_clean
        repository.update_track_row(database, updated_source)

        lineage_id = _new_id("lin")
        repository.insert_lineage_event(
            database,
            lineage_id=lineage_id,
            event_kind="split",
            primary_track_id=source_track_id,
            secondary_track_id=new_track_id,
            detection_ids=requested,
            previous_snapshot={
                "tracks": {source_track_id: source_track, new_track_id: None},
                "detections": {det_id: source_track_id for det_id in requested},
            },
            new_snapshot={
                "tracks": {source_track_id: updated_source, new_track_id: new_track},
                "detections": {det_id: new_track_id for det_id in requested},
            },
            reverted_lineage_id=None,
            actor=actor_clean,
            reason=reason_clean,
            confidence=confidence,
            created_at=now,
        )
        lineage_row = repository.fetch_lineage_row(database, lineage_id)
        assert lineage_row is not None
        src_view = _build_track_view(database, updated_source)
        new_view = _build_track_view(database, new_track)

    return src_view, new_view, repository.row_to_lineage(lineage_row)


def revert_lineage_event(
    database: Database,
    lineage_id: str,
    *,
    actor: str,
    reason: str,
) -> LineageEventView:
    """無損還原可逆系譜事件（status_change/merge/split/close）；拒絕重複還原。"""
    actor_clean = _require_non_empty(actor, "actor")
    reason_clean = _require_non_empty(reason, "reason")
    now = now_text()

    with database.transaction():
        target = repository.fetch_lineage_row(database, lineage_id)
        if target is None:
            raise ApiError(404, "lineage_event_not_found", "找不到指定的系譜事件")
        event_kind = str(target["event_kind"])
        if event_kind not in REVERTIBLE_LINEAGE_KINDS:
            raise ApiError(
                409, "ontology_conflict", f"系譜事件類型 {event_kind} 不可還原"
            )
        if repository.lineage_already_reverted(database, lineage_id):
            raise ApiError(409, "ontology_conflict", "此系譜事件已被還原，不可重複還原")

        parsed_target = repository.row_to_lineage(target)
        # 先驗證後續無較新異動（嚴格 LIFO），避免亂序還原覆寫新狀態
        new_detections = cast(
            dict[str, str], parsed_target.new_snapshot.get("detections", {})
        )
        for det_id, expected_track_id in new_detections.items():
            det_rows = database.fetch_all(
                "SELECT current_track_id FROM detections WHERE detection_id = ?",
                (det_id,),
            )
            if not det_rows or str(det_rows[0]["current_track_id"]) != expected_track_id:
                raise ApiError(
                    409,
                    "ontology_conflict",
                    "後續已有較新變更，請先依序復原最新異動",
                )

        new_tracks = cast(
            dict[str, dict[str, Any] | None], parsed_target.new_snapshot.get("tracks", {})
        )
        for trk_id, expected_row in new_tracks.items():
            if expected_row is None:
                continue
            current_row = repository.fetch_track_row(database, trk_id)
            if (
                current_row is None
                or current_row["status"] != expected_row.get("status")
                or current_row["updated_at"] != expected_row.get("updated_at")
                or current_row["merged_into_track_id"]
                != expected_row.get("merged_into_track_id")
            ):
                raise ApiError(
                    409,
                    "ontology_conflict",
                    "後續已有較新變更，請先依序復原最新異動",
                )

        prev_tracks = cast(dict[str, dict[str, Any] | None], parsed_target.previous_snapshot.get("tracks", {}))
        prev_detections = cast(dict[str, str], parsed_target.previous_snapshot.get("detections", {}))

        # 還原偵測歸屬（僅變更 current_track_id，絕不更動 original_track_id）
        for det_id, orig_current in prev_detections.items():
            database.execute(
                "UPDATE detections SET current_track_id = ? WHERE detection_id = ?",
                (orig_current, det_id),
            )

        restored_tracks: dict[str, object] = {}
        primary_track_id = parsed_target.primary_track_id
        for trk_id, prev_row in prev_tracks.items():
            if prev_row is not None:
                row_to_restore = dict(prev_row)
                repository.update_track_row(database, row_to_restore)
                restored_tracks[trk_id] = row_to_restore
            else:
                # 執行期角色對 tracks 無 DELETE 權限；將拆分產生之新航跡改為 closed 以維持完整歷史
                orphan = repository.fetch_track_row(database, trk_id)
                if orphan is not None:
                    closed_orphan = dict(orphan)
                    closed_orphan["status"] = "closed"
                    closed_orphan["merged_into_track_id"] = primary_track_id
                    closed_orphan["updated_at"] = now
                    closed_orphan["reason"] = f"reverted:{lineage_id}"
                    repository.update_track_row(database, closed_orphan)
                    restored_tracks[trk_id] = closed_orphan

        revert_id = _new_id("lin")
        repository.insert_lineage_event(
            database,
            lineage_id=revert_id,
            event_kind="revert",
            primary_track_id=parsed_target.primary_track_id,
            secondary_track_id=parsed_target.secondary_track_id,
            detection_ids=parsed_target.detection_ids,
            previous_snapshot=parsed_target.new_snapshot,
            new_snapshot={"tracks": restored_tracks, "detections": prev_detections},
            reverted_lineage_id=lineage_id,
            actor=actor_clean,
            reason=reason_clean,
            confidence=None,
            created_at=now,
        )
        revert_row = repository.fetch_lineage_row(database, revert_id)
        assert revert_row is not None

    return repository.row_to_lineage(revert_row)


def decide_association(
    database: Database,
    association_id: str,
    decision: AssociationDecision,
    *,
    actor: str,
    reason: str,
) -> AssociationView:
    """人工確認或拒絕 AIS↔RF 身分關聯建議；以條件式更新防競態並寫入不可變系譜稽核。"""
    actor_clean = _require_non_empty(actor, "actor")
    reason_clean = _require_non_empty(reason, "reason")
    now = now_text()

    with database.transaction():
        existing = repository.fetch_association_row(database, association_id)
        if existing is None:
            raise ApiError(404, "association_not_found", "找不到指定的身分關聯建議")
        if str(existing["status"]) != "suggested":
            raise ApiError(
                409,
                "ontology_conflict",
                f"此身分關聯狀態為 {existing['status']}，不可重複決策",
            )
        changed = database.execute(
            "UPDATE track_associations"
            " SET status = ?, decided_by = ?, decided_at = ?, decision_reason = ?"
            " WHERE association_id = ? AND status = 'suggested'",
            (decision, actor_clean, now, reason_clean, association_id),
        )
        if changed != 1:
            raise ApiError(
                409,
                "ontology_conflict",
                "此身分關聯已被其他請求決策，請重新整理後再試",
            )
        updated = repository.fetch_association_row(database, association_id)
        assert updated is not None
        repository.insert_lineage_event(
            database,
            lineage_id=_new_id("lin"),
            event_kind="association_decision",
            primary_track_id=str(existing["track_id"]),
            secondary_track_id=None,
            detection_ids=[],
            previous_snapshot={
                "associations": {association_id: existing},
                "tracks": {},
                "detections": {},
            },
            new_snapshot={
                "associations": {association_id: updated},
                "tracks": {},
                "detections": {},
            },
            reverted_lineage_id=None,
            actor=actor_clean,
            reason=reason_clean,
            confidence=float(existing["confidence"]),
            created_at=now,
        )

    return repository.row_to_association(updated)


def evaluate_track_grouping_accuracy(
    database: Database,
    *,
    batch_id: str,
    ground_truth_detections: Mapping[str, str],
) -> TrackGroupingMetrics:
    """於合成資料集上量化同船 AIS+RF 航跡分群準確度（純度、成對 Precision/Recall/F1）。

    回傳值明確標示 is_synthetic=True，不代表真實海域表現。
    """
    rows = database.fetch_all(
        "SELECT d.detection_id, d.raw_id, d.source, d.current_track_id"
        " FROM detections d"
        " JOIN raw_messages r ON r.raw_id = d.raw_id"
        " WHERE r.batch_id = ?"
        " ORDER BY d.position_at_ms ASC, d.detection_id ASC",
        (batch_id,),
    )
    matched_rows = [
        row
        for row in rows
        if str(row["raw_id"]) in ground_truth_detections
        and row["current_track_id"] is not None
    ]
    total = len(matched_rows)
    if total == 0:
        return TrackGroupingMetrics(
            batch_id=batch_id,
            is_synthetic=True,
            note="合成資料評估（無可比對偵測）",
            total_detections=0,
            total_true_entities=0,
            total_predicted_tracks=0,
            purity=0.0,
            pair_precision=0.0,
            pair_recall=0.0,
            pair_f1=0.0,
            true_positive_pairs=0,
            same_predicted_pairs=0,
            same_true_pairs=0,
            misattributed_samples=(),
        )

    entity_counts: Counter[str] = Counter()
    track_counts: Counter[str] = Counter()
    track_entity_counts: dict[str, Counter[str]] = defaultdict(Counter)

    for row in matched_rows:
        raw_id = str(row["raw_id"])
        true_entity = ground_truth_detections[raw_id]
        pred_track = str(row["current_track_id"])
        entity_counts[true_entity] += 1
        track_counts[pred_track] += 1
        track_entity_counts[pred_track][true_entity] += 1

    dominant_by_track: dict[str, str] = {}
    purity_hits = 0
    for pred_track, counts in track_entity_counts.items():
        dominant_entity, dominant_count = counts.most_common(1)[0]
        dominant_by_track[pred_track] = dominant_entity
        purity_hits += dominant_count

    def pairs(n: int) -> int:
        return n * (n - 1) // 2

    same_true_pairs = sum(pairs(c) for c in entity_counts.values())
    same_predicted_pairs = sum(pairs(c) for c in track_counts.values())
    true_positive_pairs = sum(
        pairs(c)
        for counts in track_entity_counts.values()
        for c in counts.values()
    )

    pair_precision = (
        true_positive_pairs / same_predicted_pairs if same_predicted_pairs > 0 else 1.0
    )
    pair_recall = (
        true_positive_pairs / same_true_pairs if same_true_pairs > 0 else 1.0
    )
    pair_f1 = (
        2.0 * pair_precision * pair_recall / (pair_precision + pair_recall)
        if (pair_precision + pair_recall) > 0.0
        else 0.0
    )

    samples: list[dict[str, object]] = []
    for row in matched_rows:
        if len(samples) >= _MAX_MISATTRIBUTED_SAMPLES:
            break
        raw_id = str(row["raw_id"])
        true_entity = ground_truth_detections[raw_id]
        pred_track = str(row["current_track_id"])
        dominant_entity = dominant_by_track[pred_track]
        if true_entity != dominant_entity:
            samples.append(
                {
                    "raw_id": raw_id,
                    "detection_id": str(row["detection_id"]),
                    "source": str(row["source"]),
                    "true_entity_id": true_entity,
                    "predicted_track_id": pred_track,
                    "dominant_entity_for_track": dominant_entity,
                }
            )

    return TrackGroupingMetrics(
        batch_id=batch_id,
        is_synthetic=True,
        note="合成資料評估（非真實海域表現）",
        total_detections=total,
        total_true_entities=len(entity_counts),
        total_predicted_tracks=len(track_counts),
        purity=round(purity_hits / total, 6),
        pair_precision=round(pair_precision, 6),
        pair_recall=round(pair_recall, 6),
        pair_f1=round(pair_f1, 6),
        true_positive_pairs=true_positive_pairs,
        same_predicted_pairs=same_predicted_pairs,
        same_true_pairs=same_true_pairs,
        misattributed_samples=tuple(samples),
    )
