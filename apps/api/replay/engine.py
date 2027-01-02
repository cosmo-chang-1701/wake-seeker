"""M8 確定性情境重播引擎（串接偵測 -> 融合 -> 事件 -> 處置 -> 行動方案 -> 結案）。"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Final, Literal

from api.fusion.dataset import LabeledSample, generate_synthetic_samples, split_by_vessel
from api.fusion.models import (
    RiskScoringModel,
    RuleBasedRiskModel,
    cost_adjusted_threshold,
    train_logistic_baseline,
)
from api.pipeline.timeutil import format_ms
from api.replay.metrics import (
    FreshnessLayer,
    LayeredMetrics,
    ReplayObservation,
    SourceLayer,
    classify_freshness_layer,
    compute_group_metrics,
    compute_layered_metrics,
    format_evaluation_markdown,
)
from api.workflow.coa import ActionType, CoaWeights, recommend_action_plans
from api.workflow.state_machine import Severity

StepKind = Literal["detection", "fusion", "event", "disposition", "action_plan", "closure"]

_DEFAULT_SOURCE: Final = "synthetic"
_HIGH_MARGIN: Final[float] = 0.2
_ADOPTION_MIN_SCORE: Final[float] = 0.45
_SECONDS_PER_MINUTE: Final[float] = 60.0
_MIN_THRESHOLD: Final[float] = 0.05
_MAX_THRESHOLD: Final[float] = 0.95


@dataclass(frozen=True)
class ReplayStep:
    """單一重播生命周期步驟。"""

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


@dataclass(frozen=True)
class ReplayThresholds:
    """重播使用之成本權重與風險分類閾值。"""

    fp_cost: float
    fn_cost: float
    risk_threshold: float


@dataclass(frozen=True)
class ReplayReport:
    """完整且可確定性重現的情境重播報告。"""

    seed: int
    is_synthetic: bool
    source: str
    model_name: str
    model_version: str
    feature_version: str
    thresholds: ReplayThresholds
    total_steps: int
    steps: tuple[ReplayStep, ...]
    overall_metrics: LayeredMetrics
    by_source: tuple[LayeredMetrics, ...]
    by_freshness: tuple[LayeredMetrics, ...]
    limitations: tuple[str, ...]
    report_markdown: str
    report_hash: str


def _metrics_payload(metrics: LayeredMetrics) -> dict[str, str | int | float | bool | None]:
    return {
        "layer_key": metrics.layer_key,
        "sample_count": metrics.sample_count,
        "tp": metrics.tp,
        "fp": metrics.fp,
        "fn": metrics.fn,
        "tn": metrics.tn,
        "precision": metrics.precision,
        "recall": metrics.recall,
        "f1": metrics.f1,
        "mean_detection_latency_s": metrics.mean_detection_latency_s,
        "mean_human_confirm_time_s": metrics.mean_human_confirm_time_s,
        "coa_adoption_rate": metrics.coa_adoption_rate,
        "mean_closure_time_s": metrics.mean_closure_time_s,
        "performance_claim_allowed": metrics.performance_claim_allowed,
    }


def _compute_report_hash(
    *,
    seed: int,
    source: str,
    model_name: str,
    model_version: str,
    feature_version: str,
    thresholds: ReplayThresholds,
    overall_metrics: LayeredMetrics,
    by_source: tuple[LayeredMetrics, ...],
    by_freshness: tuple[LayeredMetrics, ...],
    steps: tuple[ReplayStep, ...],
) -> str:
    payload = {
        "seed": seed,
        "source": source,
        "model_name": model_name,
        "model_version": model_version,
        "feature_version": feature_version,
        "thresholds": {
            "fp_cost": round(thresholds.fp_cost, 6),
            "fn_cost": round(thresholds.fn_cost, 6),
            "risk_threshold": round(thresholds.risk_threshold, 6),
        },
        "overall_metrics": _metrics_payload(overall_metrics),
        "by_source": [_metrics_payload(m) for m in by_source],
        "by_freshness": [_metrics_payload(m) for m in by_freshness],
        "steps": [
            {
                "seq": s.seq,
                "step_kind": s.step_kind,
                "timestamp": s.timestamp,
                "source": s.source,
                "station": s.station,
                "position_at": s.position_at,
                "age_s": s.age_s,
                "source_layer": s.source_layer,
                "freshness_layer": s.freshness_layer,
                "summary": s.summary,
            }
            for s in steps
        ],
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _severity_for_probability(prob: float, threshold: float) -> Severity:
    high_cutoff = min(_MAX_THRESHOLD, threshold + _HIGH_MARGIN)
    if prob >= high_cutoff:
        return "high"
    if prob >= threshold:
        return "medium"
    return "low"


def _validate_threshold(threshold: float) -> float:
    if isinstance(threshold, bool) or not math.isfinite(threshold):
        raise ValueError("threshold 必須為有限數值")
    return min(_MAX_THRESHOLD, max(_MIN_THRESHOLD, float(threshold)))


def _replay_on_split(
    *,
    test_samples: list[LabeledSample],
    model: RiskScoringModel,
    risk_threshold: float,
    coa_weights: CoaWeights,
    record_steps: bool = True,
) -> tuple[list[ReplayObservation], list[ReplayStep], ActionType]:
    """於給定測試切分上確定性執行六階段生命週期重播。"""
    observations: list[ReplayObservation] = []
    steps: list[ReplayStep] = []
    seq = 0
    action_counts: dict[ActionType, int] = {}

    for sample in test_samples:
        rec = sample.record
        freshness = classify_freshness_layer(rec.age_s)
        base_ms = sample.event_time_ms
        prob = round(model.predict_probability(rec), 6)
        predicted_positive = prob >= risk_threshold
        severity = _severity_for_probability(prob, risk_threshold)

        # 以確定性偏移計算偵測延遲與人工確認時間（不存取系統時鐘）
        det_latency_s = round((rec.age_s if rec.age_s is not None else 0.0) * 0.25 + 15.0, 2)
        confirm_s = round(
            60.0 + (40.0 if severity == "low" else 25.0 if severity == "medium" else 15.0)
            + (10.0 if freshness != "live" else 0.0),
            2,
        )

        plans = recommend_action_plans(severity, weights=coa_weights)
        top_plan = plans[0]
        action_counts[top_plan.action_type] = action_counts.get(top_plan.action_type, 0) + 1

        plan_proposed = predicted_positive
        plan_adopted = predicted_positive and (
            top_plan.total_score >= _ADOPTION_MIN_SCORE or severity == "high"
        )
        closure_s: float | None = None
        if plan_proposed:
            effect_s = top_plan.time_to_effect_min * _SECONDS_PER_MINUTE
            closure_s = round(det_latency_s + confirm_s + (effect_s if plan_adopted else 180.0), 2)

        observations.append(
            ReplayObservation(
                obs_id=sample.sample_id,
                source_layer="synthetic",
                freshness_layer=freshness,
                data_mode="synthetic",
                source=rec.source,
                station=rec.station,
                position_at=rec.position_at,
                age_s=rec.age_s,
                actual_positive=(sample.label == 1),
                predicted_positive=predicted_positive,
                detection_latency_s=det_latency_s,
                human_confirm_time_s=confirm_s,
                plan_proposed=plan_proposed,
                plan_adopted=plan_adopted,
                closure_time_s=closure_s,
            )
        )

        if record_steps:
            stage_items: tuple[tuple[StepKind, int, str], ...] = (
                (
                    "detection",
                    0,
                    f"觀測 {sample.sample_id}（mmsi={sample.mmsi}, scenario={sample.scenario_tag}）",
                ),
                (
                    "fusion",
                    5_000,
                    f"模型 {model.contract.model_name} 風險機率={prob:.4f}（閾值={risk_threshold:.4f}）",
                ),
                (
                    "event",
                    int(det_latency_s * 1000),
                    (
                        f"候選事件判定={'異常' if predicted_positive else '常態'} "
                        f"severity={severity}"
                    ),
                ),
                (
                    "disposition",
                    int((det_latency_s + confirm_s) * 1000),
                    f"人工確認完成（模擬耗時={confirm_s:.1f}s，時效={freshness}）",
                ),
                (
                    "action_plan",
                    int((det_latency_s + confirm_s + 5.0) * 1000),
                    (
                        f"最高分方案={top_plan.action_type} score={top_plan.total_score:.4f} "
                        f"adopted={plan_adopted}"
                        if plan_proposed
                        else f"無須提案（維持監控，最高參考方案={top_plan.action_type}）"
                    ),
                ),
                (
                    "closure",
                    int((closure_s if closure_s is not None else det_latency_s + confirm_s + 10.0) * 1000),
                    (
                        f"案件結案（模擬總耗時={closure_s:.1f}s）"
                        if closure_s is not None
                        else "常態結案（無異常事件）"
                    ),
                ),
            )
            for kind, offset_ms, summary in stage_items:
                seq += 1
                steps.append(
                    ReplayStep(
                        seq=seq,
                        step_kind=kind,
                        timestamp=format_ms(base_ms + offset_ms),
                        source=rec.source,
                        station=rec.station,
                        position_at=rec.position_at,
                        age_s=rec.age_s,
                        source_layer="synthetic",
                        freshness_layer=freshness,
                        summary=summary,
                    )
                )

    dominant_action: ActionType = "continue_monitoring"
    if action_counts:
        dominant_action = max(
            action_counts.items(), key=lambda item: (item[1], item[0])
        )[0]
    return observations, steps, dominant_action


def run_scenario_replay(
    seed: int = 42,
    *,
    sample_count: int = 120,
    fp_cost: float = 1.0,
    fn_cost: float = 2.0,
    coa_weights: CoaWeights | None = None,
    use_ml: bool = True,
) -> ReplayReport:
    """執行確定性合成情境重播並回傳含分層指標與 Markdown 摘要之完整報告。"""
    if isinstance(sample_count, bool) or sample_count < 10:
        raise ValueError("sample_count 至少需為 10")
    risk_threshold = _validate_threshold(cost_adjusted_threshold(fp_cost, fn_cost))
    active_weights = coa_weights if coa_weights is not None else CoaWeights()

    dataset = generate_synthetic_samples(seed=seed, count=sample_count, include_rf=True)
    train_samples, test_samples = split_by_vessel(dataset, test_fraction=0.3, seed=seed)

    model: RiskScoringModel
    if use_ml:
        model = train_logistic_baseline(train_samples, mode="full", threshold=risk_threshold)
    else:
        model = RuleBasedRiskModel(
            mode="full", threshold=risk_threshold, data_mode="synthetic"
        )

    observations, steps_list, _ = _replay_on_split(
        test_samples=test_samples,
        model=model,
        risk_threshold=risk_threshold,
        coa_weights=active_weights,
        record_steps=True,
    )
    steps = tuple(steps_list)
    overall_metrics = compute_group_metrics("overall", observations)
    by_source = compute_layered_metrics(observations, layer_by="source")
    by_freshness = compute_layered_metrics(observations, layer_by="freshness")
    thresholds = ReplayThresholds(
        fp_cost=round(fp_cost, 6),
        fn_cost=round(fn_cost, 6),
        risk_threshold=round(risk_threshold, 6),
    )
    limitations: tuple[str, ...] = (
        "本重播報告完全基於合成資料集（is_synthetic=True），不得宣稱為真實海域偵測效能。",
        "真實即時（live）分層因缺乏 ground truth 對帳，performance_claim_allowed 一律為 False。",
        "人工確認與結案時間為確定性模擬值，僅供比較模型、閾值與 COA 權重之相對影響。",
        "本系統定位為純民用海事態勢感知與異常研判輔助平台。",
    )
    report_hash = _compute_report_hash(
        seed=seed,
        source=_DEFAULT_SOURCE,
        model_name=model.contract.model_name,
        model_version=model.contract.model_version,
        feature_version=model.contract.feature_version,
        thresholds=thresholds,
        overall_metrics=overall_metrics,
        by_source=by_source,
        by_freshness=by_freshness,
        steps=steps,
    )

    draft = ReplayReport(
        seed=seed,
        is_synthetic=True,
        source=_DEFAULT_SOURCE,
        model_name=model.contract.model_name,
        model_version=model.contract.model_version,
        feature_version=model.contract.feature_version,
        thresholds=thresholds,
        total_steps=len(steps),
        steps=steps,
        overall_metrics=overall_metrics,
        by_source=by_source,
        by_freshness=by_freshness,
        limitations=limitations,
        report_markdown="",
        report_hash=report_hash,
    )
    markdown = format_evaluation_markdown(draft)
    return ReplayReport(
        seed=draft.seed,
        is_synthetic=draft.is_synthetic,
        source=draft.source,
        model_name=draft.model_name,
        model_version=draft.model_version,
        feature_version=draft.feature_version,
        thresholds=draft.thresholds,
        total_steps=draft.total_steps,
        steps=draft.steps,
        overall_metrics=draft.overall_metrics,
        by_source=draft.by_source,
        by_freshness=draft.by_freshness,
        limitations=draft.limitations,
        report_markdown=markdown,
        report_hash=draft.report_hash,
    )
