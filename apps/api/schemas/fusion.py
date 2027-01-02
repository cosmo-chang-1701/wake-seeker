"""M6 融合特徵字典、基線評估、軌跡預測與風險評分之嚴格 API Schema。"""

import math

from pydantic import BaseModel, ConfigDict, Field, field_validator

from api.fusion.features import DataMode, FeatureGroup, FeatureMode
from api.fusion.models import ErrorType, SplitMode
from api.fusion.risk import RiskLevel


class FeatureDefinitionResponse(BaseModel):
    name: str
    group: FeatureGroup
    description: str
    unit: str
    missing_strategy: str
    leakage_risk: str
    ais_only_eligible: bool


class FeatureDictionaryResponse(BaseModel):
    feature_version: str
    full_feature_names: list[str]
    ais_only_feature_names: list[str]
    rf_feature_names: list[str]
    features: list[FeatureDefinitionResponse]


class EvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    split_mode: SplitMode = "by_vessel"
    mode: FeatureMode = "full"
    seed: int = Field(default=42, ge=0, le=1_000_000)
    sample_count: int = Field(default=240, ge=20, le=2000)
    test_fraction: float = Field(default=0.3, ge=0.05, le=0.95)
    fp_cost: float = Field(default=1.0, ge=0.0, le=1000.0)
    fn_cost: float = Field(default=2.0, ge=0.0, le=1000.0)
    l2_lambda: float = Field(default=0.05, ge=0.0, le=10.0)
    learning_rate: float = Field(default=0.2, ge=0.0, le=2.0)
    epochs: int = Field(default=250, ge=10, le=2000)

    @field_validator("test_fraction")
    @classmethod
    def _validate_test_fraction(cls, value: float) -> float:
        if not math.isfinite(value) or not (0.05 < value < 0.95):
            raise ValueError("test_fraction 必須為嚴格介於 0.05 與 0.95 之間的有限數值")
        return value

    @field_validator("fp_cost", "fn_cost", "learning_rate")
    @classmethod
    def _validate_positive(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("此欄位必須為大於 0 的有限數值")
        return value

    @field_validator("l2_lambda")
    @classmethod
    def _validate_non_negative(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("l2_lambda 必須為非負有限數值")
        return value


class ConfusionMatrixResponse(BaseModel):
    tp: int
    fp: int
    fn: int
    tn: int
    total: int
    precision: float
    recall: float
    f1: float
    accuracy: float


class ModelContractResponse(BaseModel):
    model_name: str
    model_version: str
    feature_version: str
    mode: FeatureMode
    feature_names: list[str]
    means: list[float]
    stds: list[float]
    weights: list[float]
    bias: float
    threshold: float
    data_mode: DataMode


class FailureCaseResponse(BaseModel):
    sample_id: str
    mmsi: str
    error_type: ErrorType
    actual_label: int
    predicted_label: int
    probability: float
    scenario_tag: str


class ModelEvaluationResponse(BaseModel):
    contract: ModelContractResponse
    confusion: ConfusionMatrixResponse
    failure_cases: list[FailureCaseResponse]
    sample_count: int


class ComparisonReportResponse(BaseModel):
    dataset_is_synthetic: bool
    split_mode: SplitMode
    mode: FeatureMode
    seed: int
    train_size: int
    test_size: int
    fp_cost: float
    fn_cost: float
    threshold: float
    logistic: ModelEvaluationResponse
    rule_baseline: ModelEvaluationResponse
    limitations: list[str]


class PredictTrackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    sog_kn: float = Field(ge=0.0, le=100.0)
    cog_deg: float = Field(ge=0.0, le=360.0)
    position_at: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=64)
    station: str | None = Field(default=None, max_length=64)
    age_s: float | None = Field(default=None, ge=0.0)
    uncertainty_m: float = Field(default=300.0, ge=0.0, le=100_000.0)
    track_id: str | None = Field(default=None, max_length=64)
    mmsi: str | None = Field(default=None, max_length=32)
    horizons_s: list[int] = Field(default_factory=lambda: [300, 900, 1800], min_length=1, max_length=12)
    speed_sigma_kn: float = Field(default=1.5, ge=0.0, le=30.0)
    drift_sigma_m_per_min: float = Field(default=40.0, ge=0.0, le=1000.0)
    now: str | None = Field(default=None, max_length=64)
    coasting_threshold_s: float = Field(default=1800.0, ge=0.0, le=86_400.0)
    persist: bool = False

    @field_validator("coasting_threshold_s")
    @classmethod
    def _validate_coasting_threshold(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("coasting_threshold_s 必須為大於 0 的有限數值")
        return value


class PredictionPointResponse(BaseModel):
    horizon_s: int
    predicted_lat: float
    predicted_lon: float
    semi_major_m: float
    semi_minor_m: float
    bearing_deg: float


class CoastingAssessmentResponse(BaseModel):
    is_coasting: bool
    gap_s: float
    coasting_threshold_s: float
    projected_lat: float
    projected_lon: float
    uncertainty_radius_m: float
    reacquisition_recommendations: list[str]


class PredictTrackResponse(BaseModel):
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    track_id: str | None
    mmsi: str | None
    predictions: list[PredictionPointResponse]
    coasting: CoastingAssessmentResponse | None
    persisted_prediction_ids: list[str]


class FusionFeatureValues(BaseModel):
    """具名特徵輸入模型，確保 OpenAPI 契約完全定型（零 additionalProperties: true）。"""

    model_config = ConfigDict(extra="forbid")

    sog_kn: float | None = None
    speed_delta_kn: float | None = None
    course_change_deg: float | None = None
    dwell_minutes: float | None = None
    distance_to_shore_km: float | None = None
    rf_signal_dbm: float | None = None
    rf_detection_count: float | None = None
    rf_uncertainty_m: float | None = None
    rf_fingerprint_similarity: float | None = None
    station_health_score: float | None = None
    ais_gap_minutes: float | None = None
    hour_sin: float | None = None
    hour_cos: float | None = None
    position_age_s: float | None = None
    is_official_source: float | None = None
    rf_missing: float | None = None


class AnalyzeRiskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    features: FusionFeatureValues
    rf_available: bool
    data_mode: DataMode
    source: str = Field(min_length=1, max_length=64)
    station: str | None = Field(default=None, max_length=64)
    position_at: str = Field(min_length=1, max_length=64)
    age_s: float | None = Field(default=None, ge=0.0)
    track_id: str | None = Field(default=None, max_length=64)
    mmsi: str | None = Field(default=None, max_length=32)
    fp_cost: float = Field(default=1.0, ge=0.0, le=1000.0)
    fn_cost: float = Field(default=2.0, ge=0.0, le=1000.0)
    high_margin: float = Field(default=0.2, ge=0.0, le=0.5)
    persist: bool = False

    @field_validator("fp_cost", "fn_cost")
    @classmethod
    def _validate_costs(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("成本參數必須為大於 0 的有限數值")
        return value


class ContributingFactorResponse(BaseModel):
    factor: str
    value: float | None
    weight: float
    contribution: float
    note: str


class RiskAssessmentResponse(BaseModel):
    risk_score: float
    risk_level: RiskLevel
    threshold_used: float
    confidence: float
    contributing_factors: list[ContributingFactorResponse]
    model_name: str
    model_version: str
    feature_version: str
    mode: FeatureMode
    data_mode: DataMode
    rf_available: bool
    rf_missing: float
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    performance_claim_allowed: bool
    disclaimer: str
    input_hash: str
    inference_id: str | None
    feature_record_id: str | None


class InferenceRecordResponse(BaseModel):
    inference_id: str
    model_name: str
    model_version: str
    feature_version: str
    mode: FeatureMode
    data_mode: DataMode
    rf_available: bool
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    input_hash: str
    risk_score: float
    risk_level: RiskLevel
    threshold_used: float
    confidence: float
    performance_claim_allowed: bool
    disclaimer: str
    contributing_factors: list[ContributingFactorResponse]
    inferred_at: str
