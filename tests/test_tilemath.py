import math

from app.core import tilemath


def test_origin_at_zoom0():
    x, y = tilemath.lonlat_to_pixel(0.0, 0.0, 0)
    assert math.isclose(x, 128.0, abs_tol=1e-6)
    assert math.isclose(y, 128.0, abs_tol=1e-6)


def test_berlin_tile_known_value():
    # OSM 经典示例：柏林 (52.5, 13.4) @ z13 → tile (4400, 2687)
    tx, ty = tilemath.tile_index(52.5, 13.4, 13)
    assert (tx, ty) == (4400, 2687)


def test_roundtrip_lonlat_pixel():
    for lat, lon, z in [(30.5728, 104.0668, 17), (-33.9, 151.2, 12), (0.0, 0.0, 5)]:
        x, y = tilemath.lonlat_to_pixel(lat, lon, z)
        lat2, lon2 = tilemath.pixel_to_lonlat(x, y, z)
        assert abs(lat2 - lat) < 1e-6
        assert abs(lon2 - lon) < 1e-6


def test_chengdu_zoom17_tile_contains_point():
    lat, lon = 30.5728, 104.0668
    tx, ty = tilemath.tile_index(lat, lon, 17)
    north, south, west, east = tilemath.tile_bounds(tx, ty, 17)
    assert south <= lat <= north
    assert west <= lon <= east


def test_meters_per_pixel_decreases_with_zoom():
    a = tilemath.meters_per_pixel(30.0, 15)
    b = tilemath.meters_per_pixel(30.0, 17)
    assert a > b > 0
    assert math.isclose(a / b, 4.0, rel_tol=0.01)


def test_tile_bounds_contain_center():
    lat, lon = 30.5728, 104.0668
    tx, ty = tilemath.tile_index(lat, lon, 17)
    north, south, west, east = tilemath.tile_bounds(tx, ty, 17)
    assert south <= lat <= north
    assert west <= lon <= east
