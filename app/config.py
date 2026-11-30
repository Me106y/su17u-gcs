"""配置：默认值 + config.json 覆盖 + 命令行覆盖。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    # ---- 链路 ----
    mavlink_udp_port: int = 1120
    link_timeout_s: float = 2.0
    heartbeat_hz: float = 1.0
    telemetry_log_hz: float = 10.0

    # ---- 链路模式（P3）----
    link_mode: str = "prometheus"    # mavlink | prometheus（本机 SU17 实测走官方协议）
    prom_host: str = "192.168.1.88"
    prom_port: int = 55555           # 地→机 TCP（一连接一帧）
    prom_hb_port: int = 55556        # 机→地 TCP 心跳（必须监听）
    prom_udp_port: int = 8889        # 机→地 UDP 遥测
    prom_uav_id: int = 1

    # ---- PX4 MAVLink（参数/任务；实测端点为 14555）----
    px4_host: str = "192.168.1.88"
    px4_port: int = 14555

    # ---- 视频 ----
    rtsp_url: str = "rtsp://192.168.1.99:1234/test.sdp"
    # 视频流目标：留空 = 按本机网段自动发现无人机/吊舱 IP；填 IP = 强制指定（现场部署）
    drone_ip: str = ""
    rtsp_port: int = 1234
    display_width: int = 1280
    display_height: int = 720
    display_fps: int = 25
    video_restart_backoff_s: list = field(default_factory=lambda: [1, 2, 4, 8])

    # ---- 地图（WGS84 瓦片）----
    map_provider: str = "osm"          # osm | esri | tianditu（全部 WGS84；禁止 GCJ-02）
    map_zoom: int = 17
    map_key: str = ""                  # 天地图需要 tk
    map_cache_dir: str = "cache/tiles"

    # ---- 服务 ----
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    ws_push_hz: float = 5.0

    # ---- 数据 ----
    flights_dir: str = "flights"
    log_keep_days: int = 30

    # ---- 安全阈值（仅告警）----
    max_distance_m: float = 300.0
    low_battery_pct: int = 25
    arrival_radius_m: float = 3.0
    home_lat: float | None = None
    home_lon: float | None = None

    # ---- 运行模式 ----
    # 说明：本软件只接真实链路，不提供任何模拟/演示数据源。

    # ------------------------------------------------------------------
    @property
    def flights_path(self) -> Path:
        p = Path(self.flights_dir)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def map_cache_path(self) -> Path:
        p = Path(self.map_cache_dir)
        return p if p.is_absolute() else PROJECT_ROOT / p

    def ensure_dirs(self) -> None:
        self.flights_path.mkdir(parents=True, exist_ok=True)
        self.map_cache_path.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _merge(dc: Any, data: Dict[str, Any]) -> None:
    """把 dict 中的已知字段写入 dataclass 实例（未知字段忽略并提示）。"""
    known = {f.name for f in dc.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    for k, v in data.items():
        if k in known:
            setattr(dc, k, v)


def load_config(path: str | Path | None = None, overrides: Dict[str, Any] | None = None) -> Config:
    cfg = Config()
    p = Path(path) if path else (PROJECT_ROOT / "config.json")
    if p.exists():
        with p.open("r", encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    if overrides:
        _merge(cfg, {k: v for k, v in overrides.items() if v is not None})
    return cfg
