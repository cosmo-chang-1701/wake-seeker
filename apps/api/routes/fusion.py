"""M6 融合特徵字典、基線評估、短期軌跡預測、風險評分與推論稽核端點。"""

import json
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query

from api.db import Database
from api.dependencies import get_database
from api.errors import ApiError, error_responses
from api.fusion import (
    AIS_ONLY_FEATURE_NAMES,
    FEATURE_DICTIONARY,
    FEATURE_VERSION,
    FULL_FEATURE_NAMES,
    RF_FEATURE_NAMES,
    DataMode,
    FeatureMode,
    ModelEvaluation,
    RiskConfig,
    RiskLevel,
    TrackFixInput,
    assess_coasting,
    assess_risk,
    build_feature_record,
    predict_track_positions,
    run_comparison_evaluation,
)
from api.fusion import repository
from api.schemas.common import ItemList
from api.schemas.fusion import (
    AnalyzeRiskRequest,
    CoastingAssessmentResponse,
    ComparisonReportResponse,
    ConfusionMatrixResponse,
    ContributingFactorResponse,
    EvaluateRequest,
    FailureCaseResponse,
    FeatureDefinitionResponse,
    FeatureDictionaryResponse,
    InferenceRecordResponse,
    ModelContractResponse,
    ModelEvaluationResponse,
    PredictionPointResponse,
    PredictTrackRequest,
    PredictTrackResponse,
    RiskAssessmentResponse,
)

router = APIRouter()

_DatabaseDependency = Annotated[Database, Depends(get_database, scope="function")]
_MAX_OFFSET = 2**63 - 1
_PageLimit = Annotated[int, Query(ge=1, le=1000)]
_PageOffset = Annotated[int, Query(ge=0, le=_MAX_OFFSET)]


def _to_evaluation_response(evaluation: ModelEvaluation) -> ModelEvaluationResponse:
    cm = evaluation.confusion
    contract = evaluation.contract
    return ModelEvaluationResponse(
        contract=ModelContractResponse(
            model_name=contract.model_name,
            model_version=contract.model_version,
            feature_version=contract.feature_version,
            mode=contract.mode,
            feature_names=list(contract.feature_names),
            means=list(contract.means),
            stds=list(contract.stds),
            weights=list(contract.weights),
            bias=contract.bias,
            threshold=contract.threshold,
            data_mode=contract.data_mode,
        ),
        confusion=ConfusionMatrixResponse(
            tp=cm.tp,
            fp=cm.fp,
            fn=cm.fn,
            tn=cm.tn,
            total=cm.total,
            precision=round(cm.precision, 6),
            recall=round(cm.recall, 6),
            f1=round(cm.f1, 6),
            accuracy=round(cm.accuracy, 6),
        ),
        failure_cases=[
            FailureCaseResponse(
                sample_id=case.sample_id,
                mmsi=case.mmsi,
                error_type=case.error_type,
                actual_label=case.actual_label,
                predicted_label=case.predicted_label,
                probability=case.probability,
                scenario_tag=case.scenario_tag,
            )
            for case in evaluation.failure_cases
        ],
        sample_count=evaluation.sample_count,
    )


@router.get(
    "/fusion/feature-dictionary",
    response_model=FeatureDictionaryResponse,
    responses=error_responses("host_not_allowed", "internal_error"),
)
def get_feature_dictionary() -> FeatureDictionaryResponse:
    return FeatureDictionaryResponse(
        feature_version=FEATURE_VERSION,
        full_feature_names=list(FULL_FEATURE_NAMES),
        ais_only_feature_names=list(AIS_ONLY_FEATURE_NAMES),
        rf_feature_names=list(RF_FEATURE_NAMES),
        features=[
            FeatureDefinitionResponse(
                name=defn.name,
                group=defn.group,
                description=defn.description,
                unit=defn.unit,
                missing_strategy=defn.missing_strategy,
                leakage_risk=defn.leakage_risk,
                ais_only_eligible=defn.ais_only_eligible,
            )
            for defn in FEATURE_DICTIONARY
        ],
    )


