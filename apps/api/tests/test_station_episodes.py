import random

from api.pipeline.station_episodes import Episode, Heartbeat, group_episodes, owned_episodes

_SILENCE_S = 300


def _beat(
    raw_id: str,
    second: int,
    status: str = "degraded",
    station_id: str = "ST-01",
    batch_id: str = "a",
) -> Heartbeat:
    return Heartbeat(
        raw_id=raw_id,
        batch_id=batch_id,
        station_id=station_id,
        event_time=f"t{second}",
        event_time_ms=second * 1000,
        status=status,
        buffered_records=0,
    )


def _shape(episode: Episode) -> tuple[str, list[str], str | None]:
    recovery = None if episode.recovery is None else episode.recovery.raw_id
    return episode.station_id, [h.raw_id for h in episode.abnormal], recovery


def _shapes(*beats: Heartbeat) -> list[tuple[str, list[str], str | None]]:
    return [_shape(e) for e in group_episodes(beats, _SILENCE_S)]


def test_online_heartbeat_ends_the_episode_as_recovered() -> None:
    beats = [_beat("1", 0, "online"), _beat("2", 60), _beat("3", 120), _beat("4", 180, "online")]

    (episode,) = group_episodes(beats, _SILENCE_S)

    assert _shape(episode) == ("ST-01", ["2", "3"], "4")
    assert episode.closing.raw_id == "4"


def test_episode_at_the_end_of_data_is_not_recovered() -> None:
    (episode,) = group_episodes([_beat("1", 0), _beat("2", 60)], _SILENCE_S)

    assert _shape(episode) == ("ST-01", ["1", "2"], None)
    assert episode.closing.raw_id == "2"


def test_silence_longer_than_the_limit_splits_a_run() -> None:
    assert _shapes(_beat("1", 0), _beat("2", 300), _beat("3", 601)) == [
        ("ST-01", ["1", "2"], None),
        ("ST-01", ["3"], None),
    ]


def test_online_heartbeat_after_silence_is_not_a_recovery() -> None:
    assert _shapes(_beat("1", 0), _beat("2", 301, "online")) == [("ST-01", ["1"], None)]


def test_offline_counts_as_abnormal() -> None:
    beats = (_beat("1", 0, "offline"), _beat("2", 60), _beat("3", 120, "offline"))

    assert _shapes(*beats) == [("ST-01", ["1", "2", "3"], None)]


def test_stations_are_grouped_separately() -> None:
    beats = (
        _beat("1", 0),
        _beat("2", 10, "online", station_id="ST-02"),
        _beat("3", 20, station_id="ST-02"),
        _beat("4", 60),
    )

    assert _shapes(*beats) == [("ST-01", ["1", "4"], None), ("ST-02", ["3"], None)]


def test_input_order_does_not_matter_and_raw_id_breaks_ties() -> None:
    beats = [
        _beat("1", 0),
        _beat("2", 60),
        _beat("3", 60, "online"),
        _beat("4", 120),
        _beat("5", 120, station_id="ST-02"),
    ]
    expected = group_episodes(beats, _SILENCE_S)
    shuffled = beats.copy()
    random.Random(0).shuffle(shuffled)

    assert group_episodes(reversed(beats), _SILENCE_S) == expected
    assert group_episodes(shuffled, _SILENCE_S) == expected
    assert [_shape(e) for e in expected] == [
        ("ST-01", ["1", "2"], "3"),
        ("ST-01", ["4"], None),
        ("ST-02", ["5"], None),
    ]


def test_batch_anchors_on_its_first_owned_abnormal_heartbeat() -> None:
    beats = [_beat("1", 0), _beat("2", 60, batch_id="b"), _beat("3", 120, batch_id="b")]

    (owned,) = owned_episodes(beats, "b", _SILENCE_S)

    assert (owned.anchor.raw_id, owned.correlation_id) == ("2", "station:2")
    assert len(owned.episode.abnormal) == 3
    assert owned.matched is not None and owned.matched.raw_id == "3"


def test_batch_owning_no_abnormal_heartbeat_claims_nothing() -> None:
    beats = [_beat("1", 0), _beat("2", 60, "online", batch_id="b")]

    assert owned_episodes(beats, "b", _SILENCE_S) == []


def test_matched_is_absent_only_when_the_anchor_closes_the_episode() -> None:
    (lone,) = owned_episodes([_beat("1", 0)], "a", _SILENCE_S)
    (recovered,) = owned_episodes([_beat("1", 0), _beat("2", 60, "online")], "a", _SILENCE_S)

    assert lone.matched is None
    assert recovered.matched is not None and recovered.matched.raw_id == "2"
