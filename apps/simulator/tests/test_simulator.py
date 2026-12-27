"""全部由寫出的檔案驗證模擬器行為（資料皆為合成）。"""

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

import pytest

from simulator.messages import Message, assign_event_ids
from simulator.output import write_batch
from simulator.scenario import build_scenario

SOURCES = ("ais", "rf", "heartbeat")
METRICS = (
    "received",
    "unique",
    "duplicate",
    "late_arrival",
    "missing_value",
    "quarantined",
    "time_corrected",
    "format_normalized",
)
PAYLOAD_KEYS = {
    "ais": ["mmsi", "timestamp", "lat", "lon", "sog", "cog", "ship_type", "station_id"],
    "rf": [
        "event_id",
        "timestamp",
        "station_id",
        "freq_mhz",
        "signal_strength_dbm",
        "estimated_lat",
        "estimated_lon",
        "position_uncertainty_m",
        "fingerprint_id",
    ],
    "heartbeat": ["station_id", "timestamp", "status", "clock_offset_ms", "buffered_records"],
}
TYPE_SEEDS = range(1, 11)
MAIN_SEEDS = (1, 7, 42)
ALL_SEEDS = (*TYPE_SEEDS, 42)
# 指紋與訊號調整前的基準輸出摘要：payload 排序後以換行串接
BASE_DIGESTS = {
    (1, "ais"): "e64b3a577f27ee33f167244db450faad6b54d95bb61e30e3a3c16f5c9750fbf9",
    (1, "heartbeat"): "c2b2be1ea73d131ecac536a1f798e46fa84a02070fa955c0a2406aabc770dc2c",
    (7, "ais"): "4700eb429eff88d2c71a8d75c6349785199b186909f1f0bae6b88749944ac3ea",
    (7, "heartbeat"): "5a21ed76ddb3bdb97d8b060ac92d5518580f4f39c2f1588c5f6af9643be206fb",
    (42, "ais"): "9ccf820a677055e00b17d8abec0e6290da8d023d379bef57f37f03acaa34bb47",
    (42, "heartbeat"): "1fc5ae60831e32b8a8357e6b7e5fc07d6d13c456e64c913522a1f433badc2f81",
}


@dataclass
class Record:
    """以 (source, content_hash) 為單位的不重複訊息。"""

    source: str
    digest: str
    text: str
    payload: dict
    received: list[datetime]
    reported: datetime
    true: datetime
    station_id: str | None


@dataclass
class Batch:
    raw: bytes
    truth_bytes: bytes
    lines: list[dict]
    truth: dict
    records: list[Record]
    label_sets: dict[tuple[str, str], frozenset[str]] = field(default_factory=dict)

    def of(self, source: str) -> list[Record]:
        return [r for r in self.records if r.source == source]

    def members(self, source: str, label: str) -> frozenset[str]:
        # 逐筆比對時重複建立集合太慢，故快取
        key = (source, label)
        if key not in self.label_sets:
            self.label_sets[key] = frozenset(self.truth["members"][source][label])
        return self.label_sets[key]


def parse_time(value: str | int) -> datetime:
    if isinstance(value, int):
        seconds = value / 1000 if value > 10**11 else value
        return datetime.fromisoformat("1970-01-01T00:00:00+00:00") + timedelta(seconds=seconds)
    return datetime.fromisoformat(value)


