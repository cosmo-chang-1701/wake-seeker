"""M8 即時事件推送 WebSocket 管理器（支援心跳、時效警告與工作流更新廣播）。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal

from fastapi import WebSocket

from api.fusion.features import DataMode
from api.pipeline.timeutil import now_text
from api.replay.metrics import FreshnessLayer, classify_freshness_layer

RealtimeEventType = Literal[
    "heartbeat",
    "situation_update",
    "freshness_alert",
    "workflow_update",
]


@dataclass(frozen=True)
class RealtimeEventMessage:
    """WebSocket 推送之結構化即時事件訊息。"""

    event_type: RealtimeEventType
    timestamp: str
    data_mode: DataMode
    source: str
    station: str | None
    position_at: str | None
    age_s: float | None
    staleness_level: FreshnessLayer
    payload_summary: str

    def to_dict(self) -> dict[str, str | float | None]:
        return {
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "data_mode": self.data_mode,
            "source": self.source,
            "station": self.station,
            "position_at": self.position_at,
            "age_s": self.age_s,
            "staleness_level": self.staleness_level,
            "payload_summary": self.payload_summary,
        }


class RealtimeHub:
    """執行緒安全之 WebSocket 連線集合與廣播樞紐。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        with self._lock:
            self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        with self._lock:
            self._connections.discard(websocket)

    def active_count(self) -> int:
        with self._lock:
            return len(self._connections)

    async def broadcast(self, message: RealtimeEventMessage) -> int:
        """廣播 JSON 事件至所有活躍連線；遇斷線自動剔除且不拋出噪音例外。"""
        with self._lock:
            targets = list(self._connections)
        payload = message.to_dict()
        delivered = 0
        stale: list[WebSocket] = []
        for connection in targets:
            try:
                await connection.send_json(payload)
                delivered += 1
            except Exception:
                stale.append(connection)
        if stale:
            with self._lock:
                for dead in stale:
                    self._connections.discard(dead)
        return delivered

    def snapshot_heartbeat(
        self,
        *,
        data_mode: DataMode = "synthetic",
        source: str = "synthetic",
        station: str | None = None,
        position_at: str | None = None,
        age_s: float | None = 0.0,
        payload_summary: str = "realtime_hub_alive",
    ) -> RealtimeEventMessage:
        """建立附有時效層級與資料模式聲明之即時心跳訊息。"""
        ts = now_text()
        effective_pos_at = position_at if position_at is not None else ts
        return RealtimeEventMessage(
            event_type="heartbeat",
            timestamp=ts,
            data_mode=data_mode,
            source=source,
            station=station,
            position_at=effective_pos_at,
            age_s=age_s,
            staleness_level=classify_freshness_layer(age_s),
            payload_summary=payload_summary,
        )


_HUB_LOCK = threading.Lock()
_HUB_SINGLETON: RealtimeHub | None = None


def get_realtime_hub() -> RealtimeHub:
    """取得行程內單例 RealtimeHub。"""
    global _HUB_SINGLETON
    if _HUB_SINGLETON is None:
        with _HUB_LOCK:
            if _HUB_SINGLETON is None:
                _HUB_SINGLETON = RealtimeHub()
    return _HUB_SINGLETON
