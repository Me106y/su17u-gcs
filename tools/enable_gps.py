"""读取/启用 PX4 GPS（CLI，便于现场操作与回滚）。

用法：
    py tools/enable_gps.py --read                 # 只读当前参数与 GPS 状态
    py tools/enable_gps.py --plan                 # 只打印将要修改的参数（不写入）
    py tools/enable_gps.py --apply                # 写入 GPS 模式参数并重启飞控
    py tools/enable_gps.py --apply --mode vision  # 还原视觉/雷达定位参数
"""
from __future__ import annotations

import argparse
import sys
import time

sys.path.insert(0, ".")
from app.config import load_config  # noqa: E402
from app.link.px4_link import (GPS_PARAM_NAMES, Px4ParamClient,  # noqa: E402
                               build_gps_plan, decode_int_param, describe_params)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--mode", default="gps", choices=["driver", "gps", "vision"])
    ap.add_argument("--no-reboot", action="store_true")
    ap.add_argument("--with-flow", action="store_true", help="GPS + 光流（EKF2_AID_MASK=3）")
    args = ap.parse_args()

    cfg = load_config()
    if args.host:
        cfg.px4_host = args.host
    if args.port:
        cfg.px4_port = args.port
    if not (args.read or args.plan or args.apply):
        args.read = True

    with Px4ParamClient(cfg) as client:
        print(f"已连接飞控 {cfg.px4_host}:{cfg.px4_port}")
        current = client.read_params(GPS_PARAM_NAMES)
        print("\n=== 当前参数 ===")
        for k in GPS_PARAM_NAMES:
            v = current.get(k)
            print(f"  {k:16s} = {'<未收到>' if v is None else decode_int_param(v)}")
        print("=== 含义 ===")
        for k, v in describe_params(current).items():
            print(f"  {k:16s} -> {v}")

        plan = build_gps_plan(current, args.mode, args.with_flow)
        print(f"\n=== 目标模式: {args.mode} ===")
        if plan.changes:
            for name, value in plan.changes:
                print(f"  将写入 {name} = {value}")
        else:
            print("  无需修改（已是目标状态）")
        for note in plan.notes:
            print(f"  ! {note}")

        if args.apply:
            if plan.changes:
                print("\n=== 写入参数 ===")
                results = client.write_params(plan.changes)
                for r in results:
                    print(f"  {r['name']} = {r['set']}  {'OK' if r['ok'] else 'FAIL'}  (readback={r['read_back']})")
                if not all(r["ok"] for r in results):
                    print("存在写入失败，已中止，不重启飞控")
                    return 1
            else:
                print("\n参数已是目标状态（可能上次已写入），直接重启使其生效")
            if not args.no_reboot:
                print("\n=== 重启飞控（约 20~30 秒） ===")
                client.reboot()
            else:
                print("\n未重启飞控（--no-reboot）")

    if args.apply:
        print("\n等待飞控重启后读取 GPS 状态…")
        time.sleep(15)
        try:
            with Px4ParamClient(cfg) as c2:
                c2._conn.mav.request_data_stream_send(c2.target_system, c2.target_component, 1, 4, 1)
                t_end = time.time() + 25
                got = False
                while time.time() < t_end:
                    msg = c2._conn.recv_match(type=["GPS_RAW_INT"], blocking=True, timeout=1)
                    if msg is None:
                        continue
                    got = True
                    print(f"  GPS_RAW_INT: fix={msg.fix_type} sats={msg.satellites_visible} "
                          f"lat={msg.lat/1e7:.7f} lon={msg.lon/1e7:.7f}")
                if not got:
                    print("  未收到 GPS_RAW_INT：请确认 GPS 天线/接线，或到室外有星处再试")
        except Exception as exc:  # noqa: BLE001
            print(f"  重启后读取失败: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
