"""M5 本體層、航跡狀態機、可逆系譜稽核與 AIS↔RF 關聯建議端點。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import error_responses
from api.ontology import (
    AssociationStatus,
    AssetView,
    AssociationView,
    DetectionView,
    EmitterView,
    LineageEventView,
    LinkedEventView,
    TrackStatus,
    TrackSummary,
    decide_association,
    get_track_detail,
    get_track_timeline,
    merge_tracks,
    revert_lineage_event,
    split_track,
    sync_batch_ontology,
    transition_track_status,
)
from api.ontology import repository
from api.schemas.common import ItemList
from api.schemas.ontology import (
    AssetResponse,
    AssociationDecisionRequest,
    AssociationEvidenceResponse,
    AssociationResponse,
    DetectionItemResponse,
    EmitterResponse,
    LineageEventResponse,
    LineageRevertRequest,
    LinkedEventItemResponse,
    OntologySyncRequest,
    OntologySyncResponse,
    TimelineEntryDetailsResponse,
    TimelineEntryResponse,
    TrackDetailResponse,
    TrackMergeRequest,
    TrackMergeResponse,
    TrackSplitRequest,
    TrackSplitResponse,
    TrackStatusChangeRequest,
    TrackStatusChangeResponse,
    TrackSummaryResponse,
    TrackTimelineResponse,
    UncertaintyEllipseResponse,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_TrackId = Annotated[str, Path(pattern=r"^trk-[0-9a-f]{16}$")]
_LineageId = Annotated[str, Path(pattern=r"^lin-[0-9a-f]{16}$")]
_AssociationId = Annotated[str, Path(pattern=r"^asc-[0-9a-f]{16}$")]
_MAX_OFFSET = 2**63 - 1
_PageLimit = Annotated[int, Query(ge=1, le=1000)]
_PageOffset = Annotated[int, Query(ge=0, le=_MAX_OFFSET)]


def _to_track_response(track: TrackSummary) -> TrackSummaryResponse:
    ellipse = UncertaintyEllipseResponse(
        semi_major_m=track.uncertainty.semi_major_m,
        semi_minor_m=track.uncertainty.semi_minor_m,
        bearing_deg=track.uncertainty.bearing_deg,
    )
    return TrackSummaryResponse(
        track_id=track.track_id,
        status=track.status,
        vessel_mmsi=track.vessel_mmsi,
        emitter_id=track.emitter_id,
        last_lat=track.last_lat,
        last_lon=track.last_lon,
        last_sog=track.last_sog,
        last_cog=track.last_cog,
        last_position_at=track.last_position_at,
        last_position_at_ms=track.last_position_at_ms,
        last_source=track.last_source,
        last_station=track.last_station,
        last_age_s=track.last_age_s,
        uncertainty_ellipse=ellipse,
        confidence=track.confidence,
        created_by=track.created_by,
        created_at=track.created_at,
        updated_at=track.updated_at,
        reason=track.reason,
        merged_into_track_id=track.merged_into_track_id,
        schema_version=track.schema_version,
        detection_count=track.detection_count,
    )


def _to_detection_response(det: DetectionView) -> DetectionItemResponse:
    return DetectionItemResponse(
        detection_id=det.detection_id,
        raw_id=det.raw_id,
        source=det.source,
        station=det.station,
        position_at=det.position_at,
        position_at_ms=det.position_at_ms,
        received_at=det.received_at,
        age_s=det.age_s,
        lat=det.lat,
        lon=det.lon,
        sog=det.sog,
        cog=det.cog,
        confidence=det.confidence,
        original_track_id=det.original_track_id,
        current_track_id=det.current_track_id,
        emitter_id=det.emitter_id,
        mmsi=det.mmsi,
        created_at=det.created_at,
        schema_version=det.schema_version,
    )


def _to_event_response(ev: LinkedEventView) -> LinkedEventItemResponse:
    return LinkedEventItemResponse(
        event_id=ev.event_id,
        event_type=ev.event_type,
        status=ev.status,
        started_at=ev.started_at,
        ended_at=ev.ended_at,
        lat=ev.lat,
        lon=ev.lon,
        confidence=ev.confidence,
        is_current=ev.is_current,
    )


def _to_lineage_response(lin: LineageEventView) -> LineageEventResponse:
    return LineageEventResponse.model_validate(
        {
            "lineage_id": lin.lineage_id,
            "event_kind": lin.event_kind,
            "primary_track_id": lin.primary_track_id,
            "secondary_track_id": lin.secondary_track_id,
            "detection_ids": list(lin.detection_ids),
            "previous_snapshot": lin.previous_snapshot,
            "new_snapshot": lin.new_snapshot,
            "reverted_lineage_id": lin.reverted_lineage_id,
            "actor": lin.actor,
            "reason": lin.reason,
            "confidence": lin.confidence,
            "created_at": lin.created_at,
            "schema_version": lin.schema_version,
        }
    )


def _to_association_response(assoc: AssociationView) -> AssociationResponse:
    return AssociationResponse(
        association_id=assoc.association_id,
        track_id=assoc.track_id,
        vessel_mmsi=assoc.vessel_mmsi,
        emitter_id=assoc.emitter_id,
        status=assoc.status,
        confidence=assoc.confidence,
        reason=assoc.reason,
        evidence=AssociationEvidenceResponse.model_validate(assoc.evidence),
        proposed_by=assoc.proposed_by,
        proposed_at=assoc.proposed_at,
        decided_by=assoc.decided_by,
        decided_at=assoc.decided_at,
        decision_reason=assoc.decision_reason,
        schema_version=assoc.schema_version,
    )


def _to_emitter_response(emitter: EmitterView) -> EmitterResponse:
    return EmitterResponse(
        emitter_id=emitter.emitter_id,
        fingerprint_id=emitter.fingerprint_id,
        freq_band_mhz=emitter.freq_band_mhz,
        feature_version=emitter.feature_version,
        schema_version=emitter.schema_version,
        created_at=emitter.created_at,
        created_by=emitter.created_by,
    )


def _to_asset_response(asset: AssetView) -> AssetResponse:
    return AssetResponse(
        asset_id=asset.asset_id,
        name=asset.name,
        asset_type=asset.asset_type,
        availability=asset.availability,
        lat=asset.lat,
        lon=asset.lon,
        synthetic_cost=asset.synthetic_cost,
        is_synthetic=asset.is_synthetic,
        updated_at=asset.updated_at,
        schema_version=asset.schema_version,
    )


@router.post(
    "/ontology/sync",
    responses=error_responses(
        "host_not_allowed",
        "batch_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def sync_ontology(
    database: _DatabaseDependency, request: OntologySyncRequest
) -> OntologySyncResponse:
    result = sync_batch_ontology(
        database,
        request.batch_id,
        reference_now=request.reference_now,
        actor=request.actor,
    )
    return OntologySyncResponse(
        batch_id=result.batch_id,
        emitters_created=result.emitters_created,
        stations_upserted=result.stations_upserted,
        detections_created=result.detections_created,
        tracks_created=result.tracks_created,
        tracks_updated=result.tracks_updated,
        associations_created=result.associations_created,
        events_linked=result.events_linked,
        schema_version=result.schema_version,
    )


@router.get(
    "/ontology/tracks",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_ontology_tracks(
    database: _DatabaseDependency,
    status: TrackStatus | None = None,
    include_closed: bool = False,
    limit: _PageLimit = 200,
    offset: _PageOffset = 0,
) -> ItemList[TrackSummaryResponse]:
    with database.snapshot():
        items, total = repository.list_tracks(
            database,
            status=status,
            include_closed=include_closed,
            limit=limit,
            offset=offset,
        )
    return ItemList[TrackSummaryResponse](
        items=[_to_track_response(item) for item in items],
        total=total,
    )


@router.post(
    "/ontology/tracks/merge",
    responses=error_responses(
        "host_not_allowed",
        "track_not_found",
        "ontology_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def merge_ontology_tracks(
    database: _DatabaseDependency, request: TrackMergeRequest
) -> TrackMergeResponse:
    primary, secondary, lineage = merge_tracks(
        database,
        request.primary_track_id,
        request.secondary_track_id,
        actor=request.actor,
        reason=request.reason,
        confidence=request.confidence,
    )
    return TrackMergeResponse(
        primary_track=_to_track_response(primary),
        secondary_track=_to_track_response(secondary),
        lineage=_to_lineage_response(lineage),
    )


@router.get(
    "/ontology/tracks/{track_id}",
    responses=error_responses(
        "host_not_allowed",
        "track_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_ontology_track(
    database: _DatabaseDependency, track_id: _TrackId
) -> TrackDetailResponse:
    with database.snapshot():
        detail = get_track_detail(database, track_id)
    track_resp = _to_track_response(detail.track)
    return TrackDetailResponse(
        track=track_resp,
        uncertainty_ellipse=track_resp.uncertainty_ellipse,
        detections=[_to_detection_response(d) for d in detail.detections],
        events=[_to_event_response(e) for e in detail.events],
        associations=[_to_association_response(a) for a in detail.associations],
        lineage=[_to_lineage_response(lin) for lin in detail.lineage],
    )


@router.get(
    "/ontology/tracks/{track_id}/timeline",
    responses=error_responses(
        "host_not_allowed",
        "track_not_found",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def get_ontology_track_timeline(
    database: _DatabaseDependency, track_id: _TrackId
) -> TrackTimelineResponse:
    with database.snapshot():
        entries = get_track_timeline(database, track_id)
    return TrackTimelineResponse(
        track_id=track_id,
        items=[
            TimelineEntryResponse(
                entry_kind=e.entry_kind,
                timestamp=e.timestamp,
                summary=e.summary,
                source=e.source,
                station=e.station,
                position_at=e.position_at,
                age_s=e.age_s,
                actor=e.actor,
                reference_id=e.reference_id,
                details=TimelineEntryDetailsResponse.model_validate(e.details),
            )
            for e in entries
        ],
        total=len(entries),
    )


@router.post(
    "/ontology/tracks/{track_id}/status",
    responses=error_responses(
        "host_not_allowed",
        "track_not_found",
        "invalid_track_transition",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def change_ontology_track_status(
    database: _DatabaseDependency,
    track_id: _TrackId,
    request: TrackStatusChangeRequest,
) -> TrackStatusChangeResponse:
    track, lineage = transition_track_status(
        database,
        track_id,
        request.new_status,
        actor=request.actor,
        reason=request.reason,
        confidence=request.confidence,
    )
    return TrackStatusChangeResponse(
        track=_to_track_response(track),
        lineage=_to_lineage_response(lineage),
    )


@router.post(
    "/ontology/tracks/{track_id}/split",
    responses=error_responses(
        "host_not_allowed",
        "track_not_found",
        "ontology_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def split_ontology_track(
    database: _DatabaseDependency,
    track_id: _TrackId,
    request: TrackSplitRequest,
) -> TrackSplitResponse:
    source_track, new_track, lineage = split_track(
        database,
        track_id,
        request.detection_ids,
        actor=request.actor,
        reason=request.reason,
        confidence=request.confidence,
    )
    return TrackSplitResponse(
        source_track=_to_track_response(source_track),
        new_track=_to_track_response(new_track),
        lineage=_to_lineage_response(lineage),
    )


@router.post(
    "/ontology/lineage/{lineage_id}/revert",
    responses=error_responses(
        "host_not_allowed",
        "lineage_event_not_found",
        "ontology_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def revert_ontology_lineage(
    database: _DatabaseDependency,
    lineage_id: _LineageId,
    request: LineageRevertRequest,
) -> LineageEventResponse:
    reverted = revert_lineage_event(
        database,
        lineage_id,
        actor=request.actor,
        reason=request.reason,
    )
    return _to_lineage_response(reverted)


@router.get(
    "/ontology/associations",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_ontology_associations(
    database: _DatabaseDependency,
    status: AssociationStatus | None = None,
    track_id: Annotated[str | None, Query(pattern=r"^trk-[0-9a-f]{16}$")] = None,
    limit: _PageLimit = 200,
    offset: _PageOffset = 0,
) -> ItemList[AssociationResponse]:
    with database.snapshot():
        items, total = repository.list_associations(
            database, status=status, track_id=track_id, limit=limit, offset=offset
        )
    return ItemList[AssociationResponse](
        items=[_to_association_response(item) for item in items],
        total=total,
    )


@router.post(
    "/ontology/associations/{association_id}/decision",
    responses=error_responses(
        "host_not_allowed",
        "association_not_found",
        "ontology_conflict",
        "invalid_request",
        "internal_error",
        "database_unavailable",
    ),
)
def decide_ontology_association(
    database: _DatabaseDependency,
    association_id: _AssociationId,
    request: AssociationDecisionRequest,
) -> AssociationResponse:
    decided = decide_association(
        database,
        association_id,
        request.decision,
        actor=request.actor,
        reason=request.reason,
    )
    return _to_association_response(decided)


@router.get(
    "/ontology/emitters",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_ontology_emitters(
    database: _DatabaseDependency,
    limit: _PageLimit = 200,
    offset: _PageOffset = 0,
) -> ItemList[EmitterResponse]:
    with database.snapshot():
        items, total = repository.list_emitters(database, limit=limit, offset=offset)
    return ItemList[EmitterResponse](
        items=[_to_emitter_response(item) for item in items],
        total=total,
    )


@router.get(
    "/ontology/assets",
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_ontology_assets(
    database: _DatabaseDependency,
    limit: _PageLimit = 200,
    offset: _PageOffset = 0,
) -> ItemList[AssetResponse]:
    with database.snapshot():
        items, total = repository.list_assets(database, limit=limit, offset=offset)
    return ItemList[AssetResponse](
        items=[_to_asset_response(item) for item in items],
        total=total,
    )
