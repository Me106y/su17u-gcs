"""读取 PX4 参数（支持整型参数的位重解释）与 GPS 状态。只读，不修改。

用法：
    py tools/probe_gps.py --dump                 # 读 GPS/SER/EKF2 相关参数
    py tools/probe_gps.py --watch 8              # 监听 GPS_RAW_INT 8 秒
"""
from __future__ import annotations

import argparse
import struct
import sys
import time

try:
    from pymavlink import mavutil
except ImportError:
    print("需要 pymavlink")
    sys.exit(1)

PARAM_NAMES = [
    # GPS 端口
    "GPS_1_CONFIG", "GPS_2_CONFIG", "GPS_1_GNSS", "GPS_2_GNSS",
    "GPS_1_PROTOCOL", "GPS_2_PROTOCOL",
    "SER_GPS1_BAUD", "SER_GPS2_BAUD", "SER_GPS3_BAUD", "SENS_GPS_MASK", "GPS_1_BAUD",
    # EKF
    "EKF2_AID_MASK", "EKF2_HGT_MODE", "EKF2_GPS_CTRL", "EKF2_GPS_CHECK",
    # 电源/状态
    "SYS_HITL", "SENS_GNSS",
]


def as_int(f: float) -> int:
    """PX4 整型参数以 float 位模式传输，需按 int32 重解释。"""
    return struct.unpack("<i", struct.pack("<f", f))[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.1.88")
    ap.add_argument("--port", type=int, default=14555)
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--watch", type=float, default=0.0)
    args = ap.parse_args()

    conn = mavutil.mavlink_connection(f"udpout:{args.host}:{args.port}",
                                      source_system=255, source_component=190)
    # udpout 需先发 GCS 心跳，对端才会回数据
    hb = None
    deadline = time.time() + 10
    while time.time() < deadline and hb is None:
        conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
        hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=1.0)
    if hb is None:
        print("未收到飞控心跳")
        return 1
    print(f"飞控心跳: system={conn.target_system} autopilot={hb.autopilot} type={hb.type}")

    conn.mav.request_data_stream_send(conn.target_system, conn.target_component,
                                      mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)

    if args.dump:
        for name in PARAM_NAMES:
            conn.mav.param_request_read_send(conn.target_system, conn.target_component,
                                             name.encode(), -1)
        values = {}
        t_end = time.time() + 8
        while time.time() < t_end:
            msg = conn.recv_match(type=["PARAM_VALUE"], blocking=True, timeout=1)
            if msg is None:
                continue
            name = msg.param_id.rstrip("\x00")
            if name in PARAM_NAMES:
                values[name] = msg.param_value
            if len(values) >= len(PARAM_NAMES):
                break
        print("\n=== 参数 ===")
        for name in PARAM_NAMES:
            if name not in values:
                print(f"  {name:18s} = <未收到>")
                continue
            v = values[name]
            print(f"  {name:18s} = {v:g}   (int 重解释: {as_int(v)})")

    watch = max(args.watch, 0.0)
    if watch > 0:
        print(f"\n=== 监听 GPS 状态 {watch:.0f}s ===")
        conn.mav.request_data_stream_send(conn.target_system, conn.target_component,
                                          mavutil.mavlink.MAV_DATA_STREAM_ALL, 5, 1)
        gps_msgs = 0
        t_end = time.time() + watch
        while time.time() < t_end:
            msg = conn.recv_match(type=["GPS_RAW_INT", "GLOBAL_POSITION_INT", "HEARTBEAT"],
                                  blocking=True, timeout=0.5)
            if msg is None:
                continue
            mt = msg.get_type()
            if mt == "GPS_RAW_INT":
                gps_msgs += 1
                print(f"  GPS_RAW_INT: fix={msg.fix_type} sats={msg.satellites_visible} "
                      f"lat={msg.lat/1e7:.7f} lon={msg.lon/1e7:.7f} "
                      f"hdop={msg.eph/100 if msg.eph != 65535 else 'NA'}")
            elif mt == "HEARTBEAT":
                arranged = bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                print(f"  HEARTBEAT: mode={mavutil.mode_string_v10(msg)} armed={arranged}")
        if gps_msgs == 0:
            print("  仍无 GPS_RAW_INT：GPS 驱动未启动（GPS_1_CONFIG=0 或端口/波特率不对）")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
