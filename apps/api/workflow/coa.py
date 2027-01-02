"""M7 民用海事行動方案（COA）推薦引擎與可解釋權重評分。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal

from api.workflow.rbac import ApprovalLevel
from api.workflow.state_machine import Severity

ActionType = Literal[
    "increase_sampling",
    "dispatch_uav",
    "notify_patrol_vessel",
    "contact_port",
    "continue_monitoring",
]

_MAX_TIME_TO_EFFECT_MIN: Final[float] = 60.0
_MAX_SYNTHETIC_COST: Final[float] = 100.0


@dataclass(frozen=True)
class CoaWeights:
    """可調整的多準則權重（內部自動正規化為總和 1.0）。"""

    coverage_weight: float = 0.35
    speed_weight: float = 0.25
    cost_weight: float = 0.20
    risk_weight: float = 0.20

    def __post_init__(self) -> None:
        values = (
            self.coverage_weight,
            self.speed_weight,
            self.cost_weight,
            self.risk_weight,
        )
        if any(isinstance(v, bool) or not math.isfinite(v) or v < 0.0 for v in values):
            raise ValueError("COA 權重必須為非負有限數值")
        if sum(values) <= 0.0:
            raise ValueError("COA 權重總和必須大於 0")

    def normalized(self) -> CoaWeights:
        total = (
            self.coverage_weight
            + self.speed_weight
            + self.cost_weight
            + self.risk_weight
        )
        return CoaWeights(
            coverage_weight=self.coverage_weight / total,
            speed_weight=self.speed_weight / total,
            cost_weight=self.cost_weight / total,
            risk_weight=self.risk_weight / total,
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "coverage_weight": round(self.coverage_weight, 6),
            "speed_weight": round(self.speed_weight, 6),
            "cost_weight": round(self.cost_weight, 6),
            "risk_weight": round(self.risk_weight, 6),
        }


@dataclass(frozen=True)
class PlanFactor:
    name: str
    raw_value: float
    normalized_value: float
    weight: float
    contribution: float
    note: str

    def to_dict(self) -> dict[str, float | str]:
        return {
            "name": self.name,
            "raw_value": round(self.raw_value, 4),
            "normalized_value": round(self.normalized_value, 4),
            "weight": round(self.weight, 6),
            "contribution": round(self.contribution, 6),
            "note": self.note,
        }


@dataclass(frozen=True)
class ActionPlanDraft:
    action_type: ActionType
    label: str
    time_to_effect_min: float
    coverage_gain: float
    synthetic_cost: float
    risk_score: float
    total_score: float
    approval_level: ApprovalLevel
    weights: CoaWeights
    factors: tuple[PlanFactor, ...]
    is_synthetic: bool = True


@dataclass(frozen=True)
class _CivilianActionTemplate:
    action_type: ActionType
    label: str
    time_to_effect_min: float
    coverage_gain: float
    synthetic_cost: float
    risk_score: float
    coverage_note: str
    speed_note: str
    cost_note: str
    risk_note: str


_CIVILIAN_TEMPLATES: Final[tuple[_CivilianActionTemplate, ...]] = (
    _CivilianActionTemplate(
        action_type="increase_sampling",
        label="提高民用感測與 AIS 取樣頻率",
        time_to_effect_min=5.0,
        coverage_gain=0.58,
        synthetic_cost=18.0,
        risk_score=0.12,
        coverage_note="短期增加位置回報密度，改善航跡連續性",
        speed_note="約 5 分鐘內可調整站台輪詢參數",
        cost_note="低合成成本（僅增加頻寬與儲存用量）",
        risk_note="純被動觀測，對航行安全風險極低",
    ),
    _CivilianActionTemplate(
        action_type="dispatch_uav",
        label="派遣民用無人機進行影像觀測確認",
        time_to_effect_min=20.0,
        coverage_gain=0.92,
        synthetic_cost=72.0,
        risk_score=0.45,
        coverage_note="提供局域光學影像覆蓋以核實海面目標狀態",
        speed_note="含起降檢查與航線核准約 20 分鐘到位",
        cost_note="高合成成本（含設備調度與飛航作業人員）",
        risk_note="需考量天候、空域許可與視距安全",
    ),
    _CivilianActionTemplate(
        action_type="notify_patrol_vessel",
        label="通報海巡／港務巡防船隻協查",
        time_to_effect_min=35.0,
        coverage_gain=0.88,
        synthetic_cost=82.0,
        risk_score=0.38,
        coverage_note="可進行現場海事安全確認與無線電聯繫",
        speed_note="依最近待命船舶距離約 35 分鐘響應",
        cost_note="高合成成本（船艇油料與值勤人力）",
        risk_note="須評估海象與現場航行協調風險",
    ),
    _CivilianActionTemplate(
        action_type="contact_port",
        label="聯繫鄰近港務與航政單位核對申報",
        time_to_effect_min=15.0,
        coverage_gain=0.64,
        synthetic_cost=24.0,
        risk_score=0.10,
        coverage_note="透過進出港申報與引水資料補強身分核實",
        speed_note="約 15 分鐘內可由岸端聯繫窗口回覆",
        cost_note="中低合成成本（岸端行政協調）",
        risk_note="純行政核對作業，無海上作業風險",
    ),
    _CivilianActionTemplate(
        action_type="continue_monitoring",
        label="維持常態監控與自動紀錄",
        time_to_effect_min=1.0,
        coverage_gain=0.30,
        synthetic_cost=5.0,
        risk_score=0.22,
        coverage_note="僅維持既有覆蓋，不主動提高解析度",
        speed_note="可立即生效，無須額外派工",
        cost_note="極低合成成本（既有值班資源）",
        risk_note="若事件持續惡化可能延誤人工核實時機",
    ),
)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _approval_level_for(action_type: ActionType, severity: Severity) -> ApprovalLevel:
    """依行動類型與案件嚴重度決定所需人工核准等級。"""
    if action_type == "continue_monitoring":
        return "low"
    if action_type == "dispatch_uav":
        return "high" if severity in ("medium", "high") else "medium"
    if action_type == "notify_patrol_vessel":
        return "high" if severity == "high" else "medium"
    if action_type in ("increase_sampling", "contact_port"):
        return "medium" if severity == "high" else "low"
    return "medium"


def _coordinate_note(case_lat: float | None, case_lon: float | None) -> str:
    if case_lat is None or case_lon is None:
        return ""
    return f"（參考座標 {case_lat:.3f}, {case_lon:.3f}）"


def recommend_action_plans(
    severity: Severity,
    *,
    weights: CoaWeights = CoaWeights(),
    case_lat: float | None = None,
    case_lon: float | None = None,
) -> tuple[ActionPlanDraft, ...]:
    """產生 5 個民用海事行動方案並依加權總分由高至低排序（合成成本模型）。"""
    if case_lat is not None and (not math.isfinite(case_lat) or not -90.0 <= case_lat <= 90.0):
        raise ValueError("case_lat 必須介於 -90 與 90 之間")
    if case_lon is not None and (not math.isfinite(case_lon) or not -180.0 <= case_lon <= 180.0):
        raise ValueError("case_lon 必須介於 -180 與 180 之間")

    norm = weights.normalized()
    coord_suffix = _coordinate_note(case_lat, case_lon)

    # 高嚴重度案件對「持續監控」的風險評估微幅上調，以誠實反映延誤核實風險
    monitoring_risk_penalty = 0.30 if severity == "high" else 0.12 if severity == "medium" else 0.0

    drafts: list[ActionPlanDraft] = []
    for template in _CIVILIAN_TEMPLATES:
        adjusted_risk = _clamp01(
            template.risk_score
            + (monitoring_risk_penalty if template.action_type == "continue_monitoring" else 0.0)
        )
        coverage_norm = _clamp01(template.coverage_gain)
        speed_norm = _clamp01(1.0 - template.time_to_effect_min / _MAX_TIME_TO_EFFECT_MIN)
        cost_norm = _clamp01(1.0 - template.synthetic_cost / _MAX_SYNTHETIC_COST)
        risk_norm = _clamp01(1.0 - adjusted_risk)

        factors = (
            PlanFactor(
                name="coverage_gain",
                raw_value=template.coverage_gain,
                normalized_value=coverage_norm,
                weight=norm.coverage_weight,
                contribution=coverage_norm * norm.coverage_weight,
                note=f"{template.coverage_note}{coord_suffix}",
            ),
            PlanFactor(
                name="time_to_effect_min",
                raw_value=template.time_to_effect_min,
                normalized_value=speed_norm,
                weight=norm.speed_weight,
                contribution=speed_norm * norm.speed_weight,
                note=template.speed_note,
            ),
            PlanFactor(
                name="synthetic_cost",
                raw_value=template.synthetic_cost,
                normalized_value=cost_norm,
                weight=norm.cost_weight,
                contribution=cost_norm * norm.cost_weight,
                note=template.cost_note,
            ),
            PlanFactor(
                name="risk_score",
                raw_value=adjusted_risk,
                normalized_value=risk_norm,
                weight=norm.risk_weight,
                contribution=risk_norm * norm.risk_weight,
                note=template.risk_note,
            ),
        )
        total_score = sum(item.contribution for item in factors)
        drafts.append(
            ActionPlanDraft(
                action_type=template.action_type,
                label=template.label,
                time_to_effect_min=template.time_to_effect_min,
                coverage_gain=template.coverage_gain,
                synthetic_cost=template.synthetic_cost,
                risk_score=adjusted_risk,
                total_score=round(total_score, 6),
                approval_level=_approval_level_for(template.action_type, severity),
                weights=norm,
                factors=factors,
                is_synthetic=True,
            )
        )

    drafts.sort(key=lambda plan: (-plan.total_score, plan.action_type))
    return tuple(drafts)
