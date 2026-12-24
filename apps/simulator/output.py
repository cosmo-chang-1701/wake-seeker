"""將場景序列化並寫出原始批次與對帳檔。"""

import json
from dataclasses import dataclass
from pathlib import Path

from simulator.ground_truth import build_ground_truth
from simulator.messages import Message
from simulator.scenario import build_scenario
from simulator.timefmt import format_received


@dataclass(frozen=True)
class Result:
    raw_path: Path
    ground_truth_path: Path
    counts: dict[str, int]


def serialize_raw(messages: list[Message]) -> bytes:
    receipts = [
        (message.received_ms + delay, message.source, message.text)
        for message in messages
        for delay in (0, *message.copy_delays_ms)
    ]
    # 同毫秒時以來源與內容排序，順序不依賴產生過程
    receipts.sort()
    lines = (
        json.dumps(
            {"source": source, "received_at": format_received(ms), "payload": text},
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
        for ms, source, text in receipts
    )
    return "".join(lines).encode("utf-8")


def write_batch(seed: int, raw_dir: Path, ground_truth_dir: Path) -> Result:
    scenario = build_scenario(seed)
    raw_path = raw_dir / f"seed-{seed}.jsonl"
    ground_truth_path = ground_truth_dir / f"seed-{seed}.json"
    raw_bytes = serialize_raw(scenario.messages)
    ground_truth = build_ground_truth(seed, scenario, raw_path.name, raw_bytes)
    text = json.dumps(
        ground_truth,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
        ensure_ascii=False,
    )
    raw_dir.mkdir(parents=True, exist_ok=True)
    ground_truth_dir.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(raw_bytes)
    ground_truth_path.write_bytes((text + "\n").encode("utf-8"))
    return Result(raw_path, ground_truth_path, ground_truth["counts"]["total"])
