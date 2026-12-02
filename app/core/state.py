"""运行期状态：遥测 + 视频状态，全部线程安全快照。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, Optional

from app.core import geo


@dataclass
class Telemetry:
    ts: float = 0.0                 # 本地接收时间
    connected: bool = False
    lat: Optional[float] = None
    lon: Optional[float] = None
    alt_rel: Optional[float] = None  # 相对起飞点高度 m
    alt_msl: Optional[float] = None  # 海拔 m
    groundspeed: float = 0.0         # m/s
    roll: float = 0.0
    pitch: float = 0.0
    yaw: float = 0.0
    battery_voltage: float = 0.0
    battery_pct: int = -1
    satellites: int = 0
    fix_type: int = 0
    mode: str = "UNKNOWN"
    armed: bool = False
    source: str = "mavlink"
    location_source: Optional[str] = None
    odom_valid: Optional[bool] = None   # 机载定位是否有效（UAVSTATE.odom_valid）

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class VideoStatus:
    state: str = "idle"        # idle | connecting | playing | error
    width: int = 0
    height: int = 0
    fps: float = 0.0
    frames: int = 0
    last_frame_ts: float = 0.0
    error: str = ""
    recording: bool = False
    record_path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FlightState:
    """单一事实源。所有读写都加锁，供 UI 线程 / 网络线程共享。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.telemetry = Telemetry()
        self.video = VideoStatus()
        self.home_lat: Optional[float] = None
        self.home_lon: Optional[float] = None
        self.session_dir: str = ""
        self.alerts: list = []
        self.started_ts = time.time()

    # ---- 遥测 ----
    def update_telemetry(self, t: Telemetry) -> None:
        with self._lock:
            first_fix = self.home_lat is None and geo.is_valid_latlon(t.lat, t.lon)
            self.telemetry = t
            if first_fix and t.lat is not None and t.lon is not None:
                self.home_lat, self.home_lon = t.lat, t.lon

    def link_lost(self) -> None:
        with self._lock:
            self.telemetry.connected = False

    # ---- 视频 ----
    def update_video(self, **kwargs: Any) -> None:
        with self._lock:
            for k, v in kwargs.items():
                setattr(self.video, k, v)

    def mark_frame(self) -> None:
        with self._lock:
            self.video.frames += 1
            self.video.last_frame_ts = time.time()

    # ---- 告警 ----
    def add_alert(self, level: str, message: str) -> Dict[str, Any]:
        a = {"ts": time.time(), "level": level, "message": message}
        with self._lock:
            self.alerts.append(a)
            self.alerts = self.alerts[-50:]
        return a

    # ---- 快照 ----
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            t = self.telemetry
            dist = None
            if geo.is_valid_latlon(t.lat, t.lon) and self.home_lat is not None and self.home_lon is not None:
                dist = geo.haversine_m(self.home_lat, self.home_lon, t.lat, t.lon)  # type: ignore[arg-type]
            link_age = (time.time() - t.ts) if t.ts else None
            return {
                "now": time.time(),
                "session_dir": self.session_dir,
                "home": {"lat": self.home_lat, "lon": self.home_lon},
                "telemetry": t.to_dict(),
                "telemetry_age_s": link_age,
                "distance_from_home_m": dist,
                "video": self.video.to_dict(),
                "alerts": self.alerts[-3:],
            }
