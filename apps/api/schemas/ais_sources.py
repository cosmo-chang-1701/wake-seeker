"""AIS 資料來源狀態、全球覆蓋網格、具名海域與切換稽核之唯讀 Schema。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from api.ais_sources.coverage import CoverageType
from api.pipeline.events import EventType


class SourceCatalogItem(BaseModel):
    source_name: str
    coverage_type: CoverageType
    implemented: bool
    configured: bool
    requires_credentials: bool
    license_name: str
    attribution: str
    limitations: str


class AisSourcesStatusResponse(BaseModel):
    mode: Literal["synthetic", "live"]
    is_synthetic: bool
    region_id: str
    region_label: str
    merge_mode: bool
    rf_available: bool
    available_event_types: list[EventType]
    unavailable_event_types: list[EventType]
    unavailable_notice: str | None
    sources: list[SourceCatalogItem]


class CoverageCellItem(BaseModel):
    cell_id: str
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float
    has_coverage: bool
    best_source_type: CoverageType | None
    candidate_sources: list[str]


class AisCoverageResponse(BaseModel):
    step_deg: float
    total_cells: int
    covered_cells: int
    uncovered_cells: int
    cells: list[CoverageCellItem]


class RegionItem(BaseModel):
    region_id: str
    label: str
    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float
    description: str


class AisRegionsResponse(BaseModel):
    items: list[RegionItem]
    total: int


class SwitchAuditItem(BaseModel):
    timestamp: str
    region_key: str
    previous_source: str | None
    new_source: str | None
    reason: str
    consecutive_recovery_hits: int
    total_records: int | None
    live_count: int | None
    stale_count: int | None
    expired_count: int | None
    fresh_ratio: float | None
    http_status: int | None
    failure_reasons: list[str]


class AisModeAuditItem(BaseModel):
    audit_id: str
    action: Literal["mode_changed", "permission_denied"]
    actor: str
    actor_role: str
    previous_mode: Literal["synthetic", "live"] | None
    new_mode: Literal["synthetic", "live"]
    reason: str
    created_at: str


class AisAuditResponse(BaseModel):
    items: list[SwitchAuditItem]
    total: int
    mode_audit: list[AisModeAuditItem] = Field(default_factory=list)


class AisModeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["synthetic", "live"]
    actor: str = Field(default="web-user", min_length=1, max_length=128)
    reason: str = Field(default="", max_length=500)


class AisModeUpdateResponse(BaseModel):
    mode: Literal["synthetic", "live"]
    is_synthetic: bool
    previous_mode: Literal["synthetic", "live"] | None
    updated_by: str
    updated_role: str
    reason: str
    updated_at: str
    rf_available: bool
    available_event_types: list[EventType]
    unavailable_event_types: list[EventType]
    unavailable_notice: str | None