@pytest.fixture(scope="session")
def load(tmp_path_factory: pytest.TempPathFactory):
    @cache
    def _load(seed: int) -> Batch:
        root = tmp_path_factory.mktemp(f"seed{seed}")
        result = write_batch(seed, root / "raw", root / "gt")
        raw = result.raw_path.read_bytes()
        truth_bytes = result.ground_truth_path.read_bytes()
        truth = json.loads(truth_bytes)
        lines = [json.loads(line) for line in raw.decode().split("\n")[:-1]]
        grouped: dict[tuple[str, str], Record] = {}
        for line in lines:
            source, text = line["source"], line["payload"]
            digest = hashlib.sha256(text.encode()).hexdigest()
            record = grouped.get((source, digest))
            if record is None:
                payload = json.loads(text)
                reported = parse_time(payload["timestamp"])
                corrected = digest in truth["members"][source]["time_corrected"]
                record = Record(
                    source,
                    digest,
                    text,
                    payload,
                    [],
                    reported,
                    reported - timedelta(seconds=90 if corrected else 0),
                    payload["station_id"],
                )
                grouped[source, digest] = record
            record.received.append(parse_time(line["received_at"]))
        return Batch(raw, truth_bytes, lines, truth, list(grouped.values()))

    return _load


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def ais_track(batch: Batch, mmsi: str) -> list[Record]:
    return sorted((r for r in batch.of("ais") if r.payload["mmsi"] == mmsi), key=lambda r: r.true)


def test_determinism(tmp_path: Path, load) -> None:
    first = load(42)
    again = write_batch(42, tmp_path / "raw", tmp_path / "gt")
    assert again.raw_path.read_bytes() == first.raw
    assert again.ground_truth_path.read_bytes() == first.truth_bytes
    assert load(1).raw != load(7).raw


def test_file_contract(load) -> None:
    batch = load(42)
    assert batch.truth["raw_sha256"] == hashlib.sha256(batch.raw).hexdigest()
    assert batch.truth["raw_file"] == "seed-42.jsonl"
    assert batch.truth["synthetic"] is True
    assert batch.truth_bytes.endswith(b"}\n")
    assert b"\r" not in batch.raw and batch.raw.endswith(b"\n")
    pattern = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")
    for line in batch.lines:
        assert list(line) == ["source", "received_at", "payload"]
        assert pattern.fullmatch(line["received_at"])
        assert list(json.loads(line["payload"])) == PAYLOAD_KEYS[line["source"]]
    received = [line["received_at"] for line in batch.lines]
    assert received == sorted(received)
    event_ids = [r.payload["event_id"] for r in batch.of("rf")]
    assert len(event_ids) == len(set(event_ids))


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_counts_match_raw_and_members(load, seed: int) -> None:
    batch = load(seed)
    counts = batch.truth["counts"]
    for source in SOURCES:
        records = batch.of(source)
        received = sum(len(r.received) for r in records)
        assert counts[source]["received"] == received
        assert counts[source]["unique"] == len(records)
        assert counts[source]["duplicate"] == received - len(records)
        assert batch.truth["members"][source]["duplicate"] == {
            r.digest: len(r.received) - 1 for r in records if len(r.received) > 1
        }
        assert all(len(r.received) <= 3 for r in records)
        assert counts[source]["duplicate"] == sum(
            batch.truth["members"][source]["duplicate"].values()
        )
        for metric in METRICS[3:]:
            listed = batch.truth["members"][source][metric]
            assert listed == sorted(set(listed))
            assert counts[source][metric] == len(listed)
            assert set(listed) <= {r.digest for r in records}
    for metric in METRICS:
        assert counts["total"][metric] == sum(counts[s][metric] for s in SOURCES)


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_all_injection_types_present(load, seed: int) -> None:
    batch = load(seed)
    total = batch.truth["counts"]["total"]
    for metric in METRICS:
        assert total[metric] > 0, metric
    injections = batch.truth["injections"]
    assert len(injections["clock_offset"]) == 1
    assert len(injections["ais_gap"]) == 3
    assert len(injections["dark_target"]) == 4
    assert len(injections["implausible_jump"]) == 3
    assert len(injections["station_degraded"]) == 3
    gap_ships = {g["mmsi"] for g in injections["ais_gap"]}
    assert gap_ships.isdisjoint(j["mmsi"] for j in injections["implausible_jump"])


