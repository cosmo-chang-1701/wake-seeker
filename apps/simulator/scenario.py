"""依固定順序組合場景與各類注入。"""

import random
from dataclasses import dataclass

from simulator import injections, settings
from simulator.messages import Message, assign_event_ids, generate_vessel_rf, make_ais
from simulator.motion import Vessel, create_vessels, state_at


@dataclass(frozen=True)
class Scenario:
    messages: list[Message]
    gaps: list[injections.Gap]
    jumps: list[tuple[injections.Jump, Message]]
    outages: list[injections.Outage]


def _rng(seed: int, purpose: str) -> random.Random:
    """各用途使用獨立亂數流，使各注入彼此獨立抽樣；字串種子不受 hash 隨機化影響。"""
    return random.Random(f"{seed}:{purpose}")


def _draw_fingerprints(rng: random.Random) -> list[str]:
    """船舶與無 AIS 目標自同一池抽不重複編號，避免由指紋辨識出注入。"""
    numbers = rng.sample(
        range(1, settings.FINGERPRINT_POOL_SIZE + 1),
        settings.VESSEL_COUNT + settings.DARK_TARGET_COUNT,
    )
    return [f"FP-{number:04d}" for number in numbers]


def _generate_dark_targets(
    seed: int, fingerprints: list[str], vessels: list[Vessel]
) -> tuple[list[Message], list[Message]]:
    """回傳 (remote 偵測, 困難案例偵測)；各類別使用自己的亂數流。"""
    groups: dict[str, list[str]] = {}
    for placement, fingerprint_id in zip(
        settings.DARK_PLACEMENTS, fingerprints, strict=True
    ):
        groups.setdefault(placement, []).append(fingerprint_id)

    def first_number(placement: str) -> int:
        return settings.DARK_PLACEMENTS.index(placement) + 1

    remote = injections.generate_drifting_targets(
        _rng(seed, "dark"),
        groups["remote"],
        first_number("remote"),
        settings.DARK_LAT_RANGE,
        settings.DARK_LON_RANGE,
    )
    hard = injections.generate_drifting_targets(
        _rng(seed, "dark_lane"),
        groups["lane"],
        first_number("lane"),
        settings.VESSEL_LAT_RANGE,
        settings.VESSEL_LON_RANGE,
    )
    hard += injections.generate_near_vessel_targets(
        _rng(seed, "dark_near"),
        groups["near_vessel"],
        first_number("near_vessel"),
        vessels,
    )
    return remote, hard


def _generate_ais(
    vessels: list[Vessel],
    gaps: dict[str, injections.Gap],
    jumps: dict[str, injections.Jump],
) -> tuple[list[Message], list[tuple[injections.Jump, Message]]]:
    messages: list[Message] = []
    jumped: list[tuple[injections.Jump, Message]] = []
    for vessel in vessels:
        gap = gaps.get(vessel.mmsi)
        jump = jumps.get(vessel.mmsi)
        for time_s in injections.ais_times(vessel):
            if gap and gap.last_ais_s < time_s < gap.first_ais_s:
                continue
            state = state_at(vessel, time_s)
            if jump and jump.time_s == time_s:
                message = make_ais(vessel, time_s, jump.lat, jump.lon, state)
                jumped.append((jump, message))
            else:
                message = make_ais(vessel, time_s, state.lat, state.lon, state)
            messages.append(message)
    return messages, jumped


def _protected_reports(
    gaps: list[injections.Gap], jumps: list[injections.Jump]
) -> set[tuple[str, int]]:
    """M2 需要完整比對的回報，不得注入缺值。"""
    step = settings.AIS_INTERVAL_S
    protected = {(g.mmsi, t) for g in gaps for t in (g.last_ais_s, g.first_ais_s)}
    protected |= {
        (j.mmsi, t) for j in jumps for t in (j.time_s - step, j.time_s, j.time_s + step)
    }
    return protected


def build_scenario(seed: int) -> Scenario:
    fingerprints = _draw_fingerprints(_rng(seed, "fingerprints"))
    vessels = create_vessels(
        _rng(seed, "vessels"), fingerprints[: settings.VESSEL_COUNT]
    )
    anomaly_rng = _rng(seed, "anomaly")
    # 一次抽出不重複的船，確保消失與跳變發生在不同船舶
    chosen = anomaly_rng.sample(
        vessels, settings.GAP_VESSEL_COUNT + settings.JUMP_VESSEL_COUNT
    )
    gap_vessels = chosen[: settings.GAP_VESSEL_COUNT]
    gaps = injections.plan_gaps(anomaly_rng, gap_vessels)
    jumps = [
        injections.plan_jump(anomaly_rng, v)
        for v in chosen[settings.GAP_VESSEL_COUNT :]
    ]
    ais, jumped = _generate_ais(
        vessels, {g.mmsi: g for g in gaps}, {j.mmsi: j for j in jumps}
    )

    rf_rng = _rng(seed, "rf")
    rf = generate_vessel_rf(rf_rng, vessels)
    for vessel, gap in zip(gap_vessels, gaps):
        rf += injections.top_up_gap_rf(rf_rng, vessel, gap, rf)
    remote, hard = _generate_dark_targets(
        seed, fingerprints[settings.VESSEL_COUNT :], vessels
    )
    rf += remote
    # 編號涵蓋全部偵測，避免編號區段洩漏哪些是困難案例
    assign_event_ids(rf + hard)
    # 延遲等亂數流依清單順序抽樣；固定此順序，心跳的補傳筆數才不會隨編號規則改變
    rf.sort(key=lambda m: (m.true_s, m.emitter))
    hard.sort(key=lambda m: (m.true_s, m.emitter))

    latency_rng = _rng(seed, "latency")
    for message in ais + rf:
        message.latency_ms = latency_rng.randint(*settings.LATENCY_RANGE_MS)
    late_rng = _rng(seed, "late")
    outages = injections.plan_outages(late_rng)
    injections.apply_late(late_rng, ais + rf, outages)

    # 困難案例的延遲、格式與重複另用一條亂數流，既有訊息的抽樣結果才不受影響
    hard_rng = _rng(seed, "dark_hard_delivery")
    for message in hard:
        message.latency_ms = hard_rng.randint(*settings.LATENCY_RANGE_MS)
    injections.apply_late(hard_rng, hard, outages)

    # 心跳的 buffered_records 取決於延遲結果，故最後產生
    heartbeats = injections.generate_heartbeats(outages, ais + rf + hard)
    for message in heartbeats:
        message.latency_ms = latency_rng.randint(*settings.LATENCY_RANGE_MS)

    messages = ais + rf + heartbeats
    injections.apply_clock(messages + hard)
    injections.apply_missing(
        _rng(seed, "missing"), messages, _protected_reports(gaps, jumps)
    )
    # 缺值只注入 AIS，困難案例不需套用
    injections.apply_format(_rng(seed, "format"), messages)
    injections.apply_format(hard_rng, hard)
    injections.apply_duplicates(_rng(seed, "duplicate"), messages)
    injections.apply_duplicates(hard_rng, hard)
    return Scenario(messages + hard, gaps, jumped, outages)
