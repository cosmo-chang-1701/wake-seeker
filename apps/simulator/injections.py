"""八類異常注入。每個注入只在實際改變資料時留下標籤。"""

import json
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from simulator import settings
from simulator.geo import offset_position
from simulator.messages import (
    Message,
    PayloadValue,
    make_heartbeat,
    make_rf,
    make_vessel_rf,
)
from simulator.motion import Vessel, state_at, turns_between
from simulator.timefmt import format_utc, to_datetime

METERS_PER_NM = 1852.0


@dataclass(frozen=True)
class Gap:
    mmsi: str
    start_s: int
    last_ais_s: int
    first_ais_s: int


@dataclass(frozen=True)
class Jump:
    mmsi: str
    time_s: int
    lat: float
    lon: float


@dataclass(frozen=True)
class Outage:
    station_id: str
    start_s: int

    def covers(self, time_s: int) -> bool:
        return self.start_s <= time_s < self.start_s + settings.OUTAGE_DURATION_S


def ais_times(vessel: Vessel) -> range:
    return range(vessel.ais_phase_s, settings.PERIOD_SECONDS, settings.AIS_INTERVAL_S)


# --- 注入 6：AIS 消失 ---


def plan_gaps(rng: random.Random, vessels: list[Vessel]) -> list[Gap]:
    gaps: list[Gap] = []
    for vessel in vessels:
        start = rng.randint(*settings.GAP_START_RANGE_S)
        times = ais_times(vessel)
        end = start + settings.GAP_DURATION_S
        gaps.append(
            Gap(
                mmsi=vessel.mmsi,
                start_s=start,
                last_ais_s=max(t for t in times if t < start),
                first_ais_s=min(t for t in times if t >= end),
            )
        )
    return gaps


def top_up_gap_rf(
    rng: random.Random, vessel: Vessel, gap: Gap, detections: list[Message]
) -> list[Message]:
    """補足空窗內的偵測數，讓關聯階段有足夠的 RF 證據。"""
    used = {
        m.true_s
        for m in detections
        if m.emitter == vessel.mmsi and gap.last_ais_s < m.true_s < gap.first_ais_s
    }
    extra: list[Message] = []
    while len(used) < settings.GAP_MIN_RF:
        time_s = rng.randrange(gap.start_s, gap.start_s + settings.GAP_DURATION_S)
        if time_s in used:
            continue
        used.add(time_s)
        extra.append(make_vessel_rf(rng, vessel, time_s))
    return extra


# --- 注入 7：無 AIS 目標 ---


def _longest_dark_span_s() -> int:
    """起始時間保留最長的偵測序列，使所有偵測落在期間內。"""
    return settings.DARK_DETECTION_RANGE[1] * settings.DARK_INTERVAL_RANGE_S[1]


def _make_dark_rf(
    rng: random.Random,
    number: int,
    time_s: int,
    lat: float,
    lon: float,
    freq_mhz: float,
    fingerprint_id: str,
) -> Message:
    return make_rf(
        rng,
        f"DT-{number:02d}",
        time_s,
        lat,
        lon,
        freq_mhz,
        fingerprint_id,
        settings.DARK_SIGNAL_RANGE_DBM,
    )


def generate_drifting_targets(
    rng: random.Random,
    fingerprints: list[str],
    first_number: int,
    lat_range: tuple[float, float],
    lon_range: tuple[float, float],
) -> list[Message]:
    """在指定範圍內起始並小幅漂移的目標（remote 與 lane 僅範圍不同）。"""
    detections: list[Message] = []
    longest = _longest_dark_span_s()
    for number, fingerprint_id in enumerate(fingerprints, start=first_number):
        lat = rng.uniform(*lat_range)
        lon = rng.uniform(*lon_range)
        freq = rng.uniform(*settings.RF_FREQ_RANGE_MHZ)
        time_s = rng.randrange(settings.PERIOD_SECONDS - longest)
        for _ in range(rng.randint(*settings.DARK_DETECTION_RANGE)):
            drift = settings.DARK_DRIFT_DEG
            lat = min(max(lat + rng.uniform(-drift, drift), lat_range[0]), lat_range[1])
            lon = min(max(lon + rng.uniform(-drift, drift), lon_range[0]), lon_range[1])
            detections.append(
                _make_dark_rf(rng, number, time_s, lat, lon, freq, fingerprint_id)
            )
            time_s += rng.randint(*settings.DARK_INTERVAL_RANGE_S)
    return detections


