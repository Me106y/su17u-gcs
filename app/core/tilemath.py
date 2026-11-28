"""Web Mercator (EPSG:3857) 瓦片坐标换算 —— 纯函数，可单测。

约束 C6：本模块只做 WGS84 ↔ Web Mercator 的数学换算，不含任何 GCJ-02/BD-09 偏移。
"""
from __future__ import annotations

import math

TILE_SIZE = 256


def lonlat_to_pixel(lat: float, lon: float, zoom: int, tile_size: int = TILE_SIZE) -> tuple[float, float]:
    """WGS84 → 该缩放级别下的全局像素坐标（原点在左上角）。"""
    lat = max(-85.05112878, min(85.05112878, lat))
    n = tile_size * (2 ** zoom)
    x = (lon + 180.0) / 360.0 * n
    sin_lat = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + sin_lat) / (1 - sin_lat)) / (4 * math.pi)) * n
    return x, y


def pixel_to_lonlat(x: float, y: float, zoom: int, tile_size: int = TILE_SIZE) -> tuple[float, float]:
    """全局像素坐标 → WGS84。"""
    n = tile_size * (2 ** zoom)
    lon = x / n * 360.0 - 180.0
    n2 = math.pi - 2.0 * math.pi * y / n
    lat = math.degrees(math.atan(math.sinh(n2)))
    return lat, lon


def tile_index(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    """WGS84 → (x, y) 瓦片编号（XYZ 方案，与 OSM/Esri/天地图一致）。"""
    px, py = lonlat_to_pixel(lat, lon, zoom)
    n = 2 ** zoom
    return int(px // TILE_SIZE) % n, int(py // TILE_SIZE) % n


def meters_per_pixel(lat: float, zoom: int, tile_size: int = TILE_SIZE) -> float:
    """该纬度、该缩放级别下每像素代表的米数（用于比例尺）。"""
    return 156543.03392804097 * math.cos(math.radians(lat)) / (2 ** zoom) * (TILE_SIZE / tile_size)


def tile_bounds(tx: int, ty: int, zoom: int) -> tuple[float, float, float, float]:
    """瓦片 (tx,ty) 的经纬度边界：返回 (north, south, west, east)。"""
    north, west = pixel_to_lonlat(tx * TILE_SIZE, ty * TILE_SIZE, zoom)
    south, east = pixel_to_lonlat((tx + 1) * TILE_SIZE, (ty + 1) * TILE_SIZE, zoom)
    return north, south, west, east
