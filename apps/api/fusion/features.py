"""M6 特徵字典、版本化特徵結構與無 RF 降級契約。"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from api.pipeline.timeutil import parse_iso_ms

FEATURE_VERSION: Final = "fusion-features-1"

FeatureGroup = Literal[
    "ais_behavior",
    "rf_signal",
    "station_health",
    "spatiotemporal",
    "freshness_provenance",
]
FeatureMode = Literal["full", "ais_only"]
DataMode = Literal["synthetic", "live"]


@dataclass(frozen=True)
class FeatureDefinition:
    """單一模型特徵的語義、缺失策略與資料洩漏風險聲明。"""

    name: str
    group: FeatureGroup
    description: str
    unit: str
    missing_strategy: str
    leakage_risk: str
    ais_only_eligible: bool


FEATURE_DICTIONARY: Final[tuple[FeatureDefinition, ...]] = (
    # AIS 行為特徵
    FeatureDefinition(
        name="sog_kn",
        group="ais_behavior",
        description="對地航速（AIS Speed Over Ground）",
        unit="knots",
        missing_strategy="訓練集平均值插補（僅限非 RF 特徵）",
        leakage_risk="低；須僅使用推論時刻前已觀測的定位點",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="speed_delta_kn",
        group="ais_behavior",
        description="相鄰定位點之航速絕對變化量",
        unit="knots",
        missing_strategy="缺值時以訓練集平均值插補，單點初始值視為 0.0",
        leakage_risk="中；嚴禁引用推論時刻之後的定位點計算差分",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="course_change_deg",
        group="ais_behavior",
        description="相鄰定位點之最小航向夾角變化（0–180°）",
        unit="deg",
        missing_strategy="缺值時以訓練集平均值插補，單點初始值視為 0.0",
        leakage_risk="中；須嚴格因果回看，不得使用未來航跡點",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="dwell_minutes",
        group="ais_behavior",
        description="目前低速滯留持續時間",
        unit="minutes",
        missing_strategy="缺值時以訓練集平均值插補",
        leakage_risk="中；僅計算至 position_at 為止的已累積停留時間",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="distance_to_shore_km",
        group="ais_behavior",
        description="與最近海岸線或港界之估計距離",
        unit="km",
        missing_strategy="缺值時以訓練集平均值插補",
        leakage_risk="低；海岸線幾何為靜態參考圖資",
        ais_only_eligible=True,
    ),
    # RF 訊號特徵（無 RF 時嚴格維持 None，禁止合成填值）
    FeatureDefinition(
        name="rf_signal_dbm",
        group="rf_signal",
        description="民用岸基測站接收之射頻訊號強度",
        unit="dBm",
        missing_strategy="無 RF 模式保留 None 並改用 ais_only 特徵集合，絕不偽造數值",
        leakage_risk="低；須與推論視窗時間對齊，不可洩漏事件標註",
        ais_only_eligible=False,
    ),
    FeatureDefinition(
        name="rf_detection_count",
        group="rf_signal",
        description="觀測視窗內之射頻偵測次數",
        unit="count",
        missing_strategy="無 RF 模式保留 None 並改用 ais_only 特徵集合，絕不偽造數值",
        leakage_risk="中；不可納入未來視窗之補傳偵測次數",
        ais_only_eligible=False,
    ),
    FeatureDefinition(
        name="rf_uncertainty_m",
        group="rf_signal",
        description="射頻定位估計半徑不確定度",
        unit="meters",
        missing_strategy="無 RF 模式保留 None 並改用 ais_only 特徵集合，絕不偽造數值",
        leakage_risk="低；若由後處理重算須確認未參照標籤",
        ais_only_eligible=False,
    ),
    FeatureDefinition(
        name="rf_fingerprint_similarity",
        group="rf_signal",
        description="與歷史射頻訊號特徵之餘弦相似度（0–1）",
        unit="ratio",
        missing_strategy="無 RF 模式保留 None 並改用 ais_only 特徵集合，絕不偽造數值",
        leakage_risk="高；參考庫僅能使用訓練切分期以前之觀測紀錄",
        ais_only_eligible=False,
    ),
    # 測站健康度
    FeatureDefinition(
        name="station_health_score",
        group="station_health",
        description="最近測站心跳與接收健康綜合評分（0–1）",
        unit="ratio",
        missing_strategy="缺值時以訓練集平均值插補",
        leakage_risk="中；不可使用事後修復結果覆寫歷史健康分數",
        ais_only_eligible=True,
    ),
    # 時空上下文
    FeatureDefinition(
        name="ais_gap_minutes",
        group="spatiotemporal",
        description="距離前一筆有效 AIS 定位之時間間隔",
        unit="minutes",
        missing_strategy="缺值時以訓練集平均值插補",
        leakage_risk="低；僅計算前一筆已抵達定位與當前時刻之差",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="hour_sin",
        group="spatiotemporal",
        description="UTC 小時週期正弦編碼 sin(2π·hour/24)",
        unit="ratio",
        missing_strategy="由 position_at 衍生，缺值時以訓練集平均值插補",
        leakage_risk="低；屬確定性時間編碼",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="hour_cos",
        group="spatiotemporal",
        description="UTC 小時週期餘弦編碼 cos(2π·hour/24)",
        unit="ratio",
        missing_strategy="由 position_at 衍生，缺值時以訓練集平均值插補",
        leakage_risk="低；屬確定性時間編碼",
        ais_only_eligible=True,
    ),
    # 時效與來源可追溯性
    FeatureDefinition(
        name="position_age_s",
        group="freshness_provenance",
        description="定位時刻 position_at 至觀測／評估時刻之年齡",
        unit="seconds",
        missing_strategy="缺值時以訓練集平均值插補",
        leakage_risk="中；嚴禁用 received_at 取代 position_at，避免冷凍快照偽裝即時",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="is_official_source",
        group="freshness_provenance",
        description="來源是否屬官方開放海事資料（1.0=是，0.0=否）",
        unit="flag",
        missing_strategy="缺值視為 0.0（訓練集平均值備援）",
        leakage_risk="低；屬靜態來源屬性，但須注意跨來源分佈偏移",
        ais_only_eligible=True,
    ),
    FeatureDefinition(
        name="rf_missing",
        group="freshness_provenance",
        description="RF 訊號缺席明確指示旗標（1.0=無 RF，0.0=有 RF）",
        unit="flag",
        missing_strategy="由 rf_available 決定，永不插補為合成訊號",
        leakage_risk="高；真實與合成資料之缺席率差異可能導致模型學到資料來源而非風險",
        ais_only_eligible=True,
    ),
)

FEATURE_BY_NAME: Final[Mapping[str, FeatureDefinition]] = MappingProxyType(
    {defn.name: defn for defn in FEATURE_DICTIONARY}
)
FULL_FEATURE_NAMES: Final[tuple[str, ...]] = tuple(defn.name for defn in FEATURE_DICTIONARY)
AIS_ONLY_FEATURE_NAMES: Final[tuple[str, ...]] = tuple(
    defn.name for defn in FEATURE_DICTIONARY if defn.ais_only_eligible
)
RF_FEATURE_NAMES: Final[tuple[str, ...]] = tuple(
    defn.name for defn in FEATURE_DICTIONARY if not defn.ais_only_eligible
)


def feature_names_for_mode(mode: FeatureMode) -> tuple[str, ...]:
    if mode == "full":
        return FULL_FEATURE_NAMES
    if mode == "ais_only":
        return AIS_ONLY_FEATURE_NAMES
    raise ValueError(f"不支援的特徵模式：{mode}")


def _validate_optional_finite_float(name: str, value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"特徵 {name} 必須為有限數值或 None")
    converted = float(value)
    if not math.isfinite(converted):
        raise ValueError(f"特徵 {name} 不可為 NaN 或無限大")
    return converted


@dataclass(frozen=True)
class FeatureRecord:
    """含版本、來源、時效與無 RF 降級標記的單筆不可變特徵紀錄。"""

    features: Mapping[str, float | None]
    mode: FeatureMode
    rf_available: bool
    rf_missing: float
    data_mode: DataMode
    source: str
    station: str | None
    position_at: str
    age_s: float | None
    feature_version: str = FEATURE_VERSION
    track_id: str | None = None
    mmsi: str | None = None


def build_feature_record(
    raw_features: Mapping[str, float | None],
    *,
    rf_available: bool,
    data_mode: DataMode,
    source: str,
    station: str | None,
    position_at: str,
    age_s: float | None,
    track_id: str | None = None,
    mmsi: str | None = None,
) -> FeatureRecord:
    """建立經過嚴格契約驗證的特徵紀錄；無 RF 時禁止填入任何非空 RF 特徵值。"""
    if data_mode not in ("synthetic", "live"):
        raise ValueError(f"data_mode 必須為 synthetic 或 live，實際收到：{data_mode}")
    if not source.strip():
        raise ValueError("source 不可為空")
    position_text = position_at.strip()
    if not position_text or parse_iso_ms(position_text) is None:
        raise ValueError(f"position_at 必須為含時區之 ISO 8601 時間字串：{position_at}")
    validated_age = _validate_optional_finite_float("age_s", age_s)
    if validated_age is not None and validated_age < 0.0:
        raise ValueError("age_s 不可為負數")

    unknown_keys = set(raw_features) - set(FULL_FEATURE_NAMES)
    if unknown_keys:
        joined = ", ".join(sorted(unknown_keys))
        raise ValueError(f"包含未於特徵字典註冊的欄位：{joined}")

    if not rf_available:
        fake_rf_fields = [
            name for name in RF_FEATURE_NAMES if raw_features.get(name) is not None
        ]
        if fake_rf_fields:
            joined = ", ".join(fake_rf_fields)
            raise ValueError(
                f"rf_available=False 時禁止填入非空或合成 RF 特徵值：{joined}"
            )

    normalized: dict[str, float | None] = {}
    for name in FULL_FEATURE_NAMES:
        if name == "rf_missing":
            continue
        if not rf_available and name in RF_FEATURE_NAMES:
            normalized[name] = None
        else:
            normalized[name] = _validate_optional_finite_float(name, raw_features.get(name))

    # 誠實標示 RF 缺席狀態：不可用或所有 RF 觀測皆缺漏時一律為 1.0
    all_rf_missing = all(normalized[name] is None for name in RF_FEATURE_NAMES)
    rf_missing = 1.0 if (not rf_available or all_rf_missing) else 0.0
    normalized["rf_missing"] = rf_missing
    mode: FeatureMode = "full" if rf_available else "ais_only"

    return FeatureRecord(
        features=MappingProxyType(normalized),
        mode=mode,
        rf_available=rf_available,
        rf_missing=rf_missing,
        data_mode=data_mode,
        source=source.strip(),
        station=station.strip() if station is not None and station.strip() else None,
        position_at=position_text,
        age_s=validated_age,
        feature_version=FEATURE_VERSION,
        track_id=track_id,
        mmsi=mmsi,
    )


def serialize_features(features: Mapping[str, float | None]) -> str:
    """以鍵名排序之標準 JSON 序列化特徵值（保留 null 表示真實缺值）。"""
    ordered = {name: features.get(name) for name in FULL_FEATURE_NAMES}
    return json.dumps(ordered, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
