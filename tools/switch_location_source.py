#!/usr/bin/env python
"""切换机载定位源（复刻官方 GCS「定位源切换」的协议行为）。

原理（来自官方源码 Modules/communication/utils/switch_location_source.cpp）：
官方切换定位源时，会向 `/uavNN/prometheus/param_settings` 发布 ParamSettings，内容为
  - /uav_control_main_1/control/location_source
  - /uav_control_main_1/px4_params/<PX4 参数> = <预设值>
  - /uav_control_main_1/enable_px4_params_load = true
uav_control 收到后会把 PX4 参数写进飞控（必要时自动重启飞控）。

本工具只发这一条官方协议消息，不修改机载任何代码/文件。

用法：
    python tools/switch_location_source.py --source gps       # 切到 GPS 定位
    python tools/switch_location_source.py --source mid360    # 切回 MID360 定位
    python tools/switch_location_source.py --source gps --dry-run
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import prom_protocol as P  # noqa: E402

UAV_ID = 1
NODE = f"/uav_control_main_{UAV_ID}"

# 预设来源：官方 GCS「系统设置 → 定位源设置」表格（已从机载读取确认）
PRESETS = {
    # name: (EKF2_AID_MASK, EKF2_HGT_MODE, COM_ARM_WO_GPS, EKF2_RNG_AID, GPS_1_CONFIG, location_source id)
    "gps":   (1, 1, 0, 1, 201, 4),
    "rtk":   (1, 1, 0, 1, 201, 5),
    "mid360": (24, 3, 1, 0, 0, 10),
    "bsa_slam": (24, 3, 1, 0, 0, 11),
    "vins":  (24, 3, 1, 0, 0, 7),
}


def build_params(source: str) -> list[tuple[str, object, int]]:
    aid, hgt, wo_gps, rng_aid, gps_cfg, loc_id = PRESETS[source]
    return [
        (f"{NODE}/control/location_source", loc_id, 1),
        (f"{NODE}/px4_params/EKF2_AID_MASK", aid, 1),
        (f"{NODE}/px4_params/EKF2_HGT_MODE", hgt, 1),
        (f"{NODE}/px4_params/COM_ARM_WO_GPS", wo_gps, 1),
        (f"{NODE}/px4_params/EKF2_RNG_AID", rng_aid, 1),
        (f"{NODE}/px4_params/GPS_1_CONFIG", gps_cfg, 1),
        (f"{NODE}/enable_px4_params_load", "true", 5),
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="切换机载定位源（官方协议 ParamSettings）")
    ap.add_argument("--source", required=True, choices=sorted(PRESETS), help="目标定位源")
    ap.add_argument("--host", default="192.168.1.88")
    ap.add_argument("--port", type=int, default=55555)
    ap.add_argument("--dry-run", action="store_true", help="只打印不发送")
    args = ap.parse_args(argv)

    params = build_params(args.source)
    payload = P.p_params_set(params, module=6)
    frame = P.encode(P.MsgId.PARAMSETTINGS, payload, UAV_ID)
    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    try:
        with socket.create_connection((args.host, args.port), timeout=6) as s:
            s.sendall(frame)
    except OSError as exc:
        print(f"发送失败: {exc}", file=sys.stderr)
        return 1
    print(f"已发送定位源切换: {args.source}")
    for name, value, _t in params:
        print(f"  {name} = {value}")
    print("请观察机载反馈（px4 params init success）并确认定位数据后起飞。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

