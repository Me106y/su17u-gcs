"""Prometheus 协议链路诊断（只读 + 仅发握手/可选脚本），用于排查：
- 机载心跳是否到达（TCP 55556）
- 遥测是否到达（UDP 8889）
- 哪个 uav_id 能换来 UAVSTATE（MODESELECTION selectId）

用法：
    py tools/probe_prom.py                       # 依次用 uav_id 1..5 握手，各等 4s
    py tools/probe_prom.py --ids 3 --seconds 10  # 只测 id=3，监听 10s
    py tools/probe_prom.py --script /path/x.sh   # 额外触发一个功能脚本（谨慎）
"""
from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import time

sys.path.insert(0, ".")
from app.link import prom_protocol as proto  # noqa: E402

HOST = "192.168.1.88"
PORT = 55555
HB_PORT = 55556
UDP_PORT = 8889


def send(host: str, msg_id: int, payload: dict, robot_id: int = 1) -> bool:
    frame = proto.encode(msg_id, payload, robot_id=robot_id)
    try:
        with socket.create_connection((host, PORT), timeout=3.0) as s:
            s.sendall(frame)
        return True
    except OSError as exc:
        print(f"  发送 msg={msg_id} 失败: {exc}")
        return False


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default=HOST)
    p.add_argument("--ids", default="1,2,3,4,5", help="逗号分隔的 uav id 候选")
    p.add_argument("--seconds", type=float, default=4.0, help="每个 id 监听秒数")
    p.add_argument("--script", default=None, help="可选：触发一个机载脚本")
    p.add_argument("--dump-params", action="store_true", help="打印 PARAMSETTINGS 全部参数")
    args = p.parse_args()

    host = args.host
    ids = [int(x) for x in args.ids.split(",") if x.strip()]

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    udp.settimeout(0.3)
    udp.bind(("0.0.0.0", UDP_PORT))

    hb = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    hb.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    hb.settimeout(0.3)
    hb.bind(("0.0.0.0", HB_PORT))
    hb.listen(4)
    print(f"监听心跳 :{HB_PORT} / 遥测 UDP :{UDP_PORT}")

    seen = {}
    heartbeats = 0
    t_end = time.time() + args.seconds * len(ids) + 2
    for uid in ids:
        print(f"\n== 握手 uav_id={uid} ==")
        send(host, proto.MsgId.MODESELECTION, proto.p_mode_selection(mode=1, select_id=[uid]))
        if args.script:
            send(host, proto.MsgId.MODESELECTION, proto.p_script(args.script))
        t_until = time.time() + args.seconds
        while time.time() < t_until and time.time() < t_end:
            try:
                data, _ = udp.recvfrom(proto.BUF_LEN)
                mid, sid, payload = proto.decode(data)
                seen.setdefault((uid, mid), 0)
                seen[(uid, mid)] += 1
                if mid == proto.MsgId.UAVSTATE:
                    st = proto.parse_uav_state(payload)
                    print(f"  [UAVSTATE] uav_id={payload.get('uav_id')} sid={sid} "
                          f"lat={st['lat']} lon={st['lon']} mode={st['mode']} "
                          f"loc={st['location_source']} armed={st['armed']}")
                elif mid == proto.MsgId.PARAMSETTINGS:
                    scripts = proto.scripts_from_params(payload)
                    names = []
                    i = 0
                    while f"params[{i}].param_name" in payload:
                        names.append((payload.get(f"params[{i}].param_name"),
                                      payload.get(f"params[{i}].param_value")))
                        i += 1
                    print(f"  [PARAMSETTINGS] module={payload.get('param_module')} 参数数={len(names)} 脚本数={len(scripts)}")
                    if args.dump_params:
                        for n, v in names:
                            print(f"     {n} = {v}")
                    elif scripts:
                        for s in scripts:
                            print(f"     - {s.get('name')}  ->  {s.get('cmd')}")
                else:
                    print(f"  [msg {mid}] sid={sid} keys={list(payload)[:8]}")
            except socket.timeout:
                pass
            try:
                conn, addr = hb.accept()
                data = b""
                with conn:
                    conn.settimeout(0.5)
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) >= proto.HEADER_LEN:
                            need = proto.HEADER_LEN + struct.unpack("<I", data[2:6])[0] + proto.TAIL_LEN
                            if len(data) >= need:
                                break
                if data:
                    mid, sid, payload = proto.decode(data)
                    heartbeats += 1
                    if mid == proto.MsgId.HEARTBEAT:
                        info = proto.parse_heartbeat(payload)
                        print(f"  [HEARTBEAT] count={info['count']} cpu={info['cpu']} temp={info['temp']} "
                              f"nodes={info['nodes'][:3]}")
            except socket.timeout:
                pass

    print(f"\n心跳总数: {heartbeats}")
    print("收到的消息统计 (uav_id, msg_id) -> count:")
    for k, v in sorted(seen.items()):
        print(f"  {k} -> {v}")
    if not any(mid == proto.MsgId.UAVSTATE for (_, mid) in seen):
        print("\n未收到 UAVSTATE：检查 (1) 机载 launch 里的地面 IP 是否为 192.168.1.123；"
              "(2) Windows 防火墙是否拦截 UDP 8889；(3) MODESELECTION 的 uav_id 是否匹配。")
    udp.close()
    hb.close()
    return 0 if seen else 1


if __name__ == "__main__":
    sys.exit(main())
