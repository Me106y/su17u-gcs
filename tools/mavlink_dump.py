"""诊断：抓取 14555 链路上所有 MAVLink 消息类型 + SYS_STATUS 传感器位。

用法：py tools/mavlink_dump.py --seconds 12
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter

from pymavlink import mavutil


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.1.88")
    ap.add_argument("--port", type=int, default=14555)
    ap.add_argument("--seconds", type=float, default=12.0)
    args = ap.parse_args()

    conn = mavutil.mavlink_connection(f"udpout:{args.host}:{args.port}",
                                      source_system=255, source_component=190, timeout=1.0)
    hb = None
    deadline = time.time() + 8
    while time.time() < deadline and hb is None:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=0.8)
    if hb is None:
        print("无心跳")
        return 1
    print(f"飞控: system={conn.target_system} component={conn.target_component} "
          f"autopilot={hb.autopilot} type={hb.type}")

    # 主动请求关键消息
    for msg_id, hz in ((1, 2), (24, 5), (33, 2), (30, 5), (74, 2), (62, 2), (340, 1)):
        conn.mav.command_long_send(conn.target_system, conn.target_component,
                                   mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                                   float(msg_id), float(1e6 / hz), 0, 0, 0, 0, 0)
    conn.mav.request_data_stream_send(conn.target_system, conn.target_component, 1, 10, 1)

    counter: Counter = Counter()
    gps_msgs = []
    t_end = time.time() + args.seconds
    while time.time() < t_end:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        msg = conn.recv_match(blocking=True, timeout=0.5)
        if msg is None:
            continue
        mt = msg.get_type()
        counter[mt] += 1
        if mt == "GPS_RAW_INT":
            gps_msgs.append(msg)
        elif mt == "SYS_STATUS":
            present = msg.onboard_control_sensors_present
            enabled = msg.onboard_control_sensors_enabled
            health = msg.onboard_control_sensors_health
            gps_bit = mavutil.mavlink.MAV_SYS_STATUS_SENSOR_GPS
            print(f"  SYS_STATUS: GPS present={bool(present & gps_bit)} "
                  f"enabled={bool(enabled & gps_bit)} health={bool(health & gps_bit)}")
        elif mt == "GPS_STATUS":
            print(f"  GPS_STATUS: satellites_visible={msg.satellites_visible}")
        elif mt == "STATUSTEXT":
            print(f"  STATUSTEXT[{msg.severity}]: {msg.text}")

    print("\n=== 消息类型统计 ===")
    for mt, n in counter.most_common():
        print(f"  {mt:24s} {n}")
    if gps_msgs:
        m = gps_msgs[-1]
        print(f"\nGPS_RAW_INT: fix={m.fix_type} sats={m.satellites_visible} "
              f"lat={m.lat/1e7:.7f} lon={m.lon/1e7:.7f}")
    else:
        print("\n未收到 GPS_RAW_INT（GPS 驱动无输出）")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