@router.post(
    "/fusion/evaluate",
    response_model=ComparisonReportResponse,
    responses=error_responses("host_not_allowed", "invalid_request", "internal_error"),
)
def evaluate_fusion_baselines(request: EvaluateRequest) -> ComparisonReportResponse:
    try:
        report = run_comparison_evaluation(
            split_mode=request.split_mode,
            mode=request.mode,
            seed=request.seed,
            sample_count=request.sample_count,
            test_fraction=request.test_fraction,
            fp_cost=request.fp_cost,
            fn_cost=request.fn_cost,
            l2_lambda=request.l2_lambda,
            learning_rate=request.learning_rate,
            epochs=request.epochs,
        )
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from None

    return ComparisonReportResponse(
        dataset_is_synthetic=report.dataset_is_synthetic,
        split_mode=report.split_mode,
        mode=report.mode,
        seed=report.seed,
        train_size=report.train_size,
        test_size=report.test_size,
        fp_cost=report.fp_cost,
        fn_cost=report.fn_cost,
        threshold=round(report.threshold, 6),
        logistic=_to_evaluation_response(report.logistic),
        rule_baseline=_to_evaluation_response(report.rule_baseline),
        limitations=list(report.limitations),
    )


@router.post(
    "/fusion/predict-track",
    response_model=PredictTrackResponse,
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def predict_track(
    request: PredictTrackRequest,
    database: _DatabaseDependency,
) -> PredictTrackResponse:
    fix = TrackFixInput(
        lat=request.lat,
        lon=request.lon,
        sog_kn=request.sog_kn,
        cog_deg=request.cog_deg,
        position_at=request.position_at,
        source=request.source,
        station=request.station,
        age_s=request.age_s,
        uncertainty_m=request.uncertainty_m,
        track_id=request.track_id,
        mmsi=request.mmsi,
    )
    try:
        points = predict_track_positions(
            fix,
            horizons_s=request.horizons_s,
            speed_sigma_kn=request.speed_sigma_kn,
            drift_sigma_m_per_min=request.drift_sigma_m_per_min,
        )
        coasting = (
            assess_coasting(
                fix,
                now=request.now,
                coasting_threshold_s=request.coasting_threshold_s,
                speed_sigma_kn=request.speed_sigma_kn,
                drift_sigma_m_per_min=request.drift_sigma_m_per_min,
            )
            if request.now is not None
            else None
        )
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from None

    persisted_ids: list[str] = []
    if request.persist:
        with database.transaction():
            persisted_ids = repository.save_prediction_points(
                database,
                fix,
                points,
                is_coasting=coasting.is_coasting if coasting is not None else False,
            )

    return PredictTrackResponse(
        source=fix.source,
        station=fix.station,
        position_at=fix.position_at,
        age_s=fix.age_s,
        track_id=fix.track_id,
        mmsi=fix.mmsi,
        predictions=[
            PredictionPointResponse(
                horizon_s=pt.horizon_s,
                predicted_lat=pt.predicted_lat,
                predicted_lon=pt.predicted_lon,
                semi_major_m=pt.semi_major_m,
                semi_minor_m=pt.semi_minor_m,
                bearing_deg=pt.bearing_deg,
            )
            for pt in points
        ],
        coasting=(
            CoastingAssessmentResponse(
                is_coasting=coasting.is_coasting,
                gap_s=coasting.gap_s,
                coasting_threshold_s=coasting.coasting_threshold_s,
                projected_lat=coasting.projected_lat,
                projected_lon=coasting.projected_lon,
                uncertainty_radius_m=coasting.uncertainty_radius_m,
                reacquisition_recommendations=list(coasting.reacquisition_recommendations),
            )
            if coasting is not None
            else None
        ),
        persisted_prediction_ids=persisted_ids,
    )


@router.post(
    "/fusion/analyze-risk",
    response_model=RiskAssessmentResponse,
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def analyze_risk(
    request: AnalyzeRiskRequest,
    database: _DatabaseDependency,
) -> RiskAssessmentResponse:
    raw_features = request.features.model_dump()
    try:
        record = build_feature_record(
            raw_features,
            rf_available=request.rf_available,
            data_mode=request.data_mode,
            source=request.source,
            station=request.station,
            position_at=request.position_at,
            age_s=request.age_s,
            track_id=request.track_id,
            mmsi=request.mmsi,
        )
        assessment = assess_risk(
            record,
            config=RiskConfig(
                fp_cost=request.fp_cost,
                fn_cost=request.fn_cost,
                high_margin=request.high_margin,
            ),
        )
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc)) from None

    inference_id: str | None = None
    feature_record_id: str | None = None
    if request.persist:
        with database.transaction():
            feature_record_id = repository.save_feature_record(database, record)
            inference_id = repository.save_inference_record(database, assessment)

    return RiskAssessmentResponse(
        risk_score=assessment.risk_score,
        risk_level=assessment.risk_level,
        threshold_used=assessment.threshold_used,
        confidence=assessment.confidence,
        contributing_factors=[
            ContributingFactorResponse(
                factor=item.factor,
                value=item.value,
                weight=item.weight,
                contribution=item.contribution,
                note=item.note,
            )
            for item in assessment.contributing_factors
        ],
        model_name=assessment.model_name,
        model_version=assessment.model_version,
        feature_version=assessment.feature_version,
        mode=assessment.mode,
        data_mode=assessment.data_mode,
        rf_available=assessment.rf_available,
        rf_missing=record.rf_missing,
        source=assessment.source,
        station=assessment.station,
        position_at=assessment.position_at,
        age_s=assessment.age_s,
        performance_claim_allowed=assessment.performance_claim_allowed,
        disclaimer=assessment.disclaimer,
        input_hash=assessment.input_hash,
        inference_id=inference_id,
        feature_record_id=feature_record_id,
    )


