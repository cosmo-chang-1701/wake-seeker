"""M6 可解釋風險評分、成本權重閾值與真實模式誠實聲明。"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Final, Literal

from api.fusion.features import (
    FEATURE_BY_NAME,
    DataMode,
    FeatureMode,
    FeatureRecord,
)
from api.fusion.models import RiskScoringModel, RuleBasedRiskModel, cost_adjusted_threshold

RiskLevel = Literal["low", "medium", "high"]

_HIGH_LEVEL_CAP: Final = 0.95
_MIN_CONFIDENCE: Final = 0.1
_MAX_CONFIDENCE: Final = 0.99
_NO_RF_CONFIDENCE_PENALTY: Final = 0.18
_MISSING_FEATURE_PENALTY: Final = 0.04
_STALE_AGE_THRESHOLD_S: Final = 900.0
_STALE_CONFIDENCE_PENALTY: Final = 0.10

_LIVE_MODE_DISCLAIMER: Final = (
    "真實模式無 ground truth 對帳，不可宣稱偵測效能指標；本分數僅供民用海事輔助研判。"
)
_SYNTHETIC_MODE_DISCLAIMER: Final = (
    "合成模式基準評估輸出，不代表真實海域觀測或實際偵測效能。"
)
_AIS_ONLY_SUFFIX: Final = "（目前為 ais_only 無 RF 降級模式，未填入任何合成 RF 訊號）"


@dataclass(frozen=True)
class ContributingFactor:
    factor: str
    value: float | None
    weight: float
    contribution: float
    note: str


@dataclass(frozen=True)
class RiskConfig:
    fp_cost: float = 1.0
    fn_cost: float = 2.0
    high_margin: float = 0.2


@dataclass(frozen=True)
class RiskAssessment:
    risk_score: float
    risk_level: RiskLevel
    threshold_used: float
    confidence: float
    contributing_factors: tuple[ContributingFactor, ...]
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
    performance_claim_allowed: bool
    disclaimer: str
    input_hash: str


def compute_input_hash(
    record: FeatureRecord,
    *,
    model_name: str,
    model_version: str,
    fp_cost: float,
    fn_cost: float,
    mode: FeatureMode | None = None,
) -> str:
    """產生確定性輸入雜湊，確保同輸入與同模型版本可精確對帳。"""
    effective_mode = record.mode if mode is None else mode
    payload = {
        "model_name": model_name,
        "model_version": model_version,
        "feature_version": record.feature_version,
        "mode": effective_mode,
        "data_mode": record.data_mode,
        "rf_available": record.rf_available,
        "source": record.source,
        "station": record.station,
        "position_at": record.position_at,
        "age_s": record.age_s,
        "fp_cost": round(fp_cost, 6),
        "fn_cost": round(fn_cost, 6),
        "features": {key: record.features.get(key) for key in sorted(record.features)},
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _factor_note(name: str, value: float | None, contribution: float) -> str:
    label = FEATURE_BY_NAME[name].description
    if value is None:
        return f"{label}缺漏，未參與推論偏移"
    if abs(contribution) < 1e-4:
        return f"{label}（{round(value, 3)}）對風險分數影響輕微"
    direction = "拉高風險" if contribution > 0 else "降低風險"
    return f"{label}（{round(value, 3)}）{direction}"


def _compute_confidence(record: FeatureRecord, active_names: tuple[str, ...]) -> float:
    missing_count = sum(1 for name in active_names if record.features.get(name) is None)
    confidence = _MAX_CONFIDENCE - missing_count * _MISSING_FEATURE_PENALTY
    if not record.rf_available:
        confidence -= _NO_RF_CONFIDENCE_PENALTY
    if record.age_s is not None and record.age_s > _STALE_AGE_THRESHOLD_S:
        confidence -= _STALE_CONFIDENCE_PENALTY
    return round(min(_MAX_CONFIDENCE, max(_MIN_CONFIDENCE, confidence)), 4)


def assess_risk(
    record: FeatureRecord,
    *,
    config: RiskConfig = RiskConfig(),
    model: RiskScoringModel | None = None,
) -> RiskAssessment:
    """計算具貢獻因子說明、成本閾值與資料誠實聲明之風險評估結果。"""
    if (
        isinstance(config.high_margin, bool)
        or not isinstance(config.high_margin, (int, float))
        or not math.isfinite(config.high_margin)
        or config.high_margin < 0.0
    ):
        raise ValueError("high_margin 必須為非負有限數值")
    threshold_used = cost_adjusted_threshold(config.fp_cost, config.fn_cost)

    active_model: RiskScoringModel = (
        RuleBasedRiskModel(
            mode=record.mode,
            threshold=threshold_used,
            data_mode=record.data_mode,
        )
        if model is None
        else model
    )
    if record.feature_version != active_model.contract.feature_version:
        raise ValueError(
            f"特徵版本不相容：輸入 {record.feature_version}，"
            f"模型預期 {active_model.contract.feature_version}"
        )
    if active_model.contract.mode == "full" and not record.rf_available:
        raise ValueError(
            "rf_available=False 之資料不可輸入 full 模式模型；請使用 ais_only 模型"
        )

    score = round(active_model.predict_probability(record), 6)
    high_threshold = min(_HIGH_LEVEL_CAP, threshold_used + config.high_margin)
    if score >= high_threshold:
        level: RiskLevel = "high"
    elif score >= threshold_used:
        level = "medium"
    else:
        level = "low"

    raw_contributions = active_model.explain_linear_contributions(record)
    factors = [
        ContributingFactor(
            factor=name,
            value=raw_val,
            weight=round(weight, 6),
            contribution=round(contribution, 6),
            note=_factor_note(name, raw_val, contribution),
        )
        for name, raw_val, weight, contribution in raw_contributions
    ]
    factors.sort(key=lambda item: (-abs(item.contribution), item.factor))

    performance_claim_allowed = record.data_mode == "synthetic"
    base_disclaimer = (
        _SYNTHETIC_MODE_DISCLAIMER if performance_claim_allowed else _LIVE_MODE_DISCLAIMER
    )
    disclaimer = base_disclaimer + (_AIS_ONLY_SUFFIX if not record.rf_available else "")

    input_hash = compute_input_hash(
        record,
        model_name=active_model.contract.model_name,
        model_version=active_model.contract.model_version,
        fp_cost=config.fp_cost,
        fn_cost=config.fn_cost,
        mode=active_model.contract.mode,
    )
    confidence = _compute_confidence(record, active_model.contract.feature_names)

    return RiskAssessment(
        risk_score=score,
        risk_level=level,
        threshold_used=round(threshold_used, 6),
        confidence=confidence,
        contributing_factors=tuple(factors),
        model_name=active_model.contract.model_name,
        model_version=active_model.contract.model_version,
        feature_version=record.feature_version,
        mode=active_model.contract.mode,
        data_mode=record.data_mode,
        rf_available=record.rf_available,
        source=record.source,
        station=record.station,
        position_at=record.position_at,
        age_s=record.age_s,
        performance_claim_allowed=performance_claim_allowed,
        disclaimer=disclaimer,
        input_hash=input_hash,
    )
