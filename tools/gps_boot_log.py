"""重启飞控并抓取启动日志，专门观察 GPS 驱动初始化（STATUSTEXT / GPS_RAW_INT）。

用法：py tools/gps_boot_log.py --seconds 60
"""
from __future__ import annotations

import argparse
import sys
import time

from pymavlink import mavutil

GPS_RAW_INT_ID = 24


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.1.88")
    ap.add_argument("--port", type=int, default=14555)
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--no-reboot", action="store_true")
    args = ap.parse_args()

    def connect():
        conn = mavutil.mavlink_connection(f"udpout:{args.host}:{args.port}",
                                          source_system=255, source_component=190, timeout=1.0)
        hb = None
        deadline = time.time() + 8
        while time.time() < deadline and hb is None:
            conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                    mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=0.8)
        return conn if hb else None

    conn = connect()
    if conn is None:
        print("连接飞控失败")
        return 1
    print(f"已连接飞控 system={conn.target_system}")

    if not args.no_reboot:
        print("发送重启命令…")
        conn.mav.command_long_send(conn.target_system, conn.target_component, 246, 0, 1, 0, 0, 0, 0, 0, 0)
        time.sleep(2)
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        conn = None
        time.sleep(8)  # 等重启
        conn = connect()
        if conn is None:
            print("飞控重启后重新连接失败")
            return 1
        print("已重新连接，开始抓取启动日志")
    else:
        print("不重启，直接抓取日志")

    # 提高 GPS 消息频率
    try:
        conn.mav.command_long_send(conn.target_system, conn.target_component,
                                   mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                                   float(GPS_RAW_INT_ID), float(1e6 / 5), 0, 0, 0, 0, 0)
        conn.mav.request_data_stream_send(conn.target_system, conn.target_component, 1, 5, 1)
    except Exception as exc:  # noqa: BLE001
        print(f"请求数据流失败: {exc}")

    t_end = time.time() + args.seconds
    gps_count = 0
    text_count = 0
    while time.time() < t_end:
        try:
            conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                    mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            msg = conn.recv_match(type=["GPS_RAW_INT", "STATUSTEXT", "HEARTBEAT", "SYS_STATUS", "GPS_STATUS"],
                                  blocking=True, timeout=1.0)
        except Exception as exc:  # noqa: BLE001
            print(f"  收包异常: {exc}")
            continue
        if msg is None:
            continue
        mt = msg.get_type()
        if mt == "GPS_RAW_INT":
            gps_count += 1
            print(f"  [GPS_RAW_INT] fix={msg.fix_type} sats={msg.satellites_visible} "
                  f"lat={msg.lat/1e7:.7f} lon={msg.lon/1e7:.7f} eph={msg.eph}")
        elif mt == "STATUSTEXT":
            text_count += 1
            severity = {0: "EMERG", 1: "ALERT", 2: "CRIT", 3: "ERR", 4: "WARN",
                        5: "NOTICE", 6: "INFO", 7: "DEBUG"}.get(msg.severity, str(msg.severity))
            print(f"  [STATUSTEXT/{severity}] {msg.text}")
        elif mt == "GPS_STATUS":
            print(f"  [GPS_STATUS] sats_visible={msg.satellites_visible}")
    print(f"\n统计: GPS_RAW_INT {gps_count} 条, STATUSTEXT {text_count} 条")
    conn.close()
    return 0 if gps_count else 2


if __name__ == "__main__":
    sys.exit(main())
