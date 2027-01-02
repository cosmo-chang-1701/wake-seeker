"""由既有 M1–M4 資料表冪等建構與同步本體層實體（emitters、ontology_stations、detections、tracks、associations）。"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

from api.db import Database
from api.errors import ApiError
from api.ontology import repository
from api.ontology.models import (
    ONTOLOGY_SCHEMA_VERSION,
    StationHealth,
    SyncResult,
    TrackStatus,
    compute_uncertainty_ellipse,
)
from api.pipeline.timeutil import now_text, parse_iso_ms

_FEATURE_VERSION = "ontology-v1"
_MAX_MERGE_HOPS = 16


def _stable_id(prefix: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}-{digest}"


def _freq_band_label(freq_mhz: float) -> str:
    if freq_mhz < 30.0:
        return "HF"
    if freq_mhz < 300.0:
        return "VHF"
    if freq_mhz < 3000.0:
        return "UHF"
    return "SHF"


def _map_station_health(raw_status: str) -> StationHealth:
    lowered = raw_status.strip().lower()
    if lowered in ("online", "healthy", "ok"):
        return "healthy"
    if lowered == "offline":
        return "offline"
    return "degraded"


def _extract_provenance(
    *,
    raw_source: str,
    raw_payload: str,
    fallback_station: str | None,
    event_time: str,
    event_time_ms: int,
    reference_now_ms: int | None,
) -> tuple[str, str | None, str, float | None]:
    """保留 A 階段橋接寫入之來源欄位；舊模擬器批次則回退至標準化欄位。"""
    source = raw_source
    station = fallback_station
    position_at = event_time
    age_s: float | None = None
    try:
        parsed = json.loads(raw_payload)
    except ValueError:
        parsed = None

    if isinstance(parsed, dict):
        ais_source = parsed.get("ais_source")
        if isinstance(ais_source, str) and ais_source.strip():
            source = ais_source.strip()
        payload_station = parsed.get("station")
        if isinstance(payload_station, str) and payload_station.strip():
            station = payload_station.strip()
        payload_pos_at = parsed.get("position_at")
        if isinstance(payload_pos_at, str) and payload_pos_at.strip():
            position_at = payload_pos_at.strip()
        payload_age = parsed.get("age_s")
        if (
            isinstance(payload_age, (int, float))
            and not isinstance(payload_age, bool)
            and math.isfinite(float(payload_age))
        ):
            age_s = round(float(payload_age), 3)

    if age_s is None and reference_now_ms is not None:
        age_s = round((reference_now_ms - event_time_ms) / 1000.0, 3)

    return source, station, position_at, age_s


@dataclass
class _CandidateDetection:
    detection_id: str
    raw_id: str
    source: str
    station: str | None
    position_at: str
    position_at_ms: int
    received_at: str
    age_s: float | None
    lat: float
    lon: float
    sog: float | None
    cog: float | None
    confidence: float | None
    emitter_id: str | None
    mmsi: str | None
    target_track_id: str
    rf_uncertainty_m: float | None
    correlation_id: str | None
    correlation_reason: str | None


def _resolve_active_track_id(database: Database, track_id: str) -> str:
    """若初始航跡已被人工合併關閉，沿 merged_into_track_id 追至現行航跡。"""
    current = track_id
    seen: set[str] = set()
    for _ in range(_MAX_MERGE_HOPS):
        if current in seen:
            break
        seen.add(current)
        row = repository.fetch_track_row(database, current)
        if row is None or row["status"] != "closed" or row["merged_into_track_id"] is None:
            return current
        current = str(row["merged_into_track_id"])
    return current


def _sync_stations(database: Database, batch_id: str, synced_at: str) -> int:
    rows = database.fetch_all(
        "SELECT sh.station_id, sh.status, sh.event_time_ms, r.source, r.payload"
        " FROM station_heartbeats sh"
        " JOIN raw_messages r ON r.raw_id = sh.raw_id"
        " WHERE sh.batch_id = ?"
        " ORDER BY sh.station_id ASC, sh.event_time_ms ASC, sh.raw_id ASC",
        (batch_id,),
    )
    latest_by_station: dict[str, dict[str, Any]] = {}
    for row in rows:
        latest_by_station[str(row["station_id"])] = row

    upserted = 0
    for station_id, row in latest_by_station.items():
        health = _map_station_health(str(row["status"]))
        source = str(row["source"])
        existing = database.fetch_all(
            "SELECT 1 AS present FROM ontology_stations WHERE station_id = ?",
            (station_id,),
        )
        if existing:
            database.execute(
                "UPDATE ontology_stations"
                " SET health = ?, source = ?, updated_at = ?"
                " WHERE station_id = ?",
                (health, source, synced_at, station_id),
            )
        else:
            database.execute(
                "INSERT INTO ontology_stations ("
                "station_id, lat, lon, coverage_radius_m, health, source, updated_at, schema_version"
                ") VALUES (?, NULL, NULL, NULL, ?, ?, ?, ?)",
                (station_id, health, source, synced_at, ONTOLOGY_SCHEMA_VERSION),
            )
        upserted += 1
    return upserted


def _sync_emitters(
    database: Database, batch_id: str, synced_at: str, actor: str
) -> tuple[dict[str, str], int]:
    rows = database.fetch_all(
        "SELECT fingerprint_id, freq_mhz FROM rf_detections"
        " WHERE batch_id = ? AND fingerprint_id IS NOT NULL"
        " ORDER BY fingerprint_id ASC, event_time_ms ASC",
        (batch_id,),
    )
    fp_to_emitter: dict[str, str] = {}
    existing_rows = database.fetch_all("SELECT emitter_id, fingerprint_id FROM emitters")
    for row in existing_rows:
        fp_to_emitter[str(row["fingerprint_id"])] = str(row["emitter_id"])

    created = 0
    for row in rows:
        fingerprint_id = str(row["fingerprint_id"])
        if fingerprint_id in fp_to_emitter:
            continue
        emitter_id = _stable_id("emt", f"fp:{fingerprint_id}")
        freq_band = _freq_band_label(float(row["freq_mhz"]))
        database.execute(
            "INSERT INTO emitters ("
            "emitter_id, fingerprint_id, freq_band_mhz, feature_version,"
            " schema_version, created_at, created_by"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                emitter_id,
                fingerprint_id,
                freq_band,
                _FEATURE_VERSION,
                ONTOLOGY_SCHEMA_VERSION,
                synced_at,
                actor,
            ),
        )
        fp_to_emitter[fingerprint_id] = emitter_id
        created += 1
    return fp_to_emitter, created


def _collect_candidates(
    database: Database,
    batch_id: str,
    fp_to_emitter: dict[str, str],
    reference_now_ms: int | None,
) -> list[_CandidateDetection]:
    existing_raw_ids = {
        str(row["raw_id"])
        for row in database.fetch_all(
            "SELECT d.raw_id FROM detections d"
            " JOIN raw_messages r ON r.raw_id = d.raw_id"
            " WHERE r.batch_id = ?",
            (batch_id,),
        )
    }

    candidates: list[_CandidateDetection] = []
    ais_rows = database.fetch_all(
        "SELECT a.raw_id, a.mmsi, a.station_id, a.event_time, a.event_time_ms,"
        " a.lat, a.lon, a.sog, a.cog, r.source AS raw_source, r.received_at, r.payload"
        " FROM ais_positions a"
        " JOIN raw_messages r ON r.raw_id = a.raw_id"
        " WHERE a.batch_id = ?"
        " ORDER BY a.event_time_ms ASC, a.raw_id ASC",
        (batch_id,),
    )
    for row in ais_rows:
        raw_id = str(row["raw_id"])
        if raw_id in existing_raw_ids:
            continue
        mmsi = str(row["mmsi"])
        source, station, position_at, age_s = _extract_provenance(
            raw_source=str(row["raw_source"]),
            raw_payload=str(row["payload"]),
            fallback_station=str(row["station_id"]),
            event_time=str(row["event_time"]),
            event_time_ms=int(row["event_time_ms"]),
            reference_now_ms=reference_now_ms,
        )
        candidates.append(
            _CandidateDetection(
                detection_id=_stable_id("det", raw_id),
                raw_id=raw_id,
                source=source,
                station=station,
                position_at=position_at,
                position_at_ms=int(row["event_time_ms"]),
                received_at=str(row["received_at"]),
                age_s=age_s,
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                sog=float(row["sog"]),
                cog=float(row["cog"]),
                confidence=1.0,
                emitter_id=None,
                mmsi=mmsi,
                target_track_id=_stable_id("trk", f"vessel:{mmsi}"),
                rf_uncertainty_m=None,
                correlation_id=None,
                correlation_reason=None,
            )
        )

    rf_rows = database.fetch_all(
        "SELECT d.raw_id, d.station_id, d.event_time, d.event_time_ms,"
        " d.lat, d.lon, d.position_uncertainty_m, d.fingerprint_id,"
        " r.source AS raw_source, r.received_at, r.payload,"
        " c.correlation_id, c.status AS corr_status, c.mmsi AS corr_mmsi,"
        " c.confidence AS corr_confidence, c.confidence_level AS corr_level,"
        " c.components_json AS corr_components"
        " FROM rf_detections d"
        " JOIN raw_messages r ON r.raw_id = d.raw_id"
        " LEFT JOIN correlations c"
        " ON c.kind = 'rf_ais' AND c.anchor_raw_id = d.raw_id AND c.is_current = 1"
        " WHERE d.batch_id = ?"
        " ORDER BY d.event_time_ms ASC, d.raw_id ASC",
        (batch_id,),
    )
    for row in rf_rows:
        raw_id = str(row["raw_id"])
        if raw_id in existing_raw_ids:
            continue
        fp = str(row["fingerprint_id"]) if row["fingerprint_id"] is not None else None
        emitter_id = fp_to_emitter.get(fp) if fp is not None else None
        corr_matched = (
            row["corr_status"] == "matched" and row["corr_mmsi"] is not None
        )
        matched_mmsi = str(row["corr_mmsi"]) if corr_matched else None
        confidence = (
            float(row["corr_confidence"]) if row["corr_confidence"] is not None else 0.5
        )
        if matched_mmsi is not None:
            target_track_id = _stable_id("trk", f"vessel:{matched_mmsi}")
            corr_reason = f"rf_ais matched ({row['corr_level'] or 'unknown'})"
        elif emitter_id is not None:
            target_track_id = _stable_id("trk", f"emitter:{emitter_id}")
            corr_reason = None
        else:
            target_track_id = _stable_id("trk", f"det:{raw_id}")
            corr_reason = None

        source, station, position_at, age_s = _extract_provenance(
            raw_source=str(row["raw_source"]),
            raw_payload=str(row["payload"]),
            fallback_station=str(row["station_id"]),
            event_time=str(row["event_time"]),
            event_time_ms=int(row["event_time_ms"]),
            reference_now_ms=reference_now_ms,
        )
        candidates.append(
            _CandidateDetection(
                detection_id=_stable_id("det", raw_id),
                raw_id=raw_id,
                source=source,
                station=station,
                position_at=position_at,
                position_at_ms=int(row["event_time_ms"]),
                received_at=str(row["received_at"]),
                age_s=age_s,
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                sog=None,
                cog=None,
                confidence=round(confidence, 4),
                emitter_id=emitter_id,
                mmsi=matched_mmsi,
                target_track_id=target_track_id,
                rf_uncertainty_m=float(row["position_uncertainty_m"]),
                correlation_id=(
                    str(row["correlation_id"]) if corr_matched and row["correlation_id"] else None
                ),
                correlation_reason=corr_reason,
            )
        )

    return candidates


def sync_batch_ontology(
    database: Database,
    batch_id: str,
    *,
    reference_now: str | None = None,
    actor: str = "system:ontology_sync",
) -> SyncResult:
    """將已通過管線之批次冪等同步至 M5 本體層與航跡資料表。

    -絕不覆寫 detections.original_track_id 或既有 detections.current_track_id。
    -保留 A 階段來源資訊（source、station、position_at、age_s）。
    """
    actor_clean = actor.strip()
    if not actor_clean:
        raise ApiError(422, "invalid_request", "actor 不可為空白")

    reference_now_ms: int | None = None
    if reference_now is not None:
        reference_now_ms = parse_iso_ms(reference_now)
        if reference_now_ms is None:
            raise ApiError(422, "invalid_request", "reference_now 必須為有效的 ISO-8601 時間")

    if not repository.batch_exists(database, batch_id):
        raise ApiError(404, "batch_not_found", "找不到指定的批次")

    synced_at = now_text()
    with database.transaction():
        stations_upserted = _sync_stations(database, batch_id, synced_at)
        fp_to_emitter, emitters_created = _sync_emitters(
            database, batch_id, synced_at, actor_clean
        )
        known_vessel_mmsis = {
            str(row["mmsi"]) for row in database.fetch_all("SELECT mmsi FROM vessels")
        }
        candidates = _collect_candidates(
            database, batch_id, fp_to_emitter, reference_now_ms
        )

        # 將新增偵測依目標航跡分組（若原目標已合併關閉，則導向現行航跡）
        by_track: dict[str, list[_CandidateDetection]] = {}
        resolved_cache: dict[str, str] = {}
        for item in candidates:
            active_id = resolved_cache.get(item.target_track_id)
            if active_id is None:
                active_id = _resolve_active_track_id(database, item.target_track_id)
                resolved_cache[item.target_track_id] = active_id
            by_track.setdefault(active_id, []).append(item)

        tracks_created = 0
        tracks_updated = 0
        detections_created = 0
        associations_created = 0

        for track_id, items in sorted(by_track.items()):
            items.sort(key=lambda d: (d.position_at_ms, d.detection_id))
            latest = items[-1]
            existing_track = repository.fetch_track_row(database, track_id)

            # 先確保 track 存在，track_associations FK 才能引用
            vessel_mmsi = next(
                (i.mmsi for i in reversed(items) if i.mmsi and i.mmsi in known_vessel_mmsis),
                None,
            )
            emitter_id = next(
                (i.emitter_id for i in reversed(items) if i.emitter_id is not None),
                None,
            )
            has_ais = any(i.mmsi is not None and i.rf_uncertainty_m is None for i in items)
            initial_status: TrackStatus = (
                "confirmed" if has_ais and len(items) >= 2 else "tentative"
            )

            points = [(i.lat, i.lon) for i in items]
            rf_uncertainties = [
                i.rf_uncertainty_m for i in items if i.rf_uncertainty_m is not None
            ]
            ellipse = compute_uncertainty_ellipse(
                points, rf_uncertainties_m=rf_uncertainties
            )
            avg_confidence = round(
                sum(i.confidence if i.confidence is not None else 0.5 for i in items)
                / len(items),
                4,
            )

            if existing_track is None:
                track_row: dict[str, Any] = {
                    "track_id": track_id,
                    "status": initial_status,
                    "vessel_mmsi": vessel_mmsi,
                    "emitter_id": emitter_id,
                    "last_lat": latest.lat,
                    "last_lon": latest.lon,
                    "last_sog": latest.sog,
                    "last_cog": latest.cog,
                    "last_position_at": latest.position_at,
                    "last_position_at_ms": latest.position_at_ms,
                    "last_source": latest.source,
                    "last_station": latest.station,
                    "last_age_s": latest.age_s,
                    "uncertainty_semi_major_m": ellipse.semi_major_m,
                    "uncertainty_semi_minor_m": ellipse.semi_minor_m,
                    "uncertainty_bearing_deg": ellipse.bearing_deg,
                    "confidence": avg_confidence,
                    "created_by": actor_clean,
                    "created_at": synced_at,
                    "updated_at": synced_at,
                    "reason": f"ontology_sync:{batch_id}",
                    "merged_into_track_id": None,
                    "schema_version": ONTOLOGY_SCHEMA_VERSION,
                }
                repository.insert_track_row(database, track_row)
                tracks_created += 1

                create_lineage_id = _stable_id("lin", f"create:{track_id}")
                if repository.fetch_lineage_row(database, create_lineage_id) is None:
                    repository.insert_lineage_event(
                        database,
                        lineage_id=create_lineage_id,
                        event_kind="create",
                        primary_track_id=track_id,
                        secondary_track_id=None,
                        detection_ids=[i.detection_id for i in items],
                        previous_snapshot={"tracks": {}, "detections": {}},
                        new_snapshot={
                            "tracks": {track_id: track_row},
                            "detections": {i.detection_id: track_id for i in items},
                        },
                        reverted_lineage_id=None,
                        actor=actor_clean,
                        reason=f"ontology_sync:{batch_id}",
                        confidence=avg_confidence,
                        created_at=synced_at,
                        schema_version=ONTOLOGY_SCHEMA_VERSION,
                    )

            # 寫入新偵測（original_track_id 僅於建立時寫入，永不覆寫）
            for item in items:
                database.execute(
                    "INSERT INTO detections ("
                    "detection_id, raw_id, source, station, position_at, position_at_ms,"
                    " received_at, age_s, lat, lon, sog, cog, confidence,"
                    " original_track_id, current_track_id, emitter_id, mmsi,"
                    " created_at, schema_version"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item.detection_id,
                        item.raw_id,
                        item.source,
                        item.station,
                        item.position_at,
                        item.position_at_ms,
                        item.received_at,
                        item.age_s,
                        item.lat,
                        item.lon,
                        item.sog,
                        item.cog,
                        item.confidence,
                        track_id,
                        track_id,
                        item.emitter_id,
                        item.mmsi,
                        synced_at,
                        ONTOLOGY_SCHEMA_VERSION,
                    ),
                )
                detections_created += 1

            # 若航跡已存在，待偵測寫入後再依完整偵測集合更新統計與不確定性橢圓
            if existing_track is not None:
                all_det_rows = repository.fetch_track_detection_rows(database, track_id)
                all_points = [(float(r["lat"]), float(r["lon"])) for r in all_det_rows]
                all_rf_unc = repository.fetch_rf_uncertainties_for_detections(
                    database, [str(r["raw_id"]) for r in all_det_rows]
                )
                updated_ellipse = compute_uncertainty_ellipse(
                    all_points, rf_uncertainties_m=all_rf_unc
                )
                newest = all_det_rows[-1]
                updated_row = dict(existing_track)
                updated_row["vessel_mmsi"] = existing_track["vessel_mmsi"] or vessel_mmsi
                updated_row["emitter_id"] = existing_track["emitter_id"] or emitter_id
                updated_row["last_lat"] = float(newest["lat"])
                updated_row["last_lon"] = float(newest["lon"])
                updated_row["last_sog"] = newest["sog"]
                updated_row["last_cog"] = newest["cog"]
                updated_row["last_position_at"] = str(newest["position_at"])
                updated_row["last_position_at_ms"] = int(newest["position_at_ms"])
                updated_row["last_source"] = str(newest["source"])
                updated_row["last_station"] = newest["station"]
                updated_row["last_age_s"] = newest["age_s"]
                updated_row["uncertainty_semi_major_m"] = updated_ellipse.semi_major_m
                updated_row["uncertainty_semi_minor_m"] = updated_ellipse.semi_minor_m
                updated_row["uncertainty_bearing_deg"] = updated_ellipse.bearing_deg
                updated_row["updated_at"] = synced_at
                repository.update_track_row(database, updated_row)
                tracks_updated += 1

            # 針對同時具備船舶 MMSI 與 RF 射頻特徵之關聯產生建議（不覆寫既有人工決定）
            track_snapshot = repository.fetch_track_row(database, track_id)
            assoc_mmsi = (
                str(track_snapshot["vessel_mmsi"])
                if track_snapshot and track_snapshot["vessel_mmsi"] is not None
                else vessel_mmsi
            )
            matched_emitters = {
                i.emitter_id: i
                for i in items
                if i.emitter_id is not None and assoc_mmsi is not None
            }
            for emt_id, evidence_det in sorted(matched_emitters.items()):
                assoc_id = _stable_id("asc", f"{track_id}:{assoc_mmsi}:{emt_id}")
                if repository.fetch_association_row(database, assoc_id) is not None:
                    continue
                evidence_payload = {
                    "batch_id": batch_id,
                    "detection_id": evidence_det.detection_id,
                    "raw_id": evidence_det.raw_id,
                    "correlation_id": evidence_det.correlation_id,
                    "source": evidence_det.source,
                    "station": evidence_det.station,
                    "position_at": evidence_det.position_at,
                    "age_s": evidence_det.age_s,
                }
                database.execute(
                    "INSERT INTO track_associations ("
                    "association_id, track_id, vessel_mmsi, emitter_id, status,"
                    " confidence, reason, evidence_json, proposed_by, proposed_at,"
                    " decided_by, decided_at, decision_reason, schema_version"
                    ") VALUES (?, ?, ?, ?, 'suggested', ?, ?, ?, ?, ?, NULL, NULL, NULL, ?)",
                    (
                        assoc_id,
                        track_id,
                        assoc_mmsi,
                        emt_id,
                        evidence_det.confidence if evidence_det.confidence is not None else 0.5,
                        evidence_det.correlation_reason or "co-located AIS+RF emitter suggestion",
                        json.dumps(
                            evidence_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                        ),
                        actor_clean,
                        synced_at,
                        ONTOLOGY_SCHEMA_VERSION,
                    ),
                )
                associations_created += 1

        # 將批次中尚未連結航跡的事件關聯至其錨點偵測的現行航跡
        events_linked = 0
        event_rows = database.fetch_all(
            "SELECT e.event_id, d.current_track_id"
            " FROM events e"
            " JOIN detections d ON d.raw_id = e.anchor_raw_id"
            " WHERE e.batch_id = ? AND e.track_id IS NULL AND d.current_track_id IS NOT NULL",
            (batch_id,),
        )
        for ev in event_rows:
            changed = database.execute(
                "UPDATE events SET track_id = ? WHERE event_id = ? AND track_id IS NULL",
                (str(ev["current_track_id"]), str(ev["event_id"])),
            )
            events_linked += changed

    return SyncResult(
        batch_id=batch_id,
        emitters_created=emitters_created,
        stations_upserted=stations_upserted,
        detections_created=detections_created,
        tracks_created=tracks_created,
        tracks_updated=tracks_updated,
        associations_created=associations_created,
        events_linked=events_linked,
    )
