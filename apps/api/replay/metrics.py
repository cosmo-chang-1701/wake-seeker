"""M8 分層評估指標與誠實聲明 Markdown 報告產生器。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from api.fusion.features import DataMode

SourceLayer = Literal["official_live", "volunteer_live", "synthetic", "historical"]
FreshnessLayer = Literal["live", "stale", "expired"]
LayerBy = Literal["source", "freshness", "source_and_freshness"]

DEFAULT_LIVE_MAX_AGE_S: Final[float] = 900.0
DEFAULT_STALE_MAX_AGE_S: Final[float] = 3600.0


def classify_freshness_layer(
    age_s: float | None,
    *,
    live_max_age_s: float = DEFAULT_LIVE_MAX_AGE_S,
    stale_max_age_s: float = DEFAULT_STALE_MAX_AGE_S,
) -> FreshnessLayer:
    """依定位年齡 age_s 判定時效分層（僅依據 position_at 年齡）。"""
    if age_s is None or age_s < 0.0:
        return "expired"
    if age_s <= live_max_age_s:
        return "live"
    if age_s <= stale_max_age_s:
        return "stale"
    return "expired"


@dataclass(frozen=True)
class ReplayObservation:
    """單筆重播或評估觀測紀錄。"""

    obs_id: str
    source_layer: SourceLayer
    freshness_layer: FreshnessLayer
    data_mode: DataMode
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    actual_positive: bool
    predicted_positive: bool
    detection_latency_s: float | None = None
    human_confirm_time_s: float | None = None
    plan_proposed: bool = False
    plan_adopted: bool = False
    closure_time_s: float | None = None


@dataclass(frozen=True)
class LayeredMetrics:
    """單一分層（或整體）之評估與作業指標。"""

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


class _ReportThresholdsLike(Protocol):
    @property
    def fp_cost(self) -> float: ...

    @property
    def fn_cost(self) -> float: ...

    @property
    def risk_threshold(self) -> float: ...


class _EvaluationReportLike(Protocol):
    @property
    def seed(self) -> int: ...

    @property
    def is_synthetic(self) -> bool: ...

    @property
    def source(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    @property
    def feature_version(self) -> str: ...

    @property
    def thresholds(self) -> _ReportThresholdsLike: ...

    @property
    def overall_metrics(self) -> LayeredMetrics: ...

    @property
    def by_source(self) -> tuple[LayeredMetrics, ...]: ...

    @property
    def by_freshness(self) -> tuple[LayeredMetrics, ...]: ...

    @property
    def limitations(self) -> tuple[str, ...]: ...

    @property
    def report_hash(self) -> str: ...


def _mean_optional(values: Sequence[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    if not present:
        return None
    return round(sum(present) / len(present), 4)


def compute_group_metrics(
    layer_key: str,
    observations: Sequence[ReplayObservation],
) -> LayeredMetrics:
    """計算指定觀測群組之混淆矩陣與作業指標；真實資料層禁止宣稱偵測效能。"""
    sample_count = len(observations)
    if sample_count == 0:
        return LayeredMetrics(
            layer_key=layer_key,
            sample_count=0,
            tp=0,
            fp=0,
            fn=0,
            tn=0,
            precision=0.0,
            recall=0.0,
            f1=0.0,
            mean_detection_latency_s=None,
            mean_human_confirm_time_s=None,
            coa_adoption_rate=None,
            mean_closure_time_s=None,
            performance_claim_allowed=False,
        )

    # 僅在全部樣本皆為具 ground truth 之合成資料時允許宣稱偵測效能指標
    performance_claim_allowed = all(
        obs.data_mode == "synthetic" and obs.source_layer == "synthetic"
        for obs in observations
    )

    tp = fp = fn = tn = 0
    if performance_claim_allowed:
        for obs in observations:
            if obs.actual_positive and obs.predicted_positive:
                tp += 1
            elif not obs.actual_positive and obs.predicted_positive:
                fp += 1
            elif obs.actual_positive and not obs.predicted_positive:
                fn += 1
            else:
                tn += 1
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    else:
        precision = 0.0
        recall = 0.0
        f1 = 0.0

    proposed_count = sum(1 for obs in observations if obs.plan_proposed)
    adopted_count = sum(1 for obs in observations if obs.plan_proposed and obs.plan_adopted)
    coa_adoption_rate = (
        round(adopted_count / proposed_count, 6) if proposed_count > 0 else None
    )

    return LayeredMetrics(
        layer_key=layer_key,
        sample_count=sample_count,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=round(precision, 6),
        recall=round(recall, 6),
        f1=round(f1, 6),
        mean_detection_latency_s=_mean_optional([obs.detection_latency_s for obs in observations]),
        mean_human_confirm_time_s=_mean_optional([obs.human_confirm_time_s for obs in observations]),
        coa_adoption_rate=coa_adoption_rate,
        mean_closure_time_s=_mean_optional([obs.closure_time_s for obs in observations]),
        performance_claim_allowed=performance_claim_allowed,
    )


def _layer_key_for(obs: ReplayObservation, layer_by: LayerBy) -> str:
    if layer_by == "source":
        return obs.source_layer
    if layer_by == "freshness":
        return obs.freshness_layer
    return f"{obs.source_layer}:{obs.freshness_layer}"


def compute_layered_metrics(
    observations: Sequence[ReplayObservation],
    *,
    layer_by: LayerBy,
) -> tuple[LayeredMetrics, ...]:
    """依來源分層、時效分層或雙維度組合計算評估指標。"""
    grouped: dict[str, list[ReplayObservation]] = defaultdict(list)
    for obs in observations:
        grouped[_layer_key_for(obs, layer_by)].append(obs)
    return tuple(
        compute_group_metrics(key, grouped[key]) for key in sorted(grouped)
    )


def _fmt_opt(value: float | None) -> str:
    return f"{value:.2f}" if value is not None else "N/A"


def _fmt_metrics_row(m: LayeredMetrics) -> str:
    claim = "允許（合成）" if m.performance_claim_allowed else "禁止（無 GT）"
    p_str = f"{m.precision:.4f}" if m.performance_claim_allowed else "N/A"
    r_str = f"{m.recall:.4f}" if m.performance_claim_allowed else "N/A"
    f1_str = f"{m.f1:.4f}" if m.performance_claim_allowed else "N/A"
    adopt_str = f"{m.coa_adoption_rate:.4f}" if m.coa_adoption_rate is not None else "N/A"
    return (
        f"| `{m.layer_key}` | {m.sample_count} | {p_str} | {r_str} | {f1_str} | "
        f"{_fmt_opt(m.mean_detection_latency_s)} | {_fmt_opt(m.mean_human_confirm_time_s)} | "
        f"{adopt_str} | {_fmt_opt(m.mean_closure_time_s)} | {claim} |"
    )


def format_evaluation_markdown(report: _EvaluationReportLike) -> str:
    """產生含來源、模型／特徵版本、閾值與限制說明的繁體中文 Markdown 報告。"""
    mode_label = "合成基準資料（synthetic）" if report.is_synthetic else "真實資料（live）"
    lines: list[str] = [
        "# 情境重播與分層評估報告",
        "",
        "## 基本資訊與可追溯版本",
        f"- **資料來源（source）**：`{report.source}`（{mode_label}）",
        f"- **隨機種子（seed）**：`{report.seed}`",
        f"- **模型（model_version）**：`{report.model_name}` / `{report.model_version}`",
        f"- **特徵版本（feature_version）**：`{report.feature_version}`",
        (
            f"- **決策閾值（thresholds）**："
            f"`risk_threshold={report.thresholds.risk_threshold:.6f}`, "
            f"`fp_cost={report.thresholds.fp_cost:.4f}`, "
            f"`fn_cost={report.thresholds.fn_cost:.4f}`"
        ),
        f"- **確定性雜湊（report_hash）**：`{report.report_hash}`",
        "",
        "## 整體與分層指標",
        (
            "| 分層 | 樣本數 | Precision | Recall | F1 | 平均偵測延遲(s) | "
            "平均人工確認(s) | COA 採用率 | 平均結案(s) | 效能宣稱 |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        _fmt_metrics_row(report.overall_metrics),
        "",
        "### 依來源分層（by_source）",
        (
            "| 分層 | 樣本數 | Precision | Recall | F1 | 平均偵測延遲(s) | "
            "平均人工確認(s) | COA 採用率 | 平均結案(s) | 效能宣稱 |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for item in report.by_source:
        lines.append(_fmt_metrics_row(item))

    lines.extend(
        [
            "",
            "### 依時效分層（by_freshness）",
            (
                "| 分層 | 樣本數 | Precision | Recall | F1 | 平均偵測延遲(s) | "
                "平均人工確認(s) | COA 採用率 | 平均結案(s) | 效能宣稱 |"
            ),
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for item in report.by_freshness:
        lines.append(_fmt_metrics_row(item))

    lines.extend(["", "## 限制與誠實聲明"])
    for note in report.limitations:
        lines.append(f"- {note}")
    return "\n".join(lines) + "\n"
