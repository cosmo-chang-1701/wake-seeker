"""M8 情境重播、分層評估、A/B 比較與統一 RBAC 稽核查詢之嚴格 API Schema。"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.replay.ab_compare import AbKind
from api.replay.audit_masking import MaskingLevel
from api.replay.engine import StepKind
from api.replay.metrics import FreshnessLayer, SourceLayer
from api.workflow.rbac import RbacRole


class CoaWeightsReplayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coverage_weight: float = Field(default=0.35, ge=0.0, le=100.0)
    speed_weight: float = Field(default=0.25, ge=0.0, le=100.0)
    cost_weight: float = Field(default=0.20, ge=0.0, le=100.0)
    risk_weight: float = Field(default=0.20, ge=0.0, le=100.0)

    @field_validator("coverage_weight", "speed_weight", "cost_weight", "risk_weight")
    @classmethod
    def _finite_non_negative(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("權重必須為非負有限數值")
        return value

    @model_validator(mode="after")
    def _positive_sum(self) -> CoaWeightsReplayInput:
        total = (
            self.coverage_weight
            + self.speed_weight
            + self.cost_weight
            + self.risk_weight
        )
        if not math.isfinite(total) or total <= 0.0:
            raise ValueError("權重總和必須大於 0")
        return self


class ReplayRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    sample_count: int = Field(default=120, ge=10, le=1000)
    fp_cost: float = Field(default=1.0, ge=0.01, le=1000.0)
    fn_cost: float = Field(default=2.0, ge=0.01, le=1000.0)
    use_ml: bool = True
    coa_weights: CoaWeightsReplayInput | None = None

    @field_validator("fp_cost", "fn_cost")
    @classmethod
    def _finite_positive(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("成本參數必須為大於 0 的有限數值")
        return value


class ReplayThresholdsResponse(BaseModel):
    fp_cost: float
    fn_cost: float
    risk_threshold: float


class LayeredMetricsResponse(BaseModel):
    layer_key: str
    sample_count: int
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float
    mean_detection_latency_s: float | None
    mean_human_confirm_time_s: float | None
    coa_adoption_rate: float | None
    mean_closure_time_s: float | None
    performance_claim_allowed: bool


class ReplayStepResponse(BaseModel):
    seq: int
    step_kind: StepKind
    timestamp: str
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    source_layer: SourceLayer
    freshness_layer: FreshnessLayer
    summary: str


class ReplayReportResponse(BaseModel):
    seed: int
    is_synthetic: bool
    source: str
    model_name: str
    model_version: str
    feature_version: str
    thresholds: ReplayThresholdsResponse
    total_steps: int
    steps: list[ReplayStepResponse]
    overall_metrics: LayeredMetricsResponse
    by_source: list[LayeredMetricsResponse]
    by_freshness: list[LayeredMetricsResponse]
    limitations: list[str]
    report_markdown: str
    report_hash: str


class AbCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    sample_count: int = Field(default=120, ge=10, le=1000)
    threshold_a: float = Field(default=0.35, ge=0.05, le=0.95)
    threshold_b: float = Field(default=0.65, ge=0.05, le=0.95)
    coa_weights_a: CoaWeightsReplayInput | None = None
    coa_weights_b: CoaWeightsReplayInput | None = None

    @field_validator("threshold_a", "threshold_b")
    @classmethod
    def _finite_threshold(cls, value: float) -> float:
        if not math.isfinite(value) or not 0.05 <= value <= 0.95:
            raise ValueError("閾值必須介於 0.05 與 0.95 之間")
        return value


class AbVariantResultResponse(BaseModel):
    variant_name: str
    kind: AbKind
    precision: float
    recall: float
    f1: float
    fp: int
    fn: int
    coa_adoption_rate: float | None
    top_action_type: str
    mean_closure_time_s: float | None
    report_hash: str


class AbCompareReportResponse(BaseModel):
    seed: int
    is_synthetic: bool
    sample_count: int
    test_size: int
    variants: list[AbVariantResultResponse]
    winner_by_f1: str
    summary: str


class UnifiedAuditEventResponse(BaseModel):
    audit_key: str
    table_name: str
    record_id: str
    action: str
    actor: str
    actor_role: str | None
    note_or_reason: str
    reference_id: str | None
    timestamp: str
    masking_level: MaskingLevel


class UnifiedAuditListResponse(BaseModel):
    items: list[UnifiedAuditEventResponse]
    total: int
    effective_role: RbacRole
    masking_level: MaskingLevel
