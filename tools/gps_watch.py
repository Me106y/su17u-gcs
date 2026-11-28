"""诊断：重启飞控后观察 GPS 驱动是否启动（GPS_RAW_INT / STATUSTEXT / 参数）。

用法：
    py tools/gps_watch.py --seconds 90
    py tools/gps_watch.py --enable-gps2        # 顺带启用 GPS2 驱动（写参 + 重启）
"""
from __future__ import annotations

import argparse
import sys
import time

sys.path.insert(0, ".")
from app.config import load_config  # noqa: E402
from app.link.px4_link import (GPS_PARAM_NAMES, Px4ParamClient,  # noqa: E402
                               decode_int_param)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--enable-gps2", action="store_true")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args()

    cfg = load_config()
    if args.host:
        cfg.px4_host = args.host
    if args.port:
        cfg.px4_port = args.port

    with Px4ParamClient(cfg) as c:
        cur = c.read_params(GPS_PARAM_NAMES + ["GPS_2_CONFIG", "GPS_2_GNSS", "SER_GPS2_BAUD"])
        print("当前参数:")
        for k, v in cur.items():
            print(f"  {k:16s} = {decode_int_param(v)}")
        if args.enable_gps2:
            print("\n启用 GPS2 驱动（GPS_2_CONFIG=1, GPS_2_GNSS=7）...")
            res = c.write_params([("GPS_2_CONFIG", 1), ("GPS_2_GNSS", 7)])
            for r in res:
                print(f"  {r['name']} = {r['set']} {'OK' if r['ok'] else 'FAIL'} readback={decode_int_param(r['read_back'])}")
            if all(r["ok"] for r in res):
                print("重启飞控...")
                c.reboot()

    print(f"\n等待飞控重启（{args.seconds:.0f}s）并观察 GPS/STATUSTEXT ...")
    time.sleep(15)
    try:
        with Px4ParamClient(cfg) as c2:
            c2._conn.mav.request_data_stream_send(c2.target_system, c2.target_component, 1, 4, 1)
            t_end = time.time() + args.seconds
            gps_count = 0
            while time.time() < t_end:
                c2._conn.mav.heartbeat_send(c2._mavutil.mavlink.MAV_TYPE_GCS,
                                            c2._mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                msg = c2._conn.recv_match(type=["GPS_RAW_INT", "STATUSTEXT", "HEARTBEAT"],
                                          blocking=True, timeout=1.0)
                if msg is None:
                    continue
                mt = msg.get_type()
                if mt == "GPS_RAW_INT":
                    gps_count += 1
                    print(f"  GPS_RAW_INT #{gps_count}: fix={msg.fix_type} sats={msg.satellites_visible} "
                          f"lat={msg.lat/1e7:.7f} lon={msg.lon/1e7:.7f}")
                elif mt == "STATUSTEXT":
                    print(f"  STATUSTEXT: {msg.text}")
                elif mt == "HEARTBEAT":
                    print(f"  HEARTBEAT: mode={c2._mavutil.mode_string_v10(msg)}")
            if gps_count == 0:
                print("  仍未收到 GPS_RAW_INT → GPS 驱动未启动或硬件未接线")
    except Exception as exc:  # noqa: BLE001
        print(f"  观察失败: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
