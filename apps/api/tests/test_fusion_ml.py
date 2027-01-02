"""M6 融合特徵、防洩漏評估、軌跡預測、異常偵測、風險評分與 REST API 測試。"""

from __future__ import annotations

import dataclasses
import math
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.db import Database
from api.fusion import (
    AIS_ONLY_FEATURE_NAMES,
    FEATURE_DICTIONARY,
    FEATURE_VERSION,
    FULL_FEATURE_NAMES,
    RF_FEATURE_NAMES,
    AnomalyConfig,
    FeatureMode,
    RuleBasedRiskModel,
    RiskConfig,
    TrackFixInput,
    TrackSamplePoint,
    assert_no_time_leakage,
    assert_no_vessel_leakage,
    assess_coasting,
    assess_risk,
    build_feature_record,
    cost_adjusted_threshold,
    detect_all_anomalies,
    generate_synthetic_samples,
    predict_track_positions,
    run_comparison_evaluation,
    split_by_time,
    split_by_vessel,
    train_logistic_baseline,
)
from api.fusion import repository
from api.main import create_app


def _sample_ais_only_features() -> dict[str, float | None]:
    return {
        "sog_kn": 6.5,
        "speed_delta_kn": 7.2,
        "course_change_deg": 52.0,
        "dwell_minutes": 90.0,
        "distance_to_shore_km": 22.0,
        "station_health_score": 0.72,
        "ais_gap_minutes": 48.0,
        "hour_sin": 0.5,
        "hour_cos": -0.866,
        "position_age_s": 600.0,
        "is_official_source": 1.0,
    }


def _sample_full_features() -> dict[str, float | None]:
    return _sample_ais_only_features() | {
        "rf_signal_dbm": -72.0,
        "rf_detection_count": 5.0,
        "rf_uncertainty_m": 650.0,
        "rf_fingerprint_similarity": 0.42,
    }


