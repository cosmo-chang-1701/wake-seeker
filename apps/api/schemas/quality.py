"""品質報告的 Schema，欄位對齊 quality.py 與 reconcile.py 的輸出。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from api.pipeline.events import EventType
from api.schemas.common import SourceName


class SourceCounts(BaseModel):
    received: int
    unique: int
    duplicate: int
    late_arrival: int
    missing_value: int
    quarantined: int
    time_corrected: int
    format_normalized: int
    valid: int
    balanced: bool


class ConfidenceCounts(BaseModel):
    high: int
    medium: int
    low: int


class AvailableCorrelation(BaseModel):
    status: Literal["available"]
    success_rate: float | None
    evaluated: int
    matched: int
    unmatched: int
    levels: ConfidenceCounts
    events: dict[EventType, int]
    reason: None


class UnavailableCorrelation(BaseModel):
    status: Literal["not_available"]
    success_rate: None
    reason: str


class ReconciliationItem(BaseModel):
    source: str
    metric: str
    expected: int
    actual: int
    difference: int
    matched: bool
    missing_samples: list[str]
    unexpected_samples: list[str]


class ReconciliationEvent(BaseModel):
    injection: EventType
    injected: int
    detected: int | None
    difference: int | None


class Reconciliation(BaseModel):
    status: Literal["matched", "mismatched", "no_ground_truth"]
    seed: int | None
    items: list[ReconciliationItem]
    events: list[ReconciliationEvent]
    unreadable_files: list[str]


class QualityReport(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    batch_id: str
    content_sha256: str
    synthetic: bool
    data_mode: Literal["synthetic", "live"] = "synthetic"
    rf_available: bool = True
    unavailable_event_types: list[EventType] = Field(default_factory=list)
    stale_count: int = 0
    expired_count: int = 0
    sources: dict[SourceName, SourceCounts]
    total: SourceCounts
    correlation: Annotated[
        AvailableCorrelation | UnavailableCorrelation, Field(discriminator="status")
    ]
    reconciliation: Reconciliation
