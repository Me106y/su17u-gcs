"""视频流地址拼装（纯函数，供 API / UI / 测试复用）。

用户可通过 API 指定「无人机」和「视频流后缀」：
    drone  = "gimbal" / "aircraft" / "192.168.1.99" ...
    suffix = "/test.sdp"（也接受不带斜杠的 "test.sdp"）
拼成 rtsp://<drone>:<port><suffix>
"""
from __future__ import annotations

import ipaddress
import re
from typing import Dict

#: 机载设备别名（可扩展；后续多机时加 "uav2": "192.168.1.89" 即可）
DRONE_ALIASES: Dict[str, str] = {
    "aircraft": "192.168.1.88",   # 机载电脑（遥测/控制）
    "onboard": "192.168.1.88",
    "gimbal": "192.168.1.99",     # 吊舱/相机（视频流在这里）
    "camera": "192.168.1.99",
    "pod": "192.168.1.99",
    "lq": "192.168.1.200",        # 图传模块管理口
    "link": "192.168.1.200",
}

DEFAULT_DRONE = "gimbal"
DEFAULT_PORT = 1234
DEFAULT_SUFFIX = "/test.sdp"

_SUFFIX_RE = re.compile(r"^[A-Za-z0-9._\-/]+$")


class VideoUrlError(ValueError):
    """地址参数不合法。"""


def resolve_drone(drone: str) -> str:
    """把别名或 IP 解析成 IPv4 字符串。"""
    drone = (drone or "").strip()
    if not drone:
        drone = DEFAULT_DRONE
    ip = DRONE_ALIASES.get(drone.lower(), drone)
    try:
        ipaddress.IPv4Address(ip)
    except ValueError as exc:
        known = "、".join(sorted(DRONE_ALIASES))
        raise VideoUrlError(
            f"无人机必须是 IPv4 地址或已知别名（{known}），收到: {drone!r}") from exc
    return ip


def normalize_suffix(suffix: str) -> str:
    """视频流后缀：允许 'test.sdp' 或 '/test.sdp'，统一为带前导斜杠。"""
    suffix = (suffix or "").strip()
    if not suffix:
        suffix = DEFAULT_SUFFIX
    if not suffix.startswith("/"):
        suffix = "/" + suffix
    if not _SUFFIX_RE.match(suffix):
        raise VideoUrlError(f"视频流后缀只能包含字母数字和 . _ - / ，收到: {suffix!r}")
    # 只写名字（如 "test"）时自动补 .sdp，避免返回 http 形式的怪路径
    last = suffix.rsplit("/", 1)[-1]
    if last and "." not in last:
        suffix += ".sdp"
    return suffix


def build_rtsp_url(drone: str = DEFAULT_DRONE, suffix: str = DEFAULT_SUFFIX,
                   port: int = DEFAULT_PORT) -> str:
    """拼出完整 RTSP 地址。"""
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise VideoUrlError(f"端口必须在 1~65535，收到: {port!r}")
    ip = resolve_drone(drone)
    path = normalize_suffix(suffix)
    return f"rtsp://{ip}:{port}{path}"


def describe_presets() -> Dict[str, object]:
    """给 API/Swagger 展示的默认值与别名。"""
    return {
        "drones": dict(DRONE_ALIASES),
        "default_drone": DEFAULT_DRONE,
        "default_port": DEFAULT_PORT,
        "default_suffix": DEFAULT_SUFFIX,
        "example_url": build_rtsp_url(),
    }