def _collect_additional_properties_true(node: object, path: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(node, dict):
        if node.get("additionalProperties") is True:
            hits.append(path or "<root>")
        for key, value in node.items():
            hits.extend(_collect_additional_properties_true(value, f"{path}.{key}"))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            hits.extend(_collect_additional_properties_true(item, f"{path}[{idx}]"))
    return hits


def test_feature_dictionary_covers_all_five_groups_and_leakage_notes() -> None:
    expected_groups = {
        "ais_behavior",
        "rf_signal",
        "station_health",
        "spatiotemporal",
        "freshness_provenance",
    }
    actual_groups = {item.group for item in FEATURE_DICTIONARY}
    assert actual_groups == expected_groups
    assert len(FEATURE_DICTIONARY) >= 14
    assert FEATURE_VERSION == "fusion-features-1"
    for item in FEATURE_DICTIONARY:
        assert item.description.strip()
        assert item.missing_strategy.strip()
        assert item.leakage_risk.strip()
    assert set(AIS_ONLY_FEATURE_NAMES).isdisjoint(set(RF_FEATURE_NAMES))
    assert set(AIS_ONLY_FEATURE_NAMES) | set(RF_FEATURE_NAMES) == set(FULL_FEATURE_NAMES)


def test_no_rf_degradation_contract_and_fake_rf_rejection() -> None:
    record = build_feature_record(
        _sample_ais_only_features(),
        rf_available=False,
        data_mode="live",
        source="digitraffic",
        station="FI-01",
        position_at="2026-01-10T06:00:00.000Z",
        age_s=120.0,
        mmsi="999200001",
    )
    assert record.mode == "ais_only"
    assert record.rf_available is False
    assert record.rf_missing == 1.0
    for rf_name in RF_FEATURE_NAMES:
        assert record.features[rf_name] is None

    # 拒絕在 rf_available=False 時混入任何合成或非空 RF 數值
    polluted = _sample_ais_only_features() | {"rf_signal_dbm": -75.0}
    with pytest.raises(ValueError, match="rf_available=False"):
        build_feature_record(
            polluted,
            rf_available=False,
            data_mode="live",
            source="open_waters",
            station=None,
            position_at="2026-01-10T06:00:00.000Z",
            age_s=45.0,
        )

    # full 模型不得直接推論無 RF 資料
    full_model = RuleBasedRiskModel(mode="full", threshold=0.5)
    with pytest.raises(ValueError, match="ais_only"):
        full_model.predict_probability(record)

    # ais_only 邏輯迴歸可於無 RF 資料上乾淨訓練與推論
    ais_only_samples = generate_synthetic_samples(seed=7, count=120, include_rf=False)
    assert all(s.record.rf_missing == 1.0 for s in ais_only_samples)
    assert all(s.record.features[k] is None for s in ais_only_samples for k in RF_FEATURE_NAMES)
    train, test = split_by_vessel(ais_only_samples, test_fraction=0.3, seed=7)
    model = train_logistic_baseline(train, mode="ais_only", threshold=0.5)
    assert tuple(model.contract.feature_names) == AIS_ONLY_FEATURE_NAMES
    prob = model.predict_probability(test[0].record)
    assert 0.0 <= prob <= 1.0


def test_leakage_free_splits_and_leakage_assertions() -> None:
    samples = generate_synthetic_samples(seed=42, count=240, include_rf=True)

    v_train, v_test = split_by_vessel(samples, test_fraction=0.3, seed=42)
    assert_no_vessel_leakage(v_train, v_test)
    assert {s.mmsi for s in v_train}.isdisjoint({s.mmsi for s in v_test})

    # 刻意製造船隻洩漏必須被攔截
    with pytest.raises(ValueError, match="MMSI 重疊"):
        assert_no_vessel_leakage(v_train, [v_train[0], *v_test])

    t_train, t_test = split_by_time(samples, test_fraction=0.3)
    assert_no_time_leakage(t_train, t_test)
    assert max(s.event_time_ms for s in t_train) < min(s.event_time_ms for s in t_test)

    # 刻意製造時間洩漏必須被攔截
    with pytest.raises(ValueError, match="時間資料洩漏"):
        assert_no_time_leakage([*t_train, t_test[0]], t_test)


@pytest.mark.parametrize("mode", ["full", "ais_only"])
def test_logistic_vs_rule_baseline_deterministic_and_metrics(mode: FeatureMode) -> None:
    first = run_comparison_evaluation(
        split_mode="by_vessel",
        mode=mode,
        seed=42,
        sample_count=240,
        test_fraction=0.3,
        fp_cost=1.0,
        fn_cost=2.0,
    )
    second = run_comparison_evaluation(
        split_mode="by_vessel",
        mode=mode,
        seed=42,
        sample_count=240,
        test_fraction=0.3,
        fp_cost=1.0,
        fn_cost=2.0,
    )
    assert first == second
    assert first.dataset_is_synthetic is True
    assert first.logistic.confusion.total == first.test_size
    assert first.rule_baseline.confusion.total == first.test_size

    log_cm = first.logistic.confusion
    rule_cm = first.rule_baseline.confusion
    print(
        f"\n[C6 METRICS mode={mode} split=by_vessel train={first.train_size}"
        f" test={first.test_size} threshold={first.threshold:.4f}]"
        f"\n  logistic: tp={log_cm.tp} fp={log_cm.fp} fn={log_cm.fn} tn={log_cm.tn}"
        f" P={log_cm.precision:.4f} R={log_cm.recall:.4f} F1={log_cm.f1:.4f}"
        f" failures={len(first.logistic.failure_cases)}"
        f"\n  rule:     tp={rule_cm.tp} fp={rule_cm.fp} fn={rule_cm.fn} tn={rule_cm.tn}"
        f" P={rule_cm.precision:.4f} R={rule_cm.recall:.4f} F1={rule_cm.f1:.4f}"
        f" failures={len(first.rule_baseline.failure_cases)}"
    )
    assert log_cm.f1 >= 0.7
    assert rule_cm.f1 >= 0.6
    assert any("合成" in item for item in first.limitations)

    by_time = run_comparison_evaluation(
        split_mode="by_time",
        mode=mode,
        seed=42,
        sample_count=240,
        test_fraction=0.3,
    )
    assert by_time.logistic.confusion.total == by_time.test_size


def test_trajectory_prediction_and_coasting_civilian_advice() -> None:
    fix = TrackFixInput(
        lat=24.0,
        lon=120.0,
        sog_kn=12.0,
        cog_deg=45.0,
        position_at="2026-01-10T06:00:00.000Z",
        source="digitraffic",
        station="ST-01",
        age_s=60.0,
        uncertainty_m=250.0,
        track_id="trk-0000000000000001",
        mmsi="999200010",
    )
    points = predict_track_positions(fix, horizons_s=(300, 900, 1800))
    assert len(points) == 3
    assert points[0].semi_major_m < points[1].semi_major_m < points[2].semi_major_m
    assert points[0].semi_minor_m < points[1].semi_minor_m < points[2].semi_minor_m
    for pt in points:
        assert pt.semi_major_m >= pt.semi_minor_m
        assert pt.predicted_lat > fix.lat
        assert pt.predicted_lon > fix.lon

    coasting = assess_coasting(fix, now="2026-01-10T06:45:00.000Z", coasting_threshold_s=1800.0)
    assert coasting.is_coasting is True
    assert coasting.gap_s == 2700.0
    assert coasting.uncertainty_radius_m > fix.uncertainty_m
    assert len(coasting.reacquisition_recommendations) >= 3
    joined = " ".join(coasting.reacquisition_recommendations)
    assert "AIS" in joined
    for forbidden in ("軍事", "武器", "飛彈", "攻擊", "targeting", "weapon", "missile"):
        assert forbidden.lower() not in joined.lower()

    not_coasting = assess_coasting(
        fix, now="2026-01-10T06:10:00.000Z", coasting_threshold_s=1800.0
    )
    assert not_coasting.is_coasting is False
    assert not_coasting.reacquisition_recommendations == ()


def test_all_five_anomaly_detectors_trigger_deterministically() -> None:
    base_ms = 1_767_225_600_000

    def pt(
        mmsi: str,
        offset_s: int,
        lat: float,
        lon: float,
        sog: float,
        cog: float = 0.0,
    ) -> TrackSamplePoint:
        ms = base_ms + offset_s * 1000
        hh = (ms // 3_600_000) % 24
        mm = (ms // 60_000) % 60
        ss = (ms // 1000) % 60
        ts = f"2026-01-01T{hh:02d}:{mm:02d}:{ss:02d}.000Z"
        return TrackSamplePoint(
            mmsi=mmsi,
            lat=lat,
            lon=lon,
            sog_kn=sog,
            cog_deg=cog,
            position_at=ts,
            position_at_ms=ms,
            source="synthetic",
            station="SYN-01",
            age_s=30.0,
        )

    points = [
        # Vessel A: ais_gap (3600s) + sudden_speed_drop (14 -> 2 within 300s)
        pt("999300001", 0, 24.0, 120.0, 14.0),
        pt("999300001", 300, 24.01, 120.0, 2.0),
        pt("999300001", 3900, 24.05, 120.02, 8.0),
        # Vessel B: abnormal_dwell (> 7200s low speed within 500m) + rendezvous with C
        pt("999300002", 0, 24.2000, 120.2000, 0.3),
        pt("999300002", 4000, 24.2005, 120.2005, 0.4),
        pt("999300002", 8000, 24.2008, 120.2008, 0.2),
        # Vessel C: rendezvous with B at t=4000..4100 within ~100m
        pt("999300003", 4080, 24.2010, 120.2010, 0.5),
        # Vessel D: loitering (back-and-forth within 1000m over > 3600s)
        pt("999300004", 0, 24.4000, 120.4000, 5.0),
        pt("999300004", 1200, 24.4080, 120.4000, 5.0),
        pt("999300004", 2400, 24.4000, 120.4000, 5.0),
        pt("999300004", 3600, 24.4080, 120.4000, 5.0),
        pt("999300004", 4800, 24.4000, 120.4000, 5.0),
    ]

    first = detect_all_anomalies(points, data_mode="synthetic", config=AnomalyConfig())
    second = detect_all_anomalies(points, data_mode="synthetic", config=AnomalyConfig())
    assert first == second
    detected_types = {item.anomaly_type for item in first}
    assert detected_types == {
        "ais_gap",
        "abnormal_dwell",
        "sudden_speed_drop",
        "loitering",
        "rendezvous",
    }
    rendezvous = [item for item in first if item.anomaly_type == "rendezvous"][0]
    assert {rendezvous.mmsi, rendezvous.secondary_mmsi} == {"999300002", "999300003"}


def test_risk_scoring_cost_threshold_and_live_mode_honesty() -> None:
    t_high_fn = cost_adjusted_threshold(fp_cost=1.0, fn_cost=5.0)
    t_balanced = cost_adjusted_threshold(fp_cost=1.0, fn_cost=1.0)
    t_high_fp = cost_adjusted_threshold(fp_cost=5.0, fn_cost=1.0)
    assert t_high_fn < t_balanced < t_high_fp

    live_record = build_feature_record(
        _sample_ais_only_features(),
        rf_available=False,
        data_mode="live",
        source="open_waters",
        station="OW-01",
        position_at="2026-01-10T06:00:00.000Z",
        age_s=180.0,
        mmsi="999400001",
    )
    a1 = assess_risk(live_record, config=RiskConfig(fp_cost=1.0, fn_cost=2.0))
    a2 = assess_risk(live_record, config=RiskConfig(fp_cost=1.0, fn_cost=2.0))
    assert a1.input_hash == a2.input_hash
    assert a1.risk_score == a2.risk_score
    assert a1.data_mode == "live"
    assert a1.performance_claim_allowed is False
    assert "不可宣稱偵測效能指標" in a1.disclaimer
    assert "ais_only" in a1.disclaimer
    assert a1.contributing_factors

    a_diff_cost = assess_risk(live_record, config=RiskConfig(fp_cost=4.0, fn_cost=1.0))
    assert a_diff_cost.threshold_used > a1.threshold_used
    assert a_diff_cost.input_hash != a1.input_hash

    syn_record = dataclasses.replace(live_record, data_mode="synthetic", source="synthetic")
    a_syn = assess_risk(syn_record)
    assert a_syn.performance_claim_allowed is True


def test_fusion_inference_records_append_only_and_persistence(database: Database) -> None:
    record = build_feature_record(
        _sample_ais_only_features(),
        rf_available=False,
        data_mode="live",
        source="digitraffic",
        station="FI-01",
        position_at="2026-01-10T06:00:00.000Z",
        age_s=90.0,
        mmsi="999500001",
    )
    assessment = assess_risk(record)
    fix = TrackFixInput(
        lat=24.0,
        lon=120.0,
        sog_kn=10.0,
        cog_deg=90.0,
        position_at="2026-01-10T06:00:00.000Z",
        source="digitraffic",
        station="FI-01",
        age_s=90.0,
        mmsi="999500001",
    )
    predictions = predict_track_positions(fix)
    anomalies = detect_all_anomalies(
        [
            TrackSamplePoint(
                mmsi="999500001",
                lat=24.0,
                lon=120.0,
                sog_kn=12.0,
                cog_deg=90.0,
                position_at="2026-01-10T06:00:00.000Z",
                position_at_ms=1_768_024_800_000,
                source="digitraffic",
                station="FI-01",
                age_s=90.0,
            ),
            TrackSamplePoint(
                mmsi="999500001",
                lat=24.0,
                lon=120.1,
                sog_kn=10.0,
                cog_deg=90.0,
                position_at="2026-01-10T07:00:00.000Z",
                position_at_ms=1_768_028_400_000,
                source="digitraffic",
                station="FI-01",
                age_s=90.0,
            ),
        ],
        data_mode="live",
    )

    with database.transaction():
        feature_id = repository.save_feature_record(database, record)
        inference_id = repository.save_inference_record(database, assessment)
        pred_ids = repository.save_prediction_points(database, fix, predictions, is_coasting=False)
        anomaly_ids = repository.save_anomalies(database, anomalies)

    assert feature_id.startswith("ftr-")
    assert inference_id.startswith("inf-")
    assert len(pred_ids) == 3
    assert len(anomaly_ids) == 1

    rows, total = repository.list_inference_records(database, limit=10, offset=0)
    assert total == 1
    assert rows[0]["inference_id"] == inference_id

    # append-only trigger 必須在 SQLite 與 PostgreSQL 皆阻擋 UPDATE / DELETE
    for sql in (
        "UPDATE fusion_inference_records SET risk_level = 'low'",
        "DELETE FROM fusion_inference_records",
    ):
        with pytest.raises((Exception, psycopg.Error), match="僅允許新增"):
            with database.transaction():
                database.execute(sql)


def test_fusion_rest_api_end_to_end_and_strict_openapi(client: TestClient) -> None:
    # 1. Feature dictionary
    dict_resp = client.get("/api/fusion/feature-dictionary")
    assert dict_resp.status_code == 200
    dict_data = dict_resp.json()
    assert dict_data["feature_version"] == FEATURE_VERSION
    assert set(dict_data["rf_feature_names"]) == set(RF_FEATURE_NAMES)

    # 2. Evaluate endpoint (ais_only)
    eval_resp = client.post(
        "/api/fusion/evaluate",
        json={"split_mode": "by_vessel", "mode": "ais_only", "seed": 42, "sample_count": 120},
    )
    assert eval_resp.status_code == 200
    eval_data = eval_resp.json()
    assert eval_data["dataset_is_synthetic"] is True
    assert eval_data["logistic"]["contract"]["mode"] == "ais_only"
    assert eval_data["rule_baseline"]["contract"]["mode"] == "ais_only"

    # 3. Predict track endpoint with persist=True
    pred_resp = client.post(
        "/api/fusion/predict-track",
        json={
            "lat": 24.0,
            "lon": 120.0,
            "sog_kn": 10.0,
            "cog_deg": 60.0,
            "position_at": "2026-01-10T06:00:00.000Z",
            "source": "digitraffic",
            "station": "FI-01",
            "age_s": 120.0,
            "horizons_s": [300, 900],
            "now": "2026-01-10T06:50:00.000Z",
            "persist": True,
        },
    )
    assert pred_resp.status_code == 200
    pred_data = pred_resp.json()
    assert len(pred_data["predictions"]) == 2
    assert pred_data["coasting"]["is_coasting"] is True
    assert len(pred_data["persisted_prediction_ids"]) == 2

    # 4. Analyze risk endpoint rejects fake RF when rf_available=False
    bad_resp = client.post(
        "/api/fusion/analyze-risk",
        json={
            "features": _sample_full_features(),
            "rf_available": False,
            "data_mode": "live",
            "source": "digitraffic",
            "position_at": "2026-01-10T06:00:00.000Z",
        },
    )
    assert bad_resp.status_code == 422

    # 5. Analyze risk endpoint (live AIS-only) with persist=True
    risk_resp = client.post(
        "/api/fusion/analyze-risk",
        json={
            "features": _sample_ais_only_features(),
            "rf_available": False,
            "data_mode": "live",
            "source": "digitraffic",
            "station": "FI-01",
            "position_at": "2026-01-10T06:00:00.000Z",
            "age_s": 120.0,
            "persist": True,
        },
    )
    assert risk_resp.status_code == 200
    risk_data = risk_resp.json()
    assert risk_data["performance_claim_allowed"] is False
    assert risk_data["rf_missing"] == 1.0
    assert risk_data["inference_id"] is not None
    assert risk_data["feature_record_id"] is not None

    # 6. List persisted inference audit records
    list_resp = client.get("/api/fusion/inferences?limit=10&offset=0")
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == 1
    assert list_data["items"][0]["inference_id"] == risk_data["inference_id"]

    # 7. Strict OpenAPI: zero additionalProperties: true anywhere in /api/fusion/* schemas
    spec: dict[str, Any] = create_app().openapi()
    fusion_paths = {k: v for k, v in spec["paths"].items() if k.startswith("/api/fusion/")}
    assert len(fusion_paths) == 5
    assert _collect_additional_properties_true(fusion_paths) == []
    fusion_schema_names = [
        name
        for name in spec["components"]["schemas"]
        if name.startswith(
            (
                "Feature",
                "Evaluate",
                "Confusion",
                "Model",
                "Failure",
                "Comparison",
                "Predict",
                "Coasting",
                "Fusion",
                "AnalyzeRisk",
                "ContributingFactor",
                "RiskAssessment",
                "InferenceRecord",
            )
        )
    ]
    for name in fusion_schema_names:
        hits = _collect_additional_properties_true(spec["components"]["schemas"][name], name)
        assert hits == [], f"Schema {name} 含有 additionalProperties: true: {hits}"

    # 8. Regression: high learning_rate * l2_lambda must stay numerically finite
    extreme_resp = client.post(
        "/api/fusion/evaluate",
        json={"l2_lambda": 10.0, "learning_rate": 2.0, "epochs": 250, "sample_count": 40},
    )
    assert extreme_resp.status_code == 200
    extreme_data = extreme_resp.json()
    contract = extreme_data["logistic"]["contract"]
    assert contract["weights"]
    assert all(isinstance(w, (int, float)) and math.isfinite(w) for w in contract["weights"])
    assert isinstance(contract["bias"], (int, float)) and math.isfinite(contract["bias"])
    assert extreme_data["logistic"]["confusion"]["total"] == extreme_data["test_size"]


def test_review_regressions_validation_and_hashing() -> None:
    # Minor: invalid ISO position_at rejected by build_feature_record
    with pytest.raises(ValueError, match="ISO 8601"):
        build_feature_record(
            _sample_ais_only_features(),
            rf_available=False,
            data_mode="live",
            source="digitraffic",
            station=None,
            position_at="not-a-timestamp",
            age_s=10.0,
        )

    # Minor: blank/whitespace source and invalid uncertainty parameters rejected
    blank_fix = TrackFixInput(
        lat=24.0,
        lon=120.0,
        sog_kn=8.0,
        cog_deg=90.0,
        position_at="2026-01-10T06:00:00.000Z",
        source="   ",
        station=None,
        age_s=10.0,
    )
    with pytest.raises(ValueError, match="source"):
        predict_track_positions(blank_fix)

    valid_fix = dataclasses.replace(blank_fix, source="digitraffic")
    for bad_sigma in (-1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="speed_sigma_kn"):
            predict_track_positions(valid_fix, speed_sigma_kn=bad_sigma)
        with pytest.raises(ValueError, match="speed_sigma_kn"):
            assess_coasting(
                valid_fix,
                now="2026-01-10T06:10:00.000Z",
                speed_sigma_kn=bad_sigma,
            )

    # Critical: _sigmoid rejects non-finite logit before clamping
    from api.fusion.models import _sigmoid

    for bad_z in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="有限"):
            _sigmoid(bad_z)

    # Major: same full record under full vs ais_only model must yield distinct input_hash
    full_record = build_feature_record(
        _sample_full_features(),
        rf_available=True,
        data_mode="synthetic",
        source="synthetic",
        station="SYN-01",
        position_at="2026-01-10T06:00:00.000Z",
        age_s=60.0,
    )
    as_full = assess_risk(full_record, model=RuleBasedRiskModel(mode="full", threshold=0.5))
    as_ais = assess_risk(full_record, model=RuleBasedRiskModel(mode="ais_only", threshold=0.5))
    assert as_full.mode == "full"
    assert as_ais.mode == "ais_only"
    assert as_full.input_hash != as_ais.input_hash

    # Major: feature_version mismatch must be rejected
    mismatched = dataclasses.replace(full_record, feature_version="fusion-features-legacy")
    with pytest.raises(ValueError, match="特徵版本不相容"):
        assess_risk(mismatched, model=RuleBasedRiskModel(mode="full", threshold=0.5))

    # Major: antimeridian loitering & rendezvous must stay near +-180 deg, not jump to 0 deg
    base_ms = 1_767_225_600_000

    def pt_at(mmsi: str, offset_s: int, lat: float, lon: float, sog: float) -> TrackSamplePoint:
        ms = base_ms + offset_s * 1000
        hh = (ms // 3_600_000) % 24
        mm = (ms // 60_000) % 60
        ss = (ms // 1000) % 60
        return TrackSamplePoint(
            mmsi=mmsi,
            lat=lat,
            lon=lon,
            sog_kn=sog,
            cog_deg=0.0,
            position_at=f"2026-01-01T{hh:02d}:{mm:02d}:{ss:02d}.000Z",
            position_at_ms=ms,
            source="synthetic",
            station="SYN-01",
            age_s=10.0,
        )

    am_points = [
        # Loitering straddling the antimeridian (179.999 / -179.999)
        pt_at("999600001", 0, 10.0, 179.999, 5.0),
        pt_at("999600001", 1200, 10.0, -179.999, 5.0),
        pt_at("999600001", 2400, 10.0, 179.999, 5.0),
        pt_at("999600001", 3600, 10.0, -179.999, 5.0),
        pt_at("999600001", 4800, 10.0, 179.999, 5.0),
        # Rendezvous straddling the antimeridian (179.9995 / -179.9995)
        pt_at("999600002", 6000, 12.0, 179.9995, 0.4),
        pt_at("999600003", 6060, 12.0, -179.9995, 0.4),
    ]
    am_anomalies = detect_all_anomalies(am_points, data_mode="synthetic")
    loiter = [a for a in am_anomalies if a.anomaly_type == "loitering"]
    rendez = [a for a in am_anomalies if a.anomaly_type == "rendezvous"]
    assert len(loiter) == 1
    assert abs(loiter[0].lon) > 179.0
    assert len(rendez) == 1
    assert abs(rendez[0].lon) > 179.0
