"""M8 三維度確定性 A/B 比較（規則 vs ML、閾值 A vs B、COA 權重 A vs B）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Final, Literal

from api.fusion.dataset import LabeledSample, generate_synthetic_samples, split_by_vessel
from api.fusion.models import (
    RiskScoringModel,
    RuleBasedRiskModel,
    cost_adjusted_threshold,
    train_logistic_baseline,
)
from api.replay.engine import _replay_on_split, _validate_threshold
from api.replay.metrics import compute_group_metrics
from api.workflow.coa import CoaWeights

AbKind = Literal["rule_vs_ml", "threshold", "coa_weights"]

# 兩組預設權重刻意凸顯覆蓋率優先與低成本／高速度優先之差異
_DEFAULT_COA_WEIGHTS_A: Final[CoaWeights] = CoaWeights(
    coverage_weight=0.65,
    speed_weight=0.15,
    cost_weight=0.05,
    risk_weight=0.15,
)
_DEFAULT_COA_WEIGHTS_B: Final[CoaWeights] = CoaWeights(
    coverage_weight=0.10,
    speed_weight=0.25,
    cost_weight=0.45,
    risk_weight=0.20,
)


@dataclass(frozen=True)
class AbVariantResult:
    """單一 A/B 變體評估結果。"""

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


@dataclass(frozen=True)
class AbCompareReport:
    """同切分三維度 A/B 比較報告。"""

    seed: int
    is_synthetic: bool
    sample_count: int
    test_size: int
    variants: tuple[AbVariantResult, ...]
    winner_by_f1: str
    summary: str


def _evaluate_variant(
    *,
    variant_name: str,
    kind: AbKind,
    seed: int,
    test_samples: list[LabeledSample],
    model: RiskScoringModel,
    risk_threshold: float,
    coa_weights: CoaWeights,
) -> AbVariantResult:
    observations, _, dominant_action = _replay_on_split(
        test_samples=test_samples,
        model=model,
        risk_threshold=risk_threshold,
        coa_weights=coa_weights,
        record_steps=False,
    )
    metrics = compute_group_metrics(variant_name, observations)
    payload = {
        "seed": seed,
        "variant_name": variant_name,
        "kind": kind,
        "model_name": model.contract.model_name,
        "model_version": model.contract.model_version,
        "risk_threshold": round(risk_threshold, 6),
        "coa_weights": coa_weights.normalized().to_dict(),
        "precision": metrics.precision,
        "recall": metrics.recall,
        "f1": metrics.f1,
        "fp": metrics.fp,
        "fn": metrics.fn,
        "coa_adoption_rate": metrics.coa_adoption_rate,
        "top_action_type": dominant_action,
        "mean_closure_time_s": metrics.mean_closure_time_s,
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return AbVariantResult(
        variant_name=variant_name,
        kind=kind,
        precision=metrics.precision,
        recall=metrics.recall,
        f1=metrics.f1,
        fp=metrics.fp,
        fn=metrics.fn,
        coa_adoption_rate=metrics.coa_adoption_rate,
        top_action_type=dominant_action,
        mean_closure_time_s=metrics.mean_closure_time_s,
        report_hash=digest,
    )


def run_ab_comparison(
    seed: int = 42,
    *,
    sample_count: int = 120,
    threshold_a: float = 0.35,
    threshold_b: float = 0.65,
    coa_weights_a: CoaWeights | None = None,
    coa_weights_b: CoaWeights | None = None,
) -> AbCompareReport:
    """於完全相同且無船隻洩漏之測試切分上比較三組 A/B 變體。"""
    if isinstance(sample_count, bool) or sample_count < 10:
        raise ValueError("sample_count 至少需為 10")
    cutoff_a = _validate_threshold(threshold_a)
    cutoff_b = _validate_threshold(threshold_b)
    base_threshold = cost_adjusted_threshold(1.0, 2.0)
    weights_a = coa_weights_a if coa_weights_a is not None else _DEFAULT_COA_WEIGHTS_A
    weights_b = coa_weights_b if coa_weights_b is not None else _DEFAULT_COA_WEIGHTS_B

    dataset = generate_synthetic_samples(seed=seed, count=sample_count, include_rf=True)
    train_samples, test_samples = split_by_vessel(dataset, test_fraction=0.3, seed=seed)

    logistic_model = train_logistic_baseline(
        train_samples, mode="full", threshold=base_threshold
    )
    rule_model = RuleBasedRiskModel(
        mode="full", threshold=base_threshold, data_mode="synthetic"
    )

    variants: tuple[AbVariantResult, ...] = (
        _evaluate_variant(
            variant_name="rule_baseline",
            kind="rule_vs_ml",
            seed=seed,
            test_samples=test_samples,
            model=rule_model,
            risk_threshold=base_threshold,
            coa_weights=CoaWeights(),
        ),
        _evaluate_variant(
            variant_name="ml_logistic",
            kind="rule_vs_ml",
            seed=seed,
            test_samples=test_samples,
            model=logistic_model,
            risk_threshold=base_threshold,
            coa_weights=CoaWeights(),
        ),
        _evaluate_variant(
            variant_name=f"threshold_{cutoff_a:.2f}",
            kind="threshold",
            seed=seed,
            test_samples=test_samples,
            model=logistic_model,
            risk_threshold=cutoff_a,
            coa_weights=CoaWeights(),
        ),
        _evaluate_variant(
            variant_name=f"threshold_{cutoff_b:.2f}",
            kind="threshold",
            seed=seed,
            test_samples=test_samples,
            model=logistic_model,
            risk_threshold=cutoff_b,
            coa_weights=CoaWeights(),
        ),
        _evaluate_variant(
            variant_name="coa_weights_a",
            kind="coa_weights",
            seed=seed,
            test_samples=test_samples,
            model=logistic_model,
            risk_threshold=base_threshold,
            coa_weights=weights_a,
        ),
        _evaluate_variant(
            variant_name="coa_weights_b",
            kind="coa_weights",
            seed=seed,
            test_samples=test_samples,
            model=logistic_model,
            risk_threshold=base_threshold,
            coa_weights=weights_b,
        ),
    )

    best = max(variants, key=lambda v: (v.f1, -v.fp, -v.fn, v.variant_name))
    summary = (
        f"已完成同切分三維度 A/B 比較（合成資料，seed={seed}，test_size={len(test_samples)}）；"
        f"F1 最佳變體：{best.variant_name}（F1={best.f1:.4f}，FP={best.fp}，FN={best.fn}）；"
        f"COA 權重 A 主推 {variants[4].top_action_type}，權重 B 主推 {variants[5].top_action_type}。"
    )
    return AbCompareReport(
        seed=seed,
        is_synthetic=True,
        sample_count=sample_count,
        test_size=len(test_samples),
        variants=variants,
        winner_by_f1=best.variant_name,
        summary=summary,
    )