def generate_near_vessel_targets(
    rng: random.Random,
    fingerprints: list[str],
    first_number: int,
    vessels: list[Vessel],
) -> list[Message]:
    """緊鄰某艘船的目標：每次偵測位於該船真實位置加上固定位移。"""
    detections: list[Message] = []
    longest = _longest_dark_span_s()
    for number, fingerprint_id in enumerate(fingerprints, start=first_number):
        vessel = rng.choice(vessels)
        separation = rng.uniform(*settings.DARK_NEAR_SEPARATION_RANGE_M)
        bearing = rng.uniform(0.0, 2 * math.pi)
        freq = rng.uniform(*settings.RF_FREQ_RANGE_MHZ)
        time_s = rng.randrange(settings.PERIOD_SECONDS - longest)
        for _ in range(rng.randint(*settings.DARK_DETECTION_RANGE)):
            state = state_at(vessel, time_s)
            lat, lon = offset_position(
                state.lat,
                state.lon,
                separation * math.cos(bearing),
                separation * math.sin(bearing),
            )
            detections.append(
                _make_dark_rf(rng, number, time_s, lat, lon, freq, fingerprint_id)
            )
            time_s += rng.randint(*settings.DARK_INTERVAL_RANGE_S)
    return detections


# --- 注入 8：位置跳變 ---


def _inside_vessel_area(lat: float, lon: float) -> bool:
    lat_low, lat_high = settings.VESSEL_LAT_RANGE
    lon_low, lon_high = settings.VESSEL_LON_RANGE
    return lat_low <= lat <= lat_high and lon_low <= lon <= lon_high


def plan_jump(rng: random.Random, vessel: Vessel) -> Jump:
    """挑一筆前後都沒有折返的回報，沿航向垂直方向位移。"""
    low, high = settings.JUMP_TIME_RANGE_S
    step = settings.AIS_INTERVAL_S
    candidates = [
        t
        for t in ais_times(vessel)
        if low <= t <= high and not turns_between(vessel, t - step, t + step)
    ]
    rng.shuffle(candidates)
    distance = settings.JUMP_DISTANCE_NM * METERS_PER_NM
    for time_s in candidates:
        state = state_at(vessel, time_s)
        course = math.radians(state.cog)
        sides = [1, -1]
        rng.shuffle(sides)
        for side in sides:
            lat, lon = offset_position(
                state.lat,
                state.lon,
                -math.sin(course) * side * distance,
                math.cos(course) * side * distance,
            )
            if _inside_vessel_area(lat, lon):
                return Jump(vessel.mmsi, time_s, lat, lon)
    raise RuntimeError(f"船舶 {vessel.mmsi} 找不到可注入位置跳變的回報")


# --- 注入 2：補傳延遲 ---


def plan_outages(rng: random.Random) -> list[Outage]:
    """期間均分為數段、各段一次，使中斷窗互不重疊也不相連。"""
    segment = settings.PERIOD_SECONDS // settings.OUTAGE_COUNT
    step = settings.HEARTBEAT_INTERVAL_S
    outages: list[Outage] = []
    for index in range(settings.OUTAGE_COUNT):
        station_id = rng.choice(settings.STATIONS)[0]
        latest = segment - settings.OUTAGE_DURATION_S - step
        start = index * segment + rng.randrange(step, latest, step)
        outages.append(Outage(station_id, start))
    return outages


def apply_late(
    rng: random.Random, messages: list[Message], outages: list[Outage]
) -> None:
    for message in messages:
        in_outage = any(
            o.station_id == message.station_id and o.covers(message.true_s)
            for o in outages
        )
        if in_outage and rng.random() < settings.LATE_RATE:
            message.latency_ms += rng.randint(*settings.LATE_DELAY_RANGE_MS)
            message.late = True


