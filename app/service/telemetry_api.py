"""遥测查询 API 的纯函数（便于测试，不依赖 FastAPI 运行时）。"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional


def _telemetry(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    return (snapshot or {}).get("telemetry") or {}


def _age(telemetry: Dict[str, Any]) -> Optional[float]:
    ts = telemetry.get("ts")
    if not ts:
        return None
    return round(max(0.0, time.time() - float(ts)), 3)


def _gps_ready(telemetry: Dict[str, Any]) -> bool:
    try:
        return int(telemetry.get("fix_type") or 0) >= 3 and int(telemetry.get("satellites") or 0) >= 6
    except (TypeError, ValueError):
        return False


def battery_payload(snapshot: Dict[str, Any], low_battery_pct: int = 25) -> Dict[str, Any]:
    """电量：百分比 + 电压 + 低电标志。"""
    t = _telemetry(snapshot)
    pct = t.get("battery_pct")
    try:
        pct_val: Optional[int] = int(pct) if pct is not None else None
    except (TypeError, ValueError):
        pct_val = None
    if pct_val is not None and pct_val < 0:
        pct_val = None
    voltage = t.get("battery_voltage")
    try:
        voltage_val: Optional[float] = round(float(voltage), 2) if voltage else None
    except (TypeError, ValueError):
        voltage_val = None
    low = None if pct_val is None else pct_val < int(low_battery_pct)
    return {
        "ok": True,
        "connected": bool(t.get("connected")),
        "battery_pct": pct_val,
        "battery_voltage": voltage_val,
        "low_battery": low,
        "low_battery_threshold": int(low_battery_pct),
        "age_s": _age(t),
        "note": "" if pct_val is not None else "暂无电量数据（飞机未上电/未连接）",
    }


def position_payload(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """位置：经纬度 + 定位源 + GPS 质量。"""
    t = _telemetry(snapshot)
    lat, lon = t.get("lat"), t.get("lon")
    gps_ready = _gps_ready(t)
    src = t.get("location_source")
    note = ""
    if lat is None or lon is None:
        note = "暂无位置数据（飞机未上电/未连接）"
    elif src in ("GPS", "RTK") and not gps_ready:
        note = "GPS 定位源已选但无卫星/无 fix，经纬度不可用"
    elif not gps_ready:
        note = f"当前定位源 {src or '未知'}：经纬度为局部定位推算值，不可用于导航"
    return {
        "ok": True,
        "connected": bool(t.get("connected")),
        "lat": lat,
        "lon": lon,
        "alt_rel_m": t.get("alt_rel"),
        "location_source": src,
        "mode": t.get("mode"),
        "armed": bool(t.get("armed")),
        "gps": {
            "satellites": t.get("satellites", 0),
            "fix_type": t.get("fix_type", 0),
            "ready": gps_ready,
        },
        "age_s": _age(t),
        "note": note,
    }


def altitude_payload(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """高度：相对起飞点高度 + 海拔。"""
    t = _telemetry(snapshot)
    alt_rel = t.get("alt_rel")
    alt_msl = t.get("alt_msl")
    note = "" if alt_rel is not None else "暂无高度数据（飞机未上电/未连接）"
    return {
        "ok": True,
        "connected": bool(t.get("connected")),
        "alt_rel_m": alt_rel,
        "alt_msl_m": alt_msl,
        "location_source": t.get("location_source"),
        "age_s": _age(t),
        "note": note,
    }
