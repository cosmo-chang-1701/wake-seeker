import math

import pytest

from api.pipeline.geo import (
    dead_reckon,
    distance_to_polyline_m,
    haversine_m,
    initial_bearing_deg,
)

# 半徑 6,371,000 m 下一度大圓弧長
_DEGREE_M = 6_371_000 * math.pi / 180


def test_distance_and_bearing_match_hand_values() -> None:
    assert haversine_m(0, 0, 1, 0) == pytest.approx(_DEGREE_M)
    assert haversine_m(0, 179.5, 0, -179.5) == pytest.approx(_DEGREE_M)
    assert initial_bearing_deg(0, 0, 1, 0) == pytest.approx(0)
    assert initial_bearing_deg(0, 0, 0, 1) == pytest.approx(90)
    assert initial_bearing_deg(0, 0, -1, 0) == pytest.approx(180)
    assert initial_bearing_deg(0, 0, 0, -1) == pytest.approx(270)


def test_dead_reckoning_forward_backward_and_across_antimeridian() -> None:
    assert dead_reckon(0, 0, 0, _DEGREE_M) == pytest.approx((1, 0))
    assert dead_reckon(0, 0, 90, -_DEGREE_M) == pytest.approx((0, -1))
    assert dead_reckon(0, 179.5, 90, _DEGREE_M) == pytest.approx((0, -179.5))


def test_distance_to_polyline_uses_nearest_segment_point() -> None:
    line = [(-1.0, 0.0), (1.0, 0.0)]
    assert distance_to_polyline_m(0, 1, line) == pytest.approx(_DEGREE_M)
    assert distance_to_polyline_m(2, 0, line) == pytest.approx(_DEGREE_M)
    assert distance_to_polyline_m(0, 0, [(0.0, 1.0)]) == pytest.approx(_DEGREE_M)


@pytest.mark.parametrize("lat", [-90.0, 0.0, 90.0])
@pytest.mark.parametrize("lon", [-180.0, 0.0, 180.0])
def test_extreme_coordinates_never_raise(lat: float, lon: float) -> None:
    for other_lat, other_lon in ((-lat, -lon), (lat, lon), (90.0, 180.0), (0.0, -180.0)):
        assert math.isfinite(haversine_m(lat, lon, other_lat, other_lon))
        assert 0 <= initial_bearing_deg(lat, lon, other_lat, other_lon) <= 360
    for course in (0.0, 90.0, 180.0, 359.9):
        new_lat, new_lon = dead_reckon(lat, lon, course, 500_000)
        assert -90 <= new_lat <= 90 and -180 <= new_lon <= 180
    assert math.isfinite(distance_to_polyline_m(lat, lon, [(24.0, 121.0), (25.0, 122.0)]))