@pytest.mark.parametrize("seed", TYPE_SEEDS)
def test_value_types_and_format_members(load, seed: int) -> None:
    batch = load(seed)

    def number(value: object, low: float = -math.inf, high: float = math.inf) -> bool:
        return type(value) in (int, float) and low <= value <= high

    def text(value: object) -> bool:
        return isinstance(value, str) and value != ""

    for record in batch.records:
        p = record.payload
        position = [p[k] for k in ("lat", "lon", "estimated_lat", "estimated_lon") if k in p]
        odd_time = not (
            isinstance(p["timestamp"], str)
            and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", p["timestamp"])
        )
        odd_position = any(v is not None and round(v, 5) != v for v in position)
        is_member = record.digest in batch.members(record.source, "format_normalized")
        assert is_member == (odd_time or odd_position)
        if record.digest in batch.members(record.source, "missing_value"):
            continue
        assert type(p["timestamp"]) in (str, int)
        assert text(p["station_id"])
        if record.source == "ais":
            assert re.fullmatch(r"999\d{6}", p["mmsi"])
            assert text(p["ship_type"])
            assert number(p["lat"], -90, 90) and number(p["lon"], -180, 180)
            assert number(p["sog"], 0, 102.2)
            assert number(p["cog"], 0, 360) and p["cog"] < 360
        elif record.source == "rf":
            assert text(p["event_id"])
            assert number(p["estimated_lat"], -90, 90)
            assert number(p["estimated_lon"], -180, 180)
            assert number(p["freq_mhz"]) and p["freq_mhz"] > 0
            assert number(p["position_uncertainty_m"]) and p["position_uncertainty_m"] > 0
            assert number(p["signal_strength_dbm"])
            assert p["fingerprint_id"] is None or isinstance(p["fingerprint_id"], str)
        else:
            assert p["status"] in ("online", "degraded", "offline")
            assert type(p["clock_offset_ms"]) is int
            assert type(p["buffered_records"]) is int and p["buffered_records"] >= 0


@pytest.mark.parametrize("seed", TYPE_SEEDS)
def test_missing_offset_and_late(load, seed: int) -> None:
    batch = load(seed)
    nulls = {
        r.digest
        for r in batch.of("ais")
        if any(r.payload[k] is None for k in ("lat", "lon", "sog"))
    }
    for label in ("missing_value", "quarantined"):
        assert batch.members("ais", label) == nulls
        assert not batch.members("rf", label) and not batch.members("heartbeat", label)

    start = parse_time("2026-01-01T06:00:00Z")
    for record in batch.records:
        affected = record.station_id == "ST-02" and record.true >= start
        assert affected == (record.digest in batch.members(record.source, "time_corrected"))
        delay = (min(record.received) - record.true).total_seconds()
        if record.digest in batch.members(record.source, "late_arrival"):
            assert delay >= 600 and record.source != "heartbeat"
        else:
            assert 0.2 <= delay <= 5
        assert all(1 <= (t - min(record.received)).total_seconds() <= 120 for t in sorted(record.received)[1:])
    for heartbeat in batch.of("heartbeat"):
        offset = (heartbeat.reported - heartbeat.true).total_seconds() * 1000
        assert heartbeat.payload["clock_offset_ms"] == offset


