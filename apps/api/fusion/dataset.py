"""M6 合成訓練／驗證資料產生器與防洩漏切分工具（僅供基準測試與教學評估）。"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from api.fusion.features import FeatureRecord, build_feature_record
from api.pipeline.timeutil import format_ms

# 合成資料起始基準時間（固定 UTC 常數確保跨執行重現性）
_BASE_EPOCH_MS: Final = 1_767_225_600_000  # 2026-01-01T00:00:00.000Z
_MS_PER_MINUTE: Final = 60_000
_DEFAULT_VESSEL_COUNT: Final = 30
_TEST_MMSI_PREFIX: Final = "99910"


@dataclass(frozen=True)
class LabeledSample:
    """單筆具標籤與情境標記之評估樣本。"""

    sample_id: str
    mmsi: str
    event_time_ms: int
    label: int
    record: FeatureRecord
    scenario_tag: str


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _hour_encoding(event_time_ms: int) -> tuple[float, float]:
    hour = ((event_time_ms // (60 * _MS_PER_MINUTE)) % 24) + (
        (event_time_ms // _MS_PER_MINUTE) % 60
    ) / 60.0
    angle = 2.0 * math.pi * hour / 24.0
    return math.sin(angle), math.cos(angle)


def _sample_scenario(rng: random.Random, *, label: int) -> tuple[str, dict[str, float | None]]:
    """產生具合理重疊分佈之合成民用海事行為特徵，使基準指標具判別力且保留失敗案例。"""
    if label == 0:
        tag = rng.choice(
            ("normal_transit", "port_approach", "anchored_routine", "ambiguous_slowdown")
        )
        if tag == "normal_transit":
            sog = _clamp(rng.gauss(12.5, 2.2), 6.0, 20.0)
            speed_delta = abs(rng.gauss(0.8, 0.7))
            course_change = _clamp(abs(rng.gauss(8.0, 7.0)), 0.0, 45.0)
            dwell = _clamp(abs(rng.gauss(3.0, 4.0)), 0.0, 25.0)
            dist_shore = _clamp(rng.gauss(18.0, 10.0), 1.0, 60.0)
            ais_gap = _clamp(abs(rng.gauss(4.0, 4.5)), 0.5, 25.0)
            station_health = _clamp(rng.gauss(0.92, 0.07), 0.55, 1.0)
            age_s = _clamp(abs(rng.gauss(90.0, 80.0)), 5.0, 600.0)
            rf_sig = _clamp(rng.gauss(-88.0, 6.0), -110.0, -68.0)
            rf_cnt = float(max(0, round(rng.gauss(1.5, 1.2))))
            rf_unc = _clamp(rng.gauss(420.0, 180.0), 120.0, 1500.0)
            rf_sim = _clamp(rng.gauss(0.84, 0.11), 0.35, 1.0)
        elif tag == "port_approach":
            sog = _clamp(rng.gauss(6.5, 2.0), 2.0, 12.0)
            speed_delta = abs(rng.gauss(2.2, 1.4))
            course_change = _clamp(abs(rng.gauss(28.0, 16.0)), 0.0, 110.0)
            dwell = _clamp(abs(rng.gauss(14.0, 10.0)), 0.0, 60.0)
            dist_shore = _clamp(rng.gauss(3.5, 2.2), 0.3, 12.0)
            ais_gap = _clamp(abs(rng.gauss(7.0, 6.0)), 0.5, 35.0)
            station_health = _clamp(rng.gauss(0.88, 0.08), 0.5, 1.0)
            age_s = _clamp(abs(rng.gauss(120.0, 90.0)), 10.0, 720.0)
            rf_sig = _clamp(rng.gauss(-82.0, 6.5), -105.0, -65.0)
            rf_cnt = float(max(0, round(rng.gauss(2.0, 1.4))))
            rf_unc = _clamp(rng.gauss(320.0, 140.0), 100.0, 1200.0)
            rf_sim = _clamp(rng.gauss(0.80, 0.12), 0.30, 1.0)
        elif tag == "anchored_routine":
            sog = _clamp(abs(rng.gauss(0.4, 0.4)), 0.0, 2.0)
            speed_delta = abs(rng.gauss(0.6, 0.5))
            course_change = _clamp(abs(rng.gauss(20.0, 18.0)), 0.0, 120.0)
            dwell = _clamp(rng.gauss(95.0, 45.0), 15.0, 240.0)
            dist_shore = _clamp(rng.gauss(4.5, 3.0), 0.5, 18.0)
            ais_gap = _clamp(abs(rng.gauss(12.0, 8.0)), 1.0, 42.0)
            station_health = _clamp(rng.gauss(0.85, 0.09), 0.45, 1.0)
            age_s = _clamp(abs(rng.gauss(180.0, 120.0)), 15.0, 900.0)
            rf_sig = _clamp(rng.gauss(-85.0, 6.0), -108.0, -65.0)
            rf_cnt = float(max(0, round(rng.gauss(2.2, 1.5))))
            rf_unc = _clamp(rng.gauss(380.0, 170.0), 100.0, 1400.0)
            rf_sim = _clamp(rng.gauss(0.78, 0.13), 0.25, 1.0)
        else:
            # 刻意製造與異常樣本重疊的邊界案例（如港外避浪減速與短暫訊號遮蔽）
            sog = _clamp(rng.gauss(4.2, 2.1), 0.5, 10.0)
            speed_delta = abs(rng.gauss(5.8, 2.4))
            course_change = _clamp(abs(rng.gauss(55.0, 26.0)), 5.0, 155.0)
            dwell = _clamp(rng.gauss(80.0, 40.0), 10.0, 210.0)
            dist_shore = _clamp(rng.gauss(14.0, 7.0), 1.5, 40.0)
            ais_gap = _clamp(rng.gauss(30.0, 15.0), 5.0, 80.0)
            station_health = _clamp(rng.gauss(0.72, 0.14), 0.3, 1.0)
            age_s = _clamp(rng.gauss(480.0, 260.0), 30.0, 1500.0)
            rf_sig = _clamp(rng.gauss(-79.0, 7.5), -102.0, -60.0)
            rf_cnt = float(max(0, round(rng.gauss(3.5, 1.8))))
            rf_unc = _clamp(rng.gauss(650.0, 260.0), 180.0, 1800.0)
            rf_sim = _clamp(rng.gauss(0.62, 0.16), 0.15, 0.95)
    else:
        tag = rng.choice(
            (
                "ais_gap_drift",
                "abnormal_dwell_offshore",
                "sudden_speed_drop_event",
                "rendezvous_candidate",
                "ambiguous_normal_like",
            )
        )
        if tag == "ais_gap_drift":
            sog = _clamp(rng.gauss(7.5, 2.8), 1.0, 16.0)
            speed_delta = abs(rng.gauss(4.2, 2.5))
            course_change = _clamp(abs(rng.gauss(48.0, 24.0)), 5.0, 170.0)
            dwell = _clamp(rng.gauss(45.0, 30.0), 0.0, 180.0)
            dist_shore = _clamp(rng.gauss(28.0, 14.0), 4.0, 90.0)
            ais_gap = _clamp(rng.gauss(68.0, 24.0), 20.0, 180.0)
            station_health = _clamp(rng.gauss(0.68, 0.16), 0.2, 1.0)
            age_s = _clamp(rng.gauss(960.0, 420.0), 120.0, 3000.0)
            rf_sig = _clamp(rng.gauss(-71.0, 7.0), -95.0, -52.0)
            rf_cnt = float(max(1, round(rng.gauss(6.0, 2.2))))
            rf_unc = _clamp(rng.gauss(920.0, 320.0), 250.0, 2600.0)
            rf_sim = _clamp(rng.gauss(0.42, 0.16), 0.05, 0.9)
        elif tag == "abnormal_dwell_offshore":
            sog = _clamp(abs(rng.gauss(0.7, 0.6)), 0.0, 3.0)
            speed_delta = abs(rng.gauss(3.5, 2.2))
            course_change = _clamp(abs(rng.gauss(72.0, 30.0)), 10.0, 175.0)
            dwell = _clamp(rng.gauss(165.0, 55.0), 45.0, 360.0)
            dist_shore = _clamp(rng.gauss(34.0, 16.0), 8.0, 100.0)
            ais_gap = _clamp(rng.gauss(44.0, 22.0), 8.0, 140.0)
            station_health = _clamp(rng.gauss(0.76, 0.14), 0.25, 1.0)
            age_s = _clamp(rng.gauss(720.0, 360.0), 90.0, 2400.0)
            rf_sig = _clamp(rng.gauss(-73.0, 6.5), -98.0, -54.0)
            rf_cnt = float(max(1, round(rng.gauss(5.2, 2.0))))
            rf_unc = _clamp(rng.gauss(820.0, 280.0), 220.0, 2200.0)
            rf_sim = _clamp(rng.gauss(0.46, 0.15), 0.05, 0.9)
        elif tag == "sudden_speed_drop_event":
            sog = _clamp(rng.gauss(3.8, 2.2), 0.2, 11.0)
            speed_delta = _clamp(abs(rng.gauss(9.8, 3.0)), 3.0, 18.0)
            course_change = _clamp(abs(rng.gauss(64.0, 28.0)), 8.0, 175.0)
            dwell = _clamp(rng.gauss(52.0, 32.0), 5.0, 190.0)
            dist_shore = _clamp(rng.gauss(22.0, 12.0), 3.0, 75.0)
            ais_gap = _clamp(rng.gauss(36.0, 20.0), 4.0, 120.0)
            station_health = _clamp(rng.gauss(0.74, 0.15), 0.25, 1.0)
            age_s = _clamp(rng.gauss(540.0, 290.0), 60.0, 1800.0)
            rf_sig = _clamp(rng.gauss(-74.0, 7.0), -98.0, -55.0)
            rf_cnt = float(max(1, round(rng.gauss(4.8, 2.1))))
            rf_unc = _clamp(rng.gauss(780.0, 300.0), 200.0, 2400.0)
            rf_sim = _clamp(rng.gauss(0.48, 0.17), 0.08, 0.92)
        elif tag == "rendezvous_candidate":
            sog = _clamp(rng.gauss(1.8, 1.1), 0.0, 5.5)
            speed_delta = _clamp(abs(rng.gauss(5.2, 2.4)), 0.5, 14.0)
            course_change = _clamp(abs(rng.gauss(82.0, 32.0)), 15.0, 180.0)
            dwell = _clamp(rng.gauss(120.0, 48.0), 25.0, 300.0)
            dist_shore = _clamp(rng.gauss(30.0, 13.0), 6.0, 85.0)
            ais_gap = _clamp(rng.gauss(50.0, 24.0), 10.0, 150.0)
            station_health = _clamp(rng.gauss(0.70, 0.15), 0.25, 1.0)
            age_s = _clamp(rng.gauss(660.0, 320.0), 90.0, 2200.0)
            rf_sig = _clamp(rng.gauss(-69.0, 6.0), -92.0, -50.0)
            rf_cnt = float(max(1, round(rng.gauss(7.2, 2.5))))
            rf_unc = _clamp(rng.gauss(680.0, 240.0), 180.0, 2000.0)
            rf_sim = _clamp(rng.gauss(0.38, 0.15), 0.05, 0.85)
        else:
            # 刻意製造低訊噪比異常樣本（模擬僅有微弱徵兆的難例）
            sog = _clamp(rng.gauss(8.8, 2.5), 3.0, 15.0)
            speed_delta = abs(rng.gauss(3.2, 1.8))
            course_change = _clamp(abs(rng.gauss(26.0, 16.0)), 2.0, 95.0)
            dwell = _clamp(rng.gauss(30.0, 22.0), 0.0, 120.0)
            dist_shore = _clamp(rng.gauss(19.0, 9.0), 2.0, 50.0)
            ais_gap = _clamp(rng.gauss(22.0, 12.0), 3.0, 65.0)
            station_health = _clamp(rng.gauss(0.84, 0.10), 0.45, 1.0)
            age_s = _clamp(rng.gauss(300.0, 180.0), 20.0, 1100.0)
            rf_sig = _clamp(rng.gauss(-81.0, 7.0), -102.0, -60.0)
            rf_cnt = float(max(0, round(rng.gauss(3.0, 1.7))))
            rf_unc = _clamp(rng.gauss(540.0, 220.0), 150.0, 1600.0)
            rf_sim = _clamp(rng.gauss(0.60, 0.15), 0.18, 0.96)

    features: dict[str, float | None] = {
        "sog_kn": round(sog, 4),
        "speed_delta_kn": round(speed_delta, 4),
        "course_change_deg": round(course_change, 4),
        "dwell_minutes": round(dwell, 4),
        "distance_to_shore_km": round(dist_shore, 4),
        "rf_signal_dbm": round(rf_sig, 4),
        "rf_detection_count": rf_cnt,
        "rf_uncertainty_m": round(rf_unc, 4),
        "rf_fingerprint_similarity": round(rf_sim, 4),
        "station_health_score": round(station_health, 4),
        "ais_gap_minutes": round(ais_gap, 4),
        "position_age_s": round(age_s, 4),
        "is_official_source": 1.0 if rng.random() < 0.7 else 0.0,
    }
    return tag, features


def generate_synthetic_samples(
    seed: int = 42,
    count: int = 240,
    *,
    include_rf: bool = True,
) -> tuple[LabeledSample, ...]:
    """確定性產生合成評估資料集（一律標記 data_mode='synthetic' 與測試 MMSI）。"""
    if count < 10:
        raise ValueError("樣本數量至少需為 10 筆")
    rng = random.Random(seed)
    vessels = [f"{_TEST_MMSI_PREFIX}{idx:04d}" for idx in range(1, _DEFAULT_VESSEL_COUNT + 1)]
    samples: list[LabeledSample] = []

    for idx in range(count):
        label = 1 if idx % 2 == 1 else 0
        mmsi = vessels[rng.randrange(len(vessels))]
        # 時間均勻分布於 30 天，加上確定性抖動避免全數重複時間戳
        event_time_ms = _BASE_EPOCH_MS + (idx * 180 + rng.randint(0, 90)) * _MS_PER_MINUTE
        hour_sin, hour_cos = _hour_encoding(event_time_ms)
        tag, raw_features = _sample_scenario(rng, label=label)
        raw_features["hour_sin"] = round(hour_sin, 6)
        raw_features["hour_cos"] = round(hour_cos, 6)

        if not include_rf:
            for rf_key in (
                "rf_signal_dbm",
                "rf_detection_count",
                "rf_uncertainty_m",
                "rf_fingerprint_similarity",
            ):
                raw_features[rf_key] = None

        age_s = raw_features["position_age_s"]
        record = build_feature_record(
            raw_features,
            rf_available=include_rf,
            data_mode="synthetic",
            source="synthetic",
            station="SYN-01",
            position_at=format_ms(event_time_ms),
            age_s=age_s,
            track_id=f"trk-{idx:016x}",
            mmsi=mmsi,
        )
        samples.append(
            LabeledSample(
                sample_id=f"syn-{seed}-{idx:05d}",
                mmsi=mmsi,
                event_time_ms=event_time_ms,
                label=label,
                record=record,
                scenario_tag=tag,
            )
        )
    return tuple(samples)


def assert_no_vessel_leakage(
    train: Sequence[LabeledSample], test: Sequence[LabeledSample]
) -> None:
    """驗證訓練與測試集合間不存在任何重疊船隻識別碼（MMSI）。"""
    if not train or not test:
        raise ValueError("訓練集與測試集皆不可為空")
    train_vessels = {sample.mmsi for sample in train}
    test_vessels = {sample.mmsi for sample in test}
    overlap = train_vessels & test_vessels
    if overlap:
        sample_overlap = ", ".join(sorted(overlap)[:5])
        raise ValueError(f"偵測到船隻資料洩漏（MMSI 重疊）：{sample_overlap}")


def assert_no_time_leakage(
    train: Sequence[LabeledSample], test: Sequence[LabeledSample]
) -> None:
    """驗證訓練集所有事件時間嚴格早於測試集所有事件時間。"""
    if not train or not test:
        raise ValueError("訓練集與測試集皆不可為空")
    max_train_ms = max(sample.event_time_ms for sample in train)
    min_test_ms = min(sample.event_time_ms for sample in test)
    if max_train_ms >= min_test_ms:
        raise ValueError(
            f"偵測到時間資料洩漏：訓練集最晚時間 {max_train_ms} >= 測試集最早時間 {min_test_ms}"
        )


def split_by_vessel(
    samples: Sequence[LabeledSample],
    *,
    test_fraction: float = 0.3,
    seed: int = 42,
) -> tuple[list[LabeledSample], list[LabeledSample]]:
    """依 MMSI 分組切分訓練與測試集，確保同一艘船不會同時出現於兩側。"""
    if not (0.0 < test_fraction < 1.0):
        raise ValueError("test_fraction 必須嚴格介於 0 與 1 之間")
    vessels = sorted({sample.mmsi for sample in samples})
    if len(vessels) < 2:
        raise ValueError("split_by_vessel 至少需要 2 艘不同船隻")
    rng = random.Random(seed)
    rng.shuffle(vessels)
    test_vessel_count = max(1, min(len(vessels) - 1, round(len(vessels) * test_fraction)))
    test_vessels = set(vessels[:test_vessel_count])

    train = [sample for sample in samples if sample.mmsi not in test_vessels]
    test = [sample for sample in samples if sample.mmsi in test_vessels]
    assert_no_vessel_leakage(train, test)
    return train, test


def split_by_time(
    samples: Sequence[LabeledSample],
    *,
    test_fraction: float = 0.3,
) -> tuple[list[LabeledSample], list[LabeledSample]]:
    """依事件時間排序並嚴格切分，避免邊界同時間戳樣本造成洩漏。"""
    if not (0.0 < test_fraction < 1.0):
        raise ValueError("test_fraction 必須嚴格介於 0 與 1 之間")
    if len(samples) < 2:
        raise ValueError("split_by_time 至少需要 2 筆樣本")
    ordered = sorted(samples, key=lambda item: (item.event_time_ms, item.sample_id))
    unique_times = sorted({item.event_time_ms for item in ordered})
    if len(unique_times) < 2:
        raise ValueError("split_by_time 至少需要 2 個不同的時間戳")

    desired_idx = max(1, min(len(ordered) - 1, round(len(ordered) * (1.0 - test_fraction))))
    cutoff_ms = ordered[desired_idx].event_time_ms
    train = [item for item in ordered if item.event_time_ms < cutoff_ms]
    test = [item for item in ordered if item.event_time_ms >= cutoff_ms]
    if not train:
        cutoff_ms = unique_times[1]
        train = [item for item in ordered if item.event_time_ms < cutoff_ms]
        test = [item for item in ordered if item.event_time_ms >= cutoff_ms]
    assert_no_time_leakage(train, test)
    return train, test