def generate_heartbeats(
    outages: list[Outage], delayed: list[Message]
) -> list[Message]:
    heartbeats: list[Message] = []
    for station_id, _, _ in settings.STATIONS:
        backlog = [m for m in delayed if m.late and m.station_id == station_id]
        for time_s in range(0, settings.PERIOD_SECONDS, settings.HEARTBEAT_INTERVAL_S):
            degraded = any(
                o.station_id == station_id and o.covers(time_s) for o in outages
            )
            buffered = sum(
                1
                for m in backlog
                if m.true_s <= time_s and m.received_ms > time_s * 1000
            )
            heartbeats.append(
                make_heartbeat(
                    station_id, time_s, "degraded" if degraded else "online", buffered
                )
            )
    return heartbeats


# --- 注入 3：時鐘偏移 ---


def apply_clock(messages: list[Message]) -> None:
    """填入回報時間；受偏移感測站的訊息使用快轉後的時鐘。"""
    for message in messages:
        offset_ms = 0
        if (
            message.station_id == settings.OFFSET_STATION_ID
            and message.true_s >= settings.OFFSET_START_S
        ):
            offset_ms = settings.OFFSET_MS
        message.time_corrected = offset_ms != 0
        reported = to_datetime(message.true_s) + timedelta(milliseconds=offset_ms)
        message.payload["timestamp"] = format_utc(reported)
        if message.source == "heartbeat":
            message.payload["clock_offset_ms"] = offset_ms


# --- 注入 4：缺值 ---


def apply_missing(
    rng: random.Random, messages: list[Message], protected: set[tuple[str, int]]
) -> None:
    for message in messages:
        if message.source != "ais" or (message.emitter, message.true_s) in protected:
            continue
        if rng.random() >= settings.MISSING_RATE:
            continue
        if rng.random() < settings.MISSING_POSITION_SHARE:
            message.payload["lat"] = None
            message.payload["lon"] = None
        else:
            message.payload["sog"] = None
        message.missing_value = True


# --- 注入 5：格式不一致 ---


def render(payload: dict[str, PayloadValue]) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _variant_timestamp(rng: random.Random, value: str) -> str | int:
    moment = datetime.fromisoformat(value)
    epoch_s = int(moment.timestamp())
    zone = timezone(timedelta(hours=settings.FORMAT_UTC_OFFSET_HOURS))
    return rng.choice(
        (epoch_s, epoch_s * 1000, moment.astimezone(zone).isoformat())
    )


def apply_format(rng: random.Random, messages: list[Message]) -> None:
    """套用格式變體並產生最終 payload 文字。"""
    for message in messages:
        before = render(message.payload)
        message.text = before
        if rng.random() >= settings.FORMAT_RATE[message.source]:
            continue
        payload = message.payload
        prefix = "estimated_" if message.source == "rf" else ""
        keys = (f"{prefix}lat", f"{prefix}lon")
        has_position = all(payload.get(key) is not None for key in keys)
        choice = rng.choice(("timestamp", "coordinate", "both")) if has_position else "timestamp"
        if choice != "coordinate":
            payload["timestamp"] = _variant_timestamp(rng, str(payload["timestamp"]))
        if choice != "timestamp":
            for key in keys:
                extra = rng.randint(*settings.FORMAT_EXTRA_DIGIT_RANGE) * 1e-7
                coordinate = payload[key]
                # has_position 已確認兩個座標皆非 None
                assert coordinate is not None
                payload[key] = round(float(coordinate) + extra, 7)
        message.text = render(payload)
        message.format_normalized = message.text != before


# --- 注入 1：重複 ---


def apply_duplicates(rng: random.Random, messages: list[Message]) -> None:
    for message in messages:
        if rng.random() < settings.DUPLICATE_RATE:
            extra = rng.randint(*settings.DUPLICATE_TOTAL_COPIES) - 1
            message.copy_delays_ms = [
                rng.randint(*settings.DUPLICATE_DELAY_RANGE_MS) for _ in range(extra)
            ]
