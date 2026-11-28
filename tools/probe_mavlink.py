"""在链路上寻找 MAVLink 端点（只发 GCS 心跳 + 监听，不发送任何控制指令）。

用法：py tools/probe_mavlink.py
"""
from __future__ import annotations

import socket
import sys
import time

try:
    from pymavlink import mavutil
except ImportError:
    print("需要 pymavlink: .venv\\Scripts\\python.exe -m pip install pymavlink")
    sys.exit(1)

CANDIDATES = [
    ("192.168.1.88", 14550), ("192.168.1.88", 14551), ("192.168.1.88", 14555),
    ("192.168.1.88", 14560), ("192.168.1.88", 14580), ("192.168.1.88", 1120),
    ("192.168.1.88", 8889), ("192.168.1.88", 20168),
    ("192.168.1.99", 14550), ("192.168.1.99", 14551), ("192.168.1.99", 1120),
    ("192.168.1.99", 14555), ("192.168.1.99", 8889),
    ("192.168.1.200", 14550), ("192.168.1.200", 1120),
]


def try_udp(host: str, port: int, window: float = 2.5) -> str:
    """发心跳并等回包。返回收到消息摘要或空。"""
    try:
        conn = mavutil.mavlink_connection(
            f"udpout:{host}:{port}", source_system=255, source_component=190, timeout=1.0
        )
    except Exception as exc:  # noqa: BLE001
        return f"连接失败: {exc}"
    seen = []
    t_end = time.time() + window
    try:
        while time.time() < t_end:
            conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                    mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            try:
                msg = conn.recv_match(blocking=True, timeout=0.6)
            except (ConnectionResetError, OSError):
                msg = None
            if msg is not None:
                seen.append(msg.get_type())
                if len(seen) >= 4:
                    break
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return ", ".join(seen)


def try_tcp(host: str, port: int, window: float = 2.0) -> str:
    try:
        with socket.create_connection((host, port), timeout=1.2) as s:
            s.settimeout(0.8)
            data = s.recv(64)
            return f"TCP 可连，收到 {len(data)} 字节"
    except OSError as exc:
        return f"不可连: {exc}"


def main() -> int:
    print("=== 探测 MAVLink 端点（仅心跳，无控制指令）===")
    found = []
    for host, port in CANDIDATES:
        got = try_udp(host, port)
        status = "OK" if got and "失败" not in got else "-"
        print(f"  UDP {host}:{port:<6} {status} {got}")
        if status == "OK":
            found.append((host, port, got))
    for host, port in [("192.168.1.88", 5760), ("192.168.1.88", 5762), ("192.168.1.99", 5760)]:
        r = try_tcp(host, port)
        print(f"  TCP {host}:{port:<6} {r}")
    print()
    if found:
        print("发现 MAVLink 端点:")
        for host, port, got in found:
            print(f"  {host}:{port} -> {got}")
    else:
        print("未发现 MAVLink 端点。PX4 参数配置需要其他途径（官方 GCS / 机载串口）。")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
