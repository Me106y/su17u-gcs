"""通过 MAVLink Shell 在飞控上执行只读命令（用于诊断，不修改参数）。

用 SERIAL_CONTROL 的 DEV_SHELL（QGC「MAVLink Console」同款通道）。
用法：
    py tools/mavlink_shell.py "gps status"
    py tools/mavlink_shell.py "param show GPS_*"
"""
from __future__ import annotations

import sys
import time

from pymavlink import mavutil

SERIAL_CONTROL_DEV_SHELL = 10
SERIAL_CONTROL_FLAG_REPLY = 1


def run_shell(cmd: str, host: str = "192.168.1.88", port: int = 14555, wait: float = 8.0) -> str:
    conn = mavutil.mavlink_connection(f"udpout:{host}:{port}",
                                      source_system=255, source_component=190, timeout=1.0)
    hb = None
    deadline = time.time() + 8
    while time.time() < deadline and hb is None:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=0.8)
    if hb is None:
        raise TimeoutError("无飞控心跳")

    data = (cmd + "\n").encode()
    conn.mav.serial_control_send(SERIAL_CONTROL_DEV_SHELL, SERIAL_CONTROL_FLAG_REPLY,
                                 0, 0, len(data), data.ljust(70, b"\x00"))

    out = []
    t_end = time.time() + wait
    while time.time() < t_end:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        msg = conn.recv_match(type="SERIAL_CONTROL", blocking=True, timeout=0.8)
        if msg is None:
            continue
        chunk = bytes(msg.data[:msg.count]).decode("utf-8", "ignore")
        if chunk:
            out.append(chunk)
            if len("".join(out)) > 8000:
                break
    conn.close()
    return "".join(out)


def main() -> int:
    if len(sys.argv) < 2:
        print('用法: py tools/mavlink_shell.py "gps status"')
        return 1
    cmd = " ".join(sys.argv[1:])
    print(f"$ {cmd}")
    try:
        print(run_shell(cmd))
    except Exception as exc:  # noqa: BLE001
        print(f"执行失败: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
