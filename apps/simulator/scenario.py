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
    rf += injections.generate_dark_targets(
        _rng(seed, "dark"), fingerprints[settings.VESSEL_COUNT :]
    )
    assign_event_ids(rf)
    # 延遲等亂數流依清單順序抽樣；固定此順序，心跳的補傳筆數才不會隨編號規則改變
    rf.sort(key=lambda m: (m.true_s, m.emitter))

    latency_rng = _rng(seed, "latency")
    for message in ais + rf:
        message.latency_ms = latency_rng.randint(*settings.LATENCY_RANGE_MS)
    late_rng = _rng(seed, "late")
    outages = injections.plan_outages(late_rng)
    injections.apply_late(late_rng, ais + rf, outages)

    # 心跳的 buffered_records 取決於延遲結果，故最後產生
    heartbeats = injections.generate_heartbeats(outages, ais + rf)
    for message in heartbeats:
        message.latency_ms = latency_rng.randint(*settings.LATENCY_RANGE_MS)

    messages = ais + rf + heartbeats
    injections.apply_clock(messages)
    injections.apply_missing(
        _rng(seed, "missing"), messages, _protected_reports(gaps, jumps)
    )
    injections.apply_format(_rng(seed, "format"), messages)
    injections.apply_duplicates(_rng(seed, "duplicate"), messages)
    return Scenario(messages, gaps, jumped, outages)
