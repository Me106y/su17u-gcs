"""P2：目标点校验与 PX4 航点构造（纯函数，便于单测）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.config import Config
from app.core import geo

# MAVLink 常量（避免依赖 pymavlink 才能单测）
FRAME_GLOBAL_RELATIVE_ALT_INT = 6
CMD_NAV_WAYPOINT = 16


@dataclass
class MissionTarget:
    lat: float
    lon: float
    alt_rel: float = 5.0     # 相对起飞点高度 m
    speed: float = 3.0       # 巡航速度 m/s

    def to_dict(self) -> Dict[str, float]:
        return {"lat": self.lat, "lon": self.lon, "alt_rel": self.alt_rel, "speed": self.speed}


@dataclass
class MissionCheck:
    ok: bool
    reasons: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "reasons": self.reasons}


def validate_target(cfg: Config, snap: Dict[str, Any], target: MissionTarget,
                    checklist_ok: bool) -> MissionCheck:
    """FR-4 步骤 3 的全部校验规则。任何一条不满足则禁止上传。"""
    reasons: List[str] = []
    t = snap.get("telemetry", {})
    home_lat, home_lon = snap.get("home", {}).get("lat"), snap.get("home", {}).get("lon")

    if not geo.is_valid_latlon(target.lat, target.lon):
        reasons.append("目标经纬度无效")
    if not (1.0 <= target.alt_rel <= 30.0):
        reasons.append(f"目标高度 {target.alt_rel}m 超出范围 1~30m")
    if not (1.0 <= target.speed <= 5.0):
        reasons.append(f"巡航速度 {target.speed}m/s 超出范围 1~5m/s")

    if not t.get("connected"):
        reasons.append("飞机未连接")
    if not checklist_ok:
        reasons.append("飞行前检查清单未全部确认")
    if not client_has_gps(t):
        reasons.append(f"GPS 定位不可用（fix={t.get('fix_type')}, 卫星={t.get('satellites')}）")
    pct = t.get("battery_pct")
    if pct is None or pct < 40:
        reasons.append(f"电量不足（当前 {pct}%，要求 ≥40%）")

    if home_lat is not None and home_lon is not None and geo.is_valid_latlon(target.lat, target.lon):
        dist = geo.haversine_m(home_lat, home_lon, target.lat, target.lon)  # type: ignore[arg-type]
        if dist > cfg.max_distance_m:
            reasons.append(f"目标距起飞点 {dist:.0f}m，超过 {cfg.max_distance_m:.0f}m 限制")
    else:
        reasons.append("尚未获得起飞点坐标")

    return MissionCheck(ok=not reasons, reasons=reasons)


def client_has_gps(t: Dict[str, Any]) -> bool:
    try:
        fix = int(t.get("fix_type") or 0)
        sats = int(t.get("satellites") or 0)
    except (TypeError, ValueError):
        return False
    return fix >= 3 and sats >= 10


def build_mission_items(target: MissionTarget) -> List[Dict[str, Any]]:
    """构造单航点任务（P2 只飞一个点）。返回可直接喂给 MAVLink 的结构。"""
    return [{
        "seq": 0,
        "frame": FRAME_GLOBAL_RELATIVE_ALT_INT,
        "command": CMD_NAV_WAYPOINT,
        "current": 1,
        "autocontinue": 1,
        "param1": 0.0,          # hold time
        "param2": 0.0,          # acceptance radius（0 = 用固件默认）
        "param3": 0.0,          # pass radius
        "param4": 0.0,          # yaw（0 = 保持）
        "x": int(round(target.lat * 1e7)),
        "y": int(round(target.lon * 1e7)),
        "z": float(target.alt_rel),
        "speed": float(target.speed),
    }]


def estimate_eta_s(distance_m: Optional[float], speed_mps: float) -> Optional[float]:
    """按巡航速度粗估剩余时间（秒）。速度非法或距离未知时返回 None（不伪造）。"""
    if distance_m is None or speed_mps is None or speed_mps < 0.3:
        return None
    return float(distance_m) / float(speed_mps)


def distance_to_target(target: MissionTarget, snap: Dict[str, Any]) -> Optional[float]:
    t = snap.get("telemetry", {})
    lat, lon = t.get("lat"), t.get("lon")
    if not (geo.is_valid_latlon(lat, lon) and geo.is_valid_latlon(target.lat, target.lon)):
        return None
    return geo.haversine_m(lat, lon, target.lat, target.lon)  # type: ignore[arg-type]
