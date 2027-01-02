"""M6 純 Python 確定性基線模型、成本權重閾值與公平比較評估。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from api.fusion.dataset import (
    LabeledSample,
    assert_no_time_leakage,
    assert_no_vessel_leakage,
    generate_synthetic_samples,
    split_by_time,
    split_by_vessel,
)
from api.fusion.features import (
    FEATURE_VERSION,
    DataMode,
    FeatureMode,
    FeatureRecord,
    feature_names_for_mode,
)

SplitMode = Literal["by_vessel", "by_time"]
ErrorType = Literal["false_positive", "false_negative"]

_LOGIT_CLAMP: Final = 35.0
_MIN_STD: Final = 1e-9
_MIN_THRESHOLD: Final = 0.05
_MAX_THRESHOLD: Final = 0.95
_LOGISTIC_MODEL_NAME: Final = "logistic_baseline"
_LOGISTIC_MODEL_VERSION: Final = "logreg-1.0.0"
_RULE_MODEL_NAME: Final = "rule_baseline"
_RULE_MODEL_VERSION: Final = "rule-1.0.0"

# 規則基線之經驗先驗（特徵名稱 -> (參考基準點, 正規化尺度, 風險權重)）
_RULE_PARAMETERS: Final[Mapping[str, tuple[float, float, float]]] = {
    "sog_kn": (8.0, 6.0, -0.35),
    "speed_delta_kn": (3.0, 4.0, 0.75),
    "course_change_deg": (30.0, 35.0, 0.60),
    "dwell_minutes": (50.0, 60.0, 0.65),
    "distance_to_shore_km": (15.0, 18.0, 0.35),
    "rf_signal_dbm": (-80.0, 8.0, 0.65),
    "rf_detection_count": (3.0, 2.5, 0.70),
    "rf_uncertainty_m": (600.0, 350.0, 0.25),
    "rf_fingerprint_similarity": (0.65, 0.20, -0.80),
    "station_health_score": (0.80, 0.15, -0.40),
    "ais_gap_minutes": (28.0, 25.0, 0.95),
    "hour_sin": (0.0, 1.0, 0.0),
    "hour_cos": (0.0, 1.0, 0.0),
    "position_age_s": (420.0, 400.0, 0.45),
    "is_official_source": (0.5, 0.5, -0.15),
    "rf_missing": (0.0, 1.0, 0.0),
}
_RULE_BIAS: Final = -0.35


def _sigmoid(logit: float) -> float:
    if isinstance(logit, bool) or not isinstance(logit, (int, float)) or not math.isfinite(logit):
        raise ValueError(f"logit 必須為有限數值，實際收到：{logit!r}")
    clamped = min(_LOGIT_CLAMP, max(-_LOGIT_CLAMP, float(logit)))
    return 1.0 / (1.0 + math.exp(-clamped))


def _validate_positive_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必須為正數")
    converted = float(value)
    if not math.isfinite(converted) or converted <= 0.0:
        raise ValueError(f"{name} 必須為大於 0 的有限數值")
    return converted


def cost_adjusted_threshold(fp_cost: float, fn_cost: float) -> float:
    """依誤報／漏報相對代價推算決策閾值，並安全箝制於 [0.05, 0.95]。

    誤報代價（fp_cost）愈高時閾值愈高以減少誤報；漏報代價（fn_cost）愈高時
    閾值愈低以提高召回率。
    """
    fp = _validate_positive_finite("fp_cost", fp_cost)
    fn = _validate_positive_finite("fn_cost", fn_cost)
    raw = fp / (fp + fn)
    return min(_MAX_THRESHOLD, max(_MIN_THRESHOLD, raw))


@dataclass(frozen=True)
class ConfusionMatrix:
    tp: int
    fp: int
    fn: int
    tn: int

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return self.tp / denom if denom > 0 else 0.0

    @property
    def recall(self) -> float:
        denom = self.tp + self.fn
        return self.tp / denom if denom > 0 else 0.0

    @property
    def f1(self) -> float:
        p = self.precision
        r = self.recall
        denom = p + r
        return (2.0 * p * r) / denom if denom > 0 else 0.0

    @property
    def accuracy(self) -> float:
        denom = self.total
        return (self.tp + self.tn) / denom if denom > 0 else 0.0


@dataclass(frozen=True)
class ModelContract:
    """模型版本、特徵模式、標準化參數與權重契約。"""

    model_name: str
    model_version: str
    feature_version: str
    mode: FeatureMode
    feature_names: tuple[str, ...]
    means: tuple[float, ...]
    stds: tuple[float, ...]
    weights: tuple[float, ...]
    bias: float
    threshold: float
    data_mode: DataMode


@dataclass(frozen=True)
class FailureCase:
    sample_id: str
    mmsi: str
    error_type: ErrorType
    actual_label: int
    predicted_label: int
    probability: float
    scenario_tag: str


@dataclass(frozen=True)
class ModelEvaluation:
    contract: ModelContract
    confusion: ConfusionMatrix
    failure_cases: tuple[FailureCase, ...]
    sample_count: int


@dataclass(frozen=True)
class ComparisonReport:
    dataset_is_synthetic: bool
    split_mode: SplitMode
    mode: FeatureMode
    seed: int
    train_size: int
    test_size: int
    fp_cost: float
    fn_cost: float
    threshold: float
    logistic: ModelEvaluation
    rule_baseline: ModelEvaluation
    limitations: tuple[str, ...]


class RiskScoringModel(Protocol):
    @property
    def contract(self) -> ModelContract: ...

    def predict_probability(self, record: FeatureRecord) -> float: ...

    def predict_label(self, record: FeatureRecord, *, threshold: float | None = None) -> int: ...

    def explain_linear_contributions(
        self, record: FeatureRecord
    ) -> tuple[tuple[str, float | None, float, float], ...]: ...


class _LinearModelBase:
    """邏輯迴歸與線性規則基線共用之標準化推論與貢獻歸因核心。"""

    def __init__(self, contract: ModelContract) -> None:
        self._contract = contract

    @property
    def contract(self) -> ModelContract:
        return self._contract

    def _check_compatibility(self, record: FeatureRecord) -> None:
        if self._contract.mode == "full" and not record.rf_available:
            raise ValueError(
                "full 模式模型不可用於 rf_available=False 的資料；請改用 ais_only 模型"
            )

    def _standardized_vector(self, record: FeatureRecord) -> list[float]:
        self._check_compatibility(record)
        vector: list[float] = []
        for idx, name in enumerate(self._contract.feature_names):
            raw = record.features.get(name)
            if raw is None:
                # 僅對非 RF 缺值（或 full 模式局部缺值）退回標準化原點 0.0（即訓練集均值）
                vector.append(0.0)
            else:
                z = (raw - self._contract.means[idx]) / self._contract.stds[idx]
                vector.append(min(6.0, max(-6.0, z)))
        return vector

    def predict_probability(self, record: FeatureRecord) -> float:
        vector = self._standardized_vector(record)
        logit = self._contract.bias + sum(
            w * x for w, x in zip(self._contract.weights, vector, strict=True)
        )
        return _sigmoid(logit)

    def predict_label(self, record: FeatureRecord, *, threshold: float | None = None) -> int:
        cutoff = self._contract.threshold if threshold is None else threshold
        return 1 if self.predict_probability(record) >= cutoff else 0

    def explain_linear_contributions(
        self, record: FeatureRecord
    ) -> tuple[tuple[str, float | None, float, float], ...]:
        vector = self._standardized_vector(record)
        entries: list[tuple[str, float | None, float, float]] = []
        for idx, name in enumerate(self._contract.feature_names):
            raw = record.features.get(name)
            weight = self._contract.weights[idx]
            contribution = weight * vector[idx]
            entries.append((name, raw, weight, contribution))
        return tuple(entries)


class LogisticRegressionModel(_LinearModelBase):
    """純 Python L2 正則化邏輯迴歸基線模型。"""


class RuleBasedRiskModel(_LinearModelBase):
    """可完全追溯權重之線性規則基線模型。"""

    def __init__(
        self,
        *,
        mode: FeatureMode = "ais_only",
        threshold: float = 0.5,
        data_mode: DataMode = "synthetic",
    ) -> None:
        names = feature_names_for_mode(mode)
        means = tuple(_RULE_PARAMETERS[name][0] for name in names)
        stds = tuple(_RULE_PARAMETERS[name][1] for name in names)
        weights = tuple(_RULE_PARAMETERS[name][2] for name in names)
        super().__init__(
            ModelContract(
                model_name=_RULE_MODEL_NAME,
                model_version=_RULE_MODEL_VERSION,
                feature_version=FEATURE_VERSION,
                mode=mode,
                feature_names=names,
                means=means,
                stds=stds,
                weights=weights,
                bias=_RULE_BIAS,
                threshold=threshold,
                data_mode=data_mode,
            )
        )


def _fit_train_scaler(
    train_samples: Sequence[LabeledSample], feature_names: tuple[str, ...]
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """嚴格僅使用訓練集樣本計算各特徵之平均值與標準差，防範資料洩漏。"""
    means: list[float] = []
    stds: list[float] = []
    for name in feature_names:
        observed = [
            val
            for sample in train_samples
            if (val := sample.record.features.get(name)) is not None
        ]
        if not observed:
            means.append(0.0)
            stds.append(1.0)
            continue
        mean = sum(observed) / len(observed)
        variance = sum((val - mean) ** 2 for val in observed) / len(observed)
        std = math.sqrt(variance)
        means.append(mean)
        stds.append(std if std >= _MIN_STD else 1.0)
    return tuple(means), tuple(stds)


def _standardize_matrix(
    samples: Sequence[LabeledSample],
    feature_names: tuple[str, ...],
    means: tuple[float, ...],
    stds: tuple[float, ...],
) -> list[list[float]]:
    matrix: list[list[float]] = []
    for sample in samples:
        row: list[float] = []
        for idx, name in enumerate(feature_names):
            raw = sample.record.features.get(name)
            if raw is None:
                row.append(0.0)
            else:
                z = (raw - means[idx]) / stds[idx]
                row.append(min(6.0, max(-6.0, z)))
        matrix.append(row)
    return matrix


def train_logistic_baseline(
    train_samples: Sequence[LabeledSample],
    *,
    mode: FeatureMode,
    threshold: float = 0.5,
    l2_lambda: float = 0.05,
    learning_rate: float = 0.2,
    epochs: int = 250,
) -> LogisticRegressionModel:
    """使用確定性批次梯度下降與 L2 正則化訓練純 Python 邏輯迴歸模型。"""
    if not train_samples:
        raise ValueError("train_samples 不可為空")
    if mode == "full" and any(not sample.record.rf_available for sample in train_samples):
        raise ValueError("mode='full' 訓練集不得包含 rf_available=False 之樣本")
    if isinstance(epochs, bool) or not isinstance(epochs, int) or epochs < 1:
        raise ValueError("epochs 必須為大於或等於 1 的整數")
    if (
        isinstance(learning_rate, bool)
        or not isinstance(learning_rate, (int, float))
        or learning_rate <= 0.0
        or not math.isfinite(learning_rate)
    ):
        raise ValueError("learning_rate 必須為正的有限數值")
    if (
        isinstance(l2_lambda, bool)
        or not isinstance(l2_lambda, (int, float))
        or l2_lambda < 0.0
        or not math.isfinite(l2_lambda)
    ):
        raise ValueError("l2_lambda 不可為負數或非有限數值")
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, (int, float))
        or not math.isfinite(threshold)
    ):
        raise ValueError("threshold 必須為有限數值")
    lr = float(learning_rate)
    lam = float(l2_lambda)
    decay = 1.0 + lr * lam
    if not math.isfinite(decay) or decay <= 0.0:
        raise ValueError("learning_rate * l2_lambda 超出有限數值範圍")

    feature_names = feature_names_for_mode(mode)
    means, stds = _fit_train_scaler(train_samples, feature_names)
    matrix = _standardize_matrix(train_samples, feature_names, means, stds)
    labels = [float(sample.label) for sample in train_samples]

    n_samples = len(matrix)
    n_features = len(feature_names)
    weights = [0.0] * n_features
    bias = 0.0

    for _ in range(epochs):
        grad_w = [0.0] * n_features
        grad_b = 0.0
        for row, target in zip(matrix, labels, strict=True):
            logit = bias + sum(w * x for w, x in zip(weights, row, strict=True))
            error = _sigmoid(logit) - target
            grad_b += error
            for idx in range(n_features):
                grad_w[idx] += error * row[idx]

        inv_n = 1.0 / n_samples
        bias -= lr * grad_b * inv_n
        for idx in range(n_features):
            # 以近端 L2 衰減更新權重，確保大 learning_rate * l2_lambda 下無條件數值穩定；不懲罰截距項
            weights[idx] = (weights[idx] - lr * grad_w[idx] * inv_n) / decay

    if not math.isfinite(bias) or not all(math.isfinite(w) for w in weights):
        raise ValueError("邏輯迴歸訓練結果出現非有限數值（NaN/Inf）")

    data_mode: DataMode = (
        "synthetic" if all(s.record.data_mode == "synthetic" for s in train_samples) else "live"
    )
    contract = ModelContract(
        model_name=_LOGISTIC_MODEL_NAME,
        model_version=_LOGISTIC_MODEL_VERSION,
        feature_version=FEATURE_VERSION,
        mode=mode,
        feature_names=feature_names,
        means=means,
        stds=stds,
        weights=tuple(round(w, 8) for w in weights),
        bias=round(bias, 8),
        threshold=threshold,
        data_mode=data_mode,
    )
    return LogisticRegressionModel(contract)


def evaluate_model(
    model: RiskScoringModel,
    test_samples: Sequence[LabeledSample],
    *,
    threshold: float | None = None,
) -> ModelEvaluation:
    """於同一測試集合上計算混淆矩陣與所有錯誤分類案例。"""
    if not test_samples:
        raise ValueError("test_samples 不可為空")
    cutoff = model.contract.threshold if threshold is None else threshold
    tp = fp = fn = tn = 0
    failures: list[FailureCase] = []

    for sample in test_samples:
        prob = model.predict_probability(sample.record)
        pred = 1 if prob >= cutoff else 0
        actual = sample.label
        if actual == 1 and pred == 1:
            tp += 1
        elif actual == 0 and pred == 1:
            fp += 1
            failures.append(
                FailureCase(
                    sample_id=sample.sample_id,
                    mmsi=sample.mmsi,
                    error_type="false_positive",
                    actual_label=actual,
                    predicted_label=pred,
                    probability=round(prob, 6),
                    scenario_tag=sample.scenario_tag,
                )
            )
        elif actual == 1 and pred == 0:
            fn += 1
            failures.append(
                FailureCase(
                    sample_id=sample.sample_id,
                    mmsi=sample.mmsi,
                    error_type="false_negative",
                    actual_label=actual,
                    predicted_label=pred,
                    probability=round(prob, 6),
                    scenario_tag=sample.scenario_tag,
                )
            )
        else:
            tn += 1

    return ModelEvaluation(
        contract=model.contract,
        confusion=ConfusionMatrix(tp=tp, fp=fp, fn=fn, tn=tn),
        failure_cases=tuple(failures),
        sample_count=len(test_samples),
    )


def run_comparison_evaluation(
    *,
    samples: Sequence[LabeledSample] | None = None,
    split_mode: SplitMode = "by_vessel",
    mode: FeatureMode = "full",
    seed: int = 42,
    sample_count: int = 240,
    test_fraction: float = 0.3,
    fp_cost: float = 1.0,
    fn_cost: float = 2.0,
    l2_lambda: float = 0.05,
    learning_rate: float = 0.2,
    epochs: int = 250,
) -> ComparisonReport:
    """於完全相同且無洩漏之測試切分上比較邏輯迴歸與規則基線模型。"""
    threshold = cost_adjusted_threshold(fp_cost, fn_cost)
    if samples is None:
        dataset: Sequence[LabeledSample] = generate_synthetic_samples(
            seed=seed,
            count=sample_count,
            include_rf=(mode == "full"),
        )
    else:
        dataset = samples

    if mode == "full" and any(not sample.record.rf_available for sample in dataset):
        raise ValueError("mode='full' 評估不得使用 rf_available=False 之資料集")

    if split_mode == "by_vessel":
        train, test = split_by_vessel(dataset, test_fraction=test_fraction, seed=seed)
        assert_no_vessel_leakage(train, test)
    elif split_mode == "by_time":
        train, test = split_by_time(dataset, test_fraction=test_fraction)
        assert_no_time_leakage(train, test)
    else:
        raise ValueError(f"不支援的切分模式：{split_mode}")

    dataset_is_synthetic = all(sample.record.data_mode == "synthetic" for sample in dataset)
    logistic_model = train_logistic_baseline(
        train,
        mode=mode,
        threshold=threshold,
        l2_lambda=l2_lambda,
        learning_rate=learning_rate,
        epochs=epochs,
    )
    rule_model = RuleBasedRiskModel(
        mode=mode,
        threshold=threshold,
        data_mode="synthetic" if dataset_is_synthetic else "live",
    )
    logistic_eval = evaluate_model(logistic_model, test, threshold=threshold)
    rule_eval = evaluate_model(rule_model, test, threshold=threshold)

    limitations: list[str] = [
        "本評估結果係基於合成資料集之基準驗證，不得宣稱為真實海域偵測效能。",
        "邏輯迴歸僅能捕捉線性特徵邊界，對於多船互動或複雜海況非線性情境具本質限制。",
        "真實模式目前無 ground truth 對帳，部署後仍須持續監測分佈偏移與人工覆核。",
    ]
    if mode == "ais_only":
        limitations.append(
            "當前為 ais_only 無 RF 降級模式，已排除所有射頻訊號特徵且不執行任何合成 RF 插補。"
        )
    if split_mode == "by_vessel":
        limitations.append("by_vessel 切分可驗證跨船泛化，但未單獨隔離季節性時間飄移。")
    else:
        limitations.append("by_time 切分可驗證前向時間外推，但部分船隻可能於訓練與測試期均出現。")

    return ComparisonReport(
        dataset_is_synthetic=dataset_is_synthetic,
        split_mode=split_mode,
        mode=mode,
        seed=seed,
        train_size=len(train),
        test_size=len(test),
        fp_cost=fp_cost,
        fn_cost=fn_cost,
        threshold=threshold,
        logistic=logistic_eval,
        rule_baseline=rule_eval,
        limitations=tuple(limitations),
    )
