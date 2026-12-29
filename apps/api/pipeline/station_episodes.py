"""站台心跳異常期間的分組：enrich_correlate 寫入關聯與 serve 核對、產生事件共用。

分組必須只有一份實作，兩階段才能以相同結果互相核對。
品質報告與評估端點共用的站台關聯現況查詢也在此，兩者對「未就緒」的認定才會一致。
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from api.db import Database
from api.pipeline.queries import in_batch_content

_ONLINE = "online"


@dataclass(frozen=True)
class Heartbeat:
    raw_id: str
    batch_id: str
    station_id: str
    event_time: str
    event_time_ms: int
    status: str
    buffered_records: int


@dataclass(frozen=True)
class Episode:
    """單一站台連續的非 online 心跳；recovery 為結束它的 online 心跳。"""

    station_id: str
    abnormal: tuple[Heartbeat, ...]
    recovery: Heartbeat | None

    @property
    def closing(self) -> Heartbeat:
        return self.abnormal[-1] if self.recovery is None else self.recovery


@dataclass(frozen=True)
class OwnedEpisode:
    """某批次對一段異常期間的認領；anchor 為該批次持有的第一筆異常心跳。

    已知限制：後到批次延續先前批次的期間時，先前批次的事件不會延伸，
    同一次中斷在每個批次可能各出現一個事件。
    """

    episode: Episode
    anchor: Heartbeat

    @property
    def correlation_id(self) -> str:
        return f"station:{self.anchor.raw_id}"

    @property
    def matched(self) -> Heartbeat | None:
        """收尾心跳即錨點本身時沒有可對照的另一筆。"""
        closing = self.episode.closing
        return None if closing.raw_id == self.anchor.raw_id else closing


@dataclass(frozen=True)
class StationOwner:
    """持有本批次內容中非 online 心跳的批次。"""

    batch_id: str
    correlated: bool


def station_owners(database: Database, batch_id: str) -> list[StationOwner]:
    """依 batch_id 遞增；本批次內容沒有非 online 心跳時為空。

    只要持有批次有任一現行站台關聯即視為已關聯：升級後未重跑的資料庫階段紀錄
    仍顯示成功，只能由關聯是否存在分辨。
    """
    rows = database.fetch_all(
        "SELECT DISTINCT h.batch_id, EXISTS ("
        "SELECT 1 FROM correlations c WHERE c.kind = 'station_heartbeat'"
        " AND c.batch_id = h.batch_id AND c.is_current = 1) AS correlated"
        " FROM station_heartbeats h"
        f" WHERE h.status <> 'online' AND {in_batch_content('h.raw_id')}"
        " ORDER BY h.batch_id",
        (batch_id,),
    )
    # SQLite 回傳 0/1、PostgreSQL 回傳布林值，統一轉型
    return [StationOwner(str(row["batch_id"]), bool(row["correlated"])) for row in rows]


def load_heartbeats(database: Database, batch_id: str) -> list[Heartbeat]:
    """讀取本批次內容列（含由其他批次持有者），期間才不會在批次邊界被截斷。"""
    rows = database.fetch_all(
        "SELECT raw_id, batch_id, station_id, event_time, event_time_ms, status,"
        " buffered_records FROM station_heartbeats"
        f" WHERE {in_batch_content('raw_id')}",
        (batch_id,),
    )
    return [Heartbeat(**row) for row in rows]


def group_episodes(heartbeats: Iterable[Heartbeat], silence_s: int) -> list[Episode]:
    """與輸入順序無關；相鄰心跳間隔超過 silence_s 即視為中斷，不能認定為同一段或已恢復。"""
    stations: dict[str, list[Heartbeat]] = {}
    for beat in sorted(heartbeats, key=lambda h: (h.event_time_ms, h.raw_id)):
        stations.setdefault(beat.station_id, []).append(beat)
    return [
        episode
        for station_id in sorted(stations)
        for episode in _station_episodes(station_id, stations[station_id], silence_s * 1000)
    ]


def _station_episodes(
    station_id: str, beats: Sequence[Heartbeat], silence_ms: int
) -> list[Episode]:
    """beats 為單一站台依 (event_time_ms, raw_id) 遞增的心跳。"""
    episodes: list[Episode] = []
    run: list[Heartbeat] = []

    def close(recovery: Heartbeat | None) -> None:
        if run:
            episodes.append(Episode(station_id, tuple(run), recovery))
            run.clear()

    for beat in beats:
        if run and beat.event_time_ms - run[-1].event_time_ms > silence_ms:
            close(None)
        if beat.status == _ONLINE:
            close(beat)
        else:
            run.append(beat)
    close(None)
    return episodes


def owned_episodes(
    heartbeats: Iterable[Heartbeat], batch_id: str, silence_s: int
) -> list[OwnedEpisode]:
    """不持有任何異常心跳的期間由其他批次負責，避免重複內容產生第二個事件。

    已知限制同 OwnedEpisode：一次中斷跨多個批次時，每個批次可能各認領一次。
    """
    owned: list[OwnedEpisode] = []
    for episode in group_episodes(heartbeats, silence_s):
        anchor = next((h for h in episode.abnormal if h.batch_id == batch_id), None)
        if anchor is not None:
            owned.append(OwnedEpisode(episode, anchor))
    return owned
