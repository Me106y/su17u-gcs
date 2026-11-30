"""读取云台状态（MSG 4 GIMBALSTATE），观察是否在自动摆动。

用法：py tools/probe_gimbal.py --seconds 10
会占用 TCP 55556 / UDP 8889，运行前请先关闭 SU17-GCS 和官方地面站。
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prom_protocol as P  # noqa: E402

STOP = threading.Event()
GIMBAL: dict = {}
LATEST = {}


def heartbeat_server(port: int = 55556) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(16)
    srv.settimeout(0.5)
    while not STOP.is_set():
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        try:
            conn.settimeout(0.5)
            data = conn.recv(65536)
            if data:
                try:
                    mid, sid, payload = P.decode(data)
                    if mid == P.MsgId.HEARTBEAT:
                        LATEST["heartbeat"] = payload.get("count")
                except Exception:  # noqa: BLE001
                    pass
        except OSError:
            pass
        finally:
            conn.close()
    srv.close()


def udp_listener(port: int = 8889) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    sock.settimeout(0.5)
    while not STOP.is_set():
        try:
            data, _ = sock.recvfrom(1024 * 1024)
        except socket.timeout:
            continue
        try:
            mid, sid, payload = P.decode(data)
        except Exception:  # noqa: BLE001
            continue
        LATEST[mid] = payload
        if mid == P.MsgId.GIMBALSTATE:
            GIMBAL.update(payload)
    sock.close()


def send_handshake(ip: str, uav_id: int = 1) -> None:
    frame = P.encode(P.MsgId.MODESELECTION, P.p_mode_selection(mode=1, select_id=(uav_id,)), uav_id)
    sock = socket.create_connection((ip, 55555), timeout=5)
    try:
        sock.sendall(frame)
    finally:
        sock.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="192.168.1.88")
    ap.add_argument("--uav-id", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--json", action="store_true", help="打印完整 GIMBALSTATE JSON")
    args = ap.parse_args()

    threading.Thread(target=heartbeat_server, daemon=True).start()
    threading.Thread(target=udp_listener, daemon=True).start()
    time.sleep(0.5)
    send_handshake(args.ip, args.uav_id)
    print(f"握手 uav_id={args.uav_id}，监听云台状态 {args.seconds:.0f}s ...")

    pitches = []
    t_end = time.time() + args.seconds
    last_uav = 0.0
    while time.time() < t_end:
        if GIMBAL:
            mode = GIMBAL.get("mode")
            imu = GIMBAL.get("imuAngle") or []
            rotor = GIMBAL.get("rotorAngle") or []
            target = GIMBAL.get("rotorAngleTarget") or []
            if imu:
                pitches.append(float(imu[1]))
            print(f"[gimbal] mode={mode} imu(r,p,y)={[round(float(x),1) for x in imu]} "
                  f"rotor={[round(float(x),1) for x in rotor]} "
                  f"target={[round(float(x),1) for x in target]} "
                  f"rec={GIMBAL.get('isRecording')} zoom={GIMBAL.get('zoomVal')}")
            if args.json:
                print("  raw:", json.dumps(GIMBAL, ensure_ascii=False))
            time.sleep(0.5)
        else:
            time.sleep(0.2)
    if pitches:
        print(f"\npitch 范围: min={min(pitches):.1f}° max={max(pitches):.1f}° "
              f"幅度={max(pitches)-min(pitches):.1f}°（样本 {len(pitches)}）")
    else:
        print("未收到 GIMBALSTATE")
    STOP.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
