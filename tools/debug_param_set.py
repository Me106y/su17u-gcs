"""调试：尝试写一个 PX4 参数并打印所有回包（只改 GPS_1_CONFIG 做实验，随后可还原）。

用法：py tools/debug_param_set.py [--name GPS_1_CONFIG] [--value 1]
"""
from __future__ import annotations

import argparse
import struct
import sys
import time

from pymavlink import mavutil


def as_float(v: int) -> float:
    return struct.unpack("<f", struct.pack("<i", int(v)))[0]


def as_int(f: float) -> int:
    return struct.unpack("<i", struct.pack("<f", float(f)))[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.1.88")
    ap.add_argument("--port", type=int, default=14555)
    ap.add_argument("--name", default="GPS_1_CONFIG")
    ap.add_argument("--value", type=int, default=1)
    args = ap.parse_args()

    conn = mavutil.mavlink_connection(f"udpout:{args.host}:{args.port}",
                                      source_system=255, source_component=190, timeout=1.0)
    hb = None
    t_end = time.time() + 10
    while time.time() < t_end and hb is None:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=1.0)
    if hb is None:
        print("无心跳")
        return 1
    print(f"心跳 ok: system={conn.target_system} component={conn.target_component}")

    # 先读当前值
    conn.mav.param_request_read_send(conn.target_system, conn.target_component,
                                     args.name.encode(), -1)
    t_end = time.time() + 5
    while time.time() < t_end:
        msg = conn.recv_match(type="PARAM_VALUE", blocking=True, timeout=1.0)
        if msg and msg.param_id.rstrip("\x00") == args.name:
            print(f"读当前值: {args.name} = {msg.param_value:g} (int={as_int(msg.param_value)})")
            break

    for label, value, ptype in [
        ("REAL32 位模式", as_float(args.value), mavutil.mavlink.MAV_PARAM_TYPE_REAL32),
        ("INT32 数值", float(args.value), mavutil.mavlink.MAV_PARAM_TYPE_INT32),
    ]:
        print(f"\n--- 尝试写入 {args.name}={args.value} 用 {label} ---")
        conn.mav.param_set_send(conn.target_system, conn.target_component,
                                args.name.encode(), value, ptype)
        t_end = time.time() + 6
        while time.time() < t_end:
            conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                    mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            msg = conn.recv_match(type=["PARAM_VALUE", "COMMAND_ACK", "STATUSTEXT"],
                                  blocking=True, timeout=1.0)
            if msg is None:
                continue
            mt = msg.get_type()
            if mt == "PARAM_VALUE":
                name = msg.param_id.rstrip("\x00")
                if name == args.name:
                    print(f"  PARAM_VALUE: {name} = {msg.param_value:g} (int={as_int(msg.param_value)})")
            elif mt == "STATUSTEXT":
                print(f"  STATUSTEXT: {msg.text}")
            else:
                print(f"  {mt}")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
