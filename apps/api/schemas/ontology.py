"""M5 本體層、航跡、系譜稽核與 AIS↔RF 關聯建議之 API Schema。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from api.ontology.models import (
    AssetAvailability,
    AssetType,
    AssociationDecision,
    AssociationStatus,
    LineageEventKind,
    TrackStatus,
)
from api.pipeline.messages import is_storable_text

_REASON_MAX_LENGTH = 500
_ACTOR_MAX_LENGTH = 120


def _validate_storable_text(value: str) -> str:
    if not is_storable_text(value):
        raise ValueError("文字不得含 NUL 或落單 surrogate")
    return value


class UncertaintyEllipseResponse(BaseModel):
    semi_major_m: float
    semi_minor_m: float
    bearing_deg: float


class TrackSummaryResponse(BaseModel):
    track_id: str
    status: TrackStatus
    vessel_mmsi: str | None
    emitter_id: str | None
    last_lat: float
    last_lon: float
    last_sog: float | None
    last_cog: float | None
    last_position_at: str
    last_position_at_ms: int
    last_source: str
    last_station: str | None
    last_age_s: float | None
    uncertainty_ellipse: UncertaintyEllipseResponse
    confidence: float
    created_by: str
    created_at: str
    updated_at: str
    reason: str
    merged_into_track_id: str | None
    schema_version: int
    detection_count: int


class DetectionItemResponse(BaseModel):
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
    original_track_id: str | None
    current_track_id: str | None
    emitter_id: str | None
    mmsi: str | None
    created_at: str
    schema_version: int


class LinkedEventItemResponse(BaseModel):
    event_id: str
    event_type: str
    status: str
    started_at: str
    ended_at: str
    lat: float | None
    lon: float | None
    confidence: float | None
    is_current: bool


class LineageEventResponse(BaseModel):
    lineage_id: str
    event_kind: LineageEventKind
    primary_track_id: str
    secondary_track_id: str | None
    detection_ids: list[str]
    previous_snapshot: dict[str, object]
    new_snapshot: dict[str, object]
    reverted_lineage_id: str | None
    actor: str
    reason: str
    confidence: float | None
    created_at: str
    schema_version: int


class AssociationResponse(BaseModel):
    association_id: str
    track_id: str
    vessel_mmsi: str | None
    emitter_id: str | None
    status: AssociationStatus
    confidence: float
    reason: str
    evidence: dict[str, object]
    proposed_by: str
    proposed_at: str
    decided_by: str | None
    decided_at: str | None
    decision_reason: str | None
    schema_version: int


class EmitterResponse(BaseModel):
    emitter_id: str
    fingerprint_id: str
    freq_band_mhz: str | None
    feature_version: str
    schema_version: int
    created_at: str
    created_by: str


class AssetResponse(BaseModel):
    asset_id: str
    name: str
    asset_type: AssetType
    availability: AssetAvailability
    lat: float | None
    lon: float | None
    synthetic_cost: float
    is_synthetic: bool
    updated_at: str
    schema_version: int


class TimelineEntryResponse(BaseModel):
    entry_kind: Literal["detection", "lineage", "association", "event"]
    timestamp: str
    summary: str
    source: str | None
    station: str | None
    position_at: str | None
    age_s: float | None
    actor: str | None
    reference_id: str
    details: dict[str, object]


class TrackDetailResponse(BaseModel):
    track: TrackSummaryResponse
    uncertainty_ellipse: UncertaintyEllipseResponse
    detections: list[DetectionItemResponse]
    events: list[LinkedEventItemResponse]
    associations: list[AssociationResponse]
    lineage: list[LineageEventResponse]


class TrackTimelineResponse(BaseModel):
    track_id: str
    items: list[TimelineEntryResponse]
    total: int


class OntologySyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(pattern=r"^batch-[0-9a-f]{16}$")
    reference_now: str | None = Field(default=None, max_length=64)
    actor: str = Field(default="operator:ontology_sync", min_length=1, max_length=_ACTOR_MAX_LENGTH)

    @field_validator("actor")
    @classmethod
    def _clean_actor(cls, value: str) -> str:
        cleaned = _validate_storable_text(value).strip()
        if not cleaned:
            raise ValueError("actor 不可為空白")
        return cleaned


class OntologySyncResponse(BaseModel):
    batch_id: str
    emitters_created: int
    stations_upserted: int
    detections_created: int
    tracks_created: int
    tracks_updated: int
    associations_created: int
    events_linked: int
    schema_version: int


class TrackStatusChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_status: TrackStatus
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("actor", "reason")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _validate_storable_text(value)


class TrackStatusChangeResponse(BaseModel):
    track: TrackSummaryResponse
    lineage: LineageEventResponse


class TrackMergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary_track_id: str = Field(pattern=r"^trk-[0-9a-f]{16}$")
    secondary_track_id: str = Field(pattern=r"^trk-[0-9a-f]{16}$")
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("actor", "reason")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _validate_storable_text(value)


class TrackMergeResponse(BaseModel):
    primary_track: TrackSummaryResponse
    secondary_track: TrackSummaryResponse
    lineage: LineageEventResponse


class TrackSplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detection_ids: list[Annotated[str, Field(pattern=r"^det-[0-9a-f]{16}$")]] = Field(
        min_length=1, max_length=5000
    )
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("actor", "reason")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _validate_storable_text(value)


class TrackSplitResponse(BaseModel):
    source_track: TrackSummaryResponse
    new_track: TrackSummaryResponse
    lineage: LineageEventResponse


class LineageRevertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)

    @field_validator("actor", "reason")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _validate_storable_text(value)


class AssociationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: AssociationDecision
    actor: str = Field(min_length=1, max_length=_ACTOR_MAX_LENGTH)
    reason: str = Field(min_length=1, max_length=_REASON_MAX_LENGTH)

    @field_validator("actor", "reason")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _validate_storable_text(value)