@pytest.mark.parametrize("seed", TYPE_SEEDS)
def test_outage_status_and_buffered_records(load, seed: int) -> None:
    batch = load(seed)
    late = [
        r
        for r in batch.records
        if r.source != "heartbeat" and r.digest in batch.members(r.source, "late_arrival")
    ]
    degraded = sorted(
        (r.station_id, r.true) for r in batch.of("heartbeat") if r.payload["status"] == "degraded"
    )
    windows: list[list] = []
    for station, moment in degraded:
        if windows and windows[-1][0] == station and moment - windows[-1][2] == timedelta(minutes=1):
            windows[-1][2] = moment
        else:
            windows.append([station, moment, moment])
    assert len(windows) == 3
    assert all(end - begin == timedelta(minutes=39) for _, begin, end in windows)
    # 標籤的 end 是第一筆恢復的心跳，即最後一筆 degraded 的下一分鐘
    listed = [
        (w["station_id"], parse_time(w["start"]), parse_time(w["end"]))
        for w in batch.truth["injections"]["station_degraded"]
    ]
    assert listed == sorted(
        ((s, begin, end + timedelta(minutes=1)) for s, begin, end in windows),
        key=lambda w: w[1],
    )

    def window_of(record: Record) -> bool:
        return any(
            record.station_id == s and begin <= record.true < begin + timedelta(minutes=40)
            for s, begin, _ in windows
        )

    assert all(window_of(r) for r in late)
    in_window = [r for r in batch.records if r.source != "heartbeat" and window_of(r)]
    assert 0.3 < len(late) / len(in_window) < 0.7
    assert len(batch.of("heartbeat")) == 3 * 1440
    for heartbeat in batch.of("heartbeat"):
        assert heartbeat.payload["status"] in ("online", "degraded")
        expected = sum(
            1
            for r in late
            if r.station_id == heartbeat.station_id
            and r.true <= heartbeat.true < min(r.received)
        )
        assert heartbeat.payload["buffered_records"] == expected


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_outage_end_is_first_recovered_heartbeat(load, seed: int) -> None:
    batch = load(seed)
    online = {
        (r.station_id, r.true) for r in batch.of("heartbeat") if r.payload["status"] == "online"
    }
    for window in batch.truth["injections"]["station_degraded"]:
        assert (window["station_id"], parse_time(window["end"])) in online


def test_outage_labels_cover_offset_station(load) -> None:
    # 確保上述窗口比對確實涵蓋時鐘偏移後的 ST-02，而非恰好沒抽到
    offset_start = parse_time("2026-01-01T06:00:00Z")
    assert any(
        w["station_id"] == "ST-02" and parse_time(w["start"]) >= offset_start
        for seed in TYPE_SEEDS
        for w in load(seed).truth["injections"]["station_degraded"]
    )


def test_required_overlaps_for_default_seed(load) -> None:
    batch = load(42)
    duplicated = set(batch.truth["members"]["ais"]["duplicate"])
    assert duplicated & batch.members("ais", "missing_value")
    assert duplicated & batch.members("ais", "late_arrival")


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_ais_gap(load, seed: int) -> None:
    batch = load(seed)
    detections = {r.payload["event_id"]: r for r in batch.of("rf")}
    for gap in batch.truth["injections"]["ais_gap"]:
        before = parse_time(gap["last_ais_before"])
        after = parse_time(gap["first_ais_after"])
        times = [r.true for r in ais_track(batch, gap["mmsi"])]
        assert before in times and after in times
        assert not [t for t in times if before < t < after]
        assert after - before >= timedelta(hours=2)
        assert len(gap["rf_event_ids"]) >= 3
        assert all(before < detections[i].true < after for i in gap["rf_event_ids"])


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_dark_targets_are_away_from_ais(load, seed: int) -> None:
    batch = load(seed)
    detections = {r.payload["event_id"]: r for r in batch.of("rf")}
    positions = [
        (r.true, (r.payload["lat"], r.payload["lon"]))
        for r in batch.of("ais")
        if r.payload["lat"] is not None
    ]
    for target in batch.truth["injections"]["dark_target"]:
        assert 3 <= len(target["rf_event_ids"]) <= 5
        for event_id in target["rf_event_ids"]:
            record = detections[event_id]
            p = record.payload
            assert 24.45 <= p["estimated_lat"] <= 24.95
            assert 122.80 <= p["estimated_lon"] <= 122.90
            here = (p["estimated_lat"], p["estimated_lon"])
            nearby = [
                pos for t, pos in positions if abs((t - record.true).total_seconds()) <= 120
            ]
            assert nearby
            assert min(distance_m(here, pos) for pos in nearby) >= 5000


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_implausible_jump(load, seed: int) -> None:
    batch = load(seed)
    for jump in batch.truth["injections"]["implausible_jump"]:
        track = ais_track(batch, jump["mmsi"])
        index = next(i for i, r in enumerate(track) if r.digest == jump["content_hash"])
        before, report, after = track[index - 1 : index + 2]
        assert report.true == parse_time(jump["event_time"])
        a, b, c = [(r.payload["lat"], r.payload["lon"]) for r in (before, report, after)]
        assert 24.45 <= b[0] <= 24.95001 and 122.02 <= b[1] <= 122.70001
        # 回報間隔相等，故直線上的預期位置即前後兩點的中點
        expected = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
        assert distance_m(b, expected) == pytest.approx(5 * 1852, rel=0.1)
        for neighbour, point in ((before, a), (after, c)):
            hours = abs((report.true - neighbour.true).total_seconds()) / 3600
            assert distance_m(point, b) / 1852 / hours > 120


