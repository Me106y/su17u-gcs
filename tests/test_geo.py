import math

from app.core import geo


def test_haversine_one_degree_latitude():
    d = geo.haversine_m(0.0, 0.0, 1.0, 0.0)
    assert 111_000 < d < 111_300


def test_haversine_zero():
    assert geo.haversine_m(30.5, 104.0, 30.5, 104.0) == 0.0


def test_haversine_equator_longitude():
    # 赤道上 1 经度 ≈ 111.32 km
    d = geo.haversine_m(0.0, 0.0, 0.0, 1.0)
    assert 111_000 < d < 111_400


def test_offset_and_enu_roundtrip():
    lat, lon = 30.5728, 104.0668
    lat2, lon2 = geo.offset_latlon(lat, lon, north_m=100.0, east_m=-50.0)
    e, n = geo.latlon_to_enu(lat2, lon2, lat, lon)
    assert abs(e - (-50.0)) < 0.5
    assert abs(n - 100.0) < 0.5
    lat3, lon3 = geo.enu_to_latlon(e, n, lat, lon)
    assert abs(lat3 - lat2) < 1e-8
    assert abs(lon3 - lon2) < 1e-8


def test_bearing_cardinal():
    assert abs(geo.bearing_deg(0, 0, 1, 0) - 0.0) < 1e-6      # 正北
    assert abs(geo.bearing_deg(0, 0, 0, 1) - 90.0) < 1e-6     # 正东
    assert abs(geo.bearing_deg(0, 0, -1, 0) - 180.0) < 1e-6   # 正南
    assert abs(geo.bearing_deg(0, 0, 0, -1) - 270.0) < 1e-6   # 正西


def test_wrap180():
    assert math.isclose(geo.wrap180(370.0), 10.0, abs_tol=1e-9)
    assert math.isclose(geo.wrap180(-370.0), -10.0, abs_tol=1e-9)
    assert math.isclose(geo.wrap180(180.0), 180.0, abs_tol=1e-9)


def test_is_valid_latlon():
    assert geo.is_valid_latlon(30.5, 104.0)
    assert not geo.is_valid_latlon(None, 104.0)
    assert not geo.is_valid_latlon(0.0, 0.0)      # 无定位占位
    assert not geo.is_valid_latlon(91.0, 104.0)
    assert not geo.is_valid_latlon(30.5, 181.0)
    assert not geo.is_valid_latlon(float("nan"), 104.0)