@router.get(
    "/fusion/inferences",
    response_model=ItemList[InferenceRecordResponse],
    responses=error_responses(
        "host_not_allowed", "invalid_request", "internal_error", "database_unavailable"
    ),
)
def list_inferences(
    database: _DatabaseDependency,
    limit: _PageLimit = 100,
    offset: _PageOffset = 0,
) -> ItemList[InferenceRecordResponse]:
    rows, total = repository.list_inference_records(database, limit=limit, offset=offset)
    items: list[InferenceRecordResponse] = []
    for row in rows:
        explanation = json.loads(str(row["explanation_json"]))
        raw_factors = explanation.get("contributing_factors", [])
        factors = [
            ContributingFactorResponse(
                factor=str(item["factor"]),
                value=float(item["value"]) if item["value"] is not None else None,
                weight=float(item["weight"]),
                contribution=float(item["contribution"]),
                note=str(item["note"]),
            )
            for item in raw_factors
        ]
        items.append(
            InferenceRecordResponse(
                inference_id=str(row["inference_id"]),
                model_name=str(row["model_name"]),
                model_version=str(row["model_version"]),
                feature_version=str(row["feature_version"]),
                mode=cast(FeatureMode, str(row["mode"])),
                data_mode=cast(DataMode, str(row["data_mode"])),
                rf_available=bool(row["rf_available"]),
                source=str(row["source"]),
                station=str(row["station"]) if row["station"] is not None else None,
                position_at=str(row["position_at"]),
                age_s=float(row["age_s"]) if row["age_s"] is not None else None,
                input_hash=str(row["input_hash"]),
                risk_score=float(row["risk_score"]),
                risk_level=cast(RiskLevel, str(row["risk_level"])),
                threshold_used=float(row["threshold_used"]),
                confidence=float(row["confidence"]),
                performance_claim_allowed=bool(row["performance_claim_allowed"]),
                disclaimer=str(explanation.get("disclaimer", "")),
                contributing_factors=factors,
                inferred_at=str(row["inferred_at"]),
            )
        )
    return ItemList(items=items, total=total)