def test_raw_file_reveals_no_labels(load) -> None:
    batch = load(42)
    keys = {key for r in batch.records for key in r.payload}
    assert keys == {key for names in PAYLOAD_KEYS.values() for key in names}


def rf_by_emitter(seed: int) -> dict[str, list[Message]]:
    # 原始檔不含發射源，需由場景取得注入標籤
    grouped: dict[str, list[Message]] = {}
    for message in build_scenario(seed).messages:
        if message.source == "rf":
            grouped.setdefault(message.emitter, []).append(message)
    return grouped


def fingerprints_by_emitter(seed: int) -> dict[str, str]:
    result: dict[str, str] = {}
    for emitter, messages in rf_by_emitter(seed).items():
        values = {m.payload["fingerprint_id"] for m in messages} - {None}
        assert len(values) == 1, emitter
        result[emitter] = str(values.pop())
    return result


def signals(seed: int, dark: bool) -> list[float]:
    return [
        float(m.payload["signal_strength_dbm"])
        for emitter, messages in rf_by_emitter(seed).items()
        if emitter.startswith("DT") == dark
        for m in messages
    ]


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_fingerprints_do_not_follow_mmsi(seed: int) -> None:
    fingerprints = fingerprints_by_emitter(seed)
    assert len(set(fingerprints.values())) == len(fingerprints) == 44
    vessels = [fingerprints[e] for e in sorted(fingerprints) if not e.startswith("DT")]
    assert vessels != sorted(vessels)


def test_dark_fingerprints_are_not_the_highest() -> None:
    def mixed(seed: int) -> bool:
        fingerprints = fingerprints_by_emitter(seed)
        dark = [v for e, v in fingerprints.items() if e.startswith("DT")]
        vessels = [v for e, v in fingerprints.items() if not e.startswith("DT")]
        return min(dark) < max(vessels)

    assert any(mixed(seed) for seed in TYPE_SEEDS)


@pytest.mark.parametrize("seed", MAIN_SEEDS)
def test_signal_ranges_overlap(seed: int) -> None:
    assert max(signals(seed, dark=False)) > min(signals(seed, dark=True))


def test_some_dark_detections_are_weak() -> None:
    dark = [value for seed in TYPE_SEEDS for value in signals(seed, dark=True)]
    weak = sum(1 for value in dark if value < -80.0)
    assert 0 < weak / len(dark) < 0.15


@pytest.mark.parametrize("seed", MAIN_SEEDS)
@pytest.mark.parametrize("source", ("ais", "heartbeat"))
def test_ais_and_heartbeat_match_base(load, seed: int, source: str) -> None:
    text = "\n".join(sorted(r.text for r in load(seed).of(source)))
    assert hashlib.sha256(text.encode()).hexdigest() == BASE_DIGESTS[seed, source]


def test_event_ids_ignore_emitter_names() -> None:
    def numbering(emitters: tuple[str, str]) -> list[str]:
        detections = [
            Message(
                source="rf",
                station_id="ST-01",
                true_s=100,
                emitter=emitter,
                payload={"event_id": None, "estimated_lat": lat, "estimated_lon": 122.5},
            )
            for emitter, lat in zip(emitters, (24.8, 24.6))
        ]
        originals = list(detections)
        assign_event_ids(detections)
        return [str(m.payload["event_id"]) for m in originals]

    assert numbering(("999000001", "DT-01")) == numbering(("DT-01", "999000001"))
