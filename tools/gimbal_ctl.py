"""云台控制：回中 / 固定角度（停止摆动）。

用法：
    py tools/gimbal_ctl.py --home            # 回中（停止自动扫描/摆动）
    py tools/gimbal_ctl.py --hold --pitch 0  # 固定俯仰 0°，保持不动
    py tools/gimbal_ctl.py --hold --pitch 0 --repeat 20   # 持续下发 20 次（2Hz）

说明：走 Prometheus 协议 MSG 102 GIMBALCONTROL（地→机 TCP 55555），
需要监听 55556 心跳，否则机载约 5s 后自动降落。
运行前请先关闭 SU17-GCS / 官方地面站（端口互斥）。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prom_protocol as P  # noqa: E402

STOP = threading.Event()
TEXT: list = []
GIMBAL: dict = {}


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
        except OSError:
            data = b""
        finally:
            conn.close()
        if data:
            try:
                P.decode(data)   # 只为消费心跳，保证机载不降落
            except Exception:  # noqa: BLE001
                pass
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
            mid, _, payload = P.decode(data)
        except Exception:  # noqa: BLE001
            continue
        if mid == P.MsgId.GIMBALSTATE:
            GIMBAL.clear()
            GIMBAL.update(payload)
        elif mid == P.MsgId.TEXTINFO:
            msg = payload.get("Message", "")
            if msg:
                TEXT.append(str(msg))
    sock.close()


def send_msg(ip: str, msg_id: int, payload: dict, uav_id: int = 1) -> int:
    frame = P.encode(msg_id, payload, uav_id)
    sock = socket.create_connection((ip, 55555), timeout=5)
    try:
        sock.sendall(frame)
    finally:
        sock.close()
    return len(frame)


def gimbal_control(rpy_mode: int = 1, roll: int = 2, pitch: int = 2, yaw: int = 2,
                   r: float = 0.0, p: float = 0.0, y: float = 0.0) -> dict:
    """构造 MSG 102。rpyMode: 1=manual 2=home；roll/pitch/yaw: 0 noCtl 1 velocity 2 angle。"""
    return {
        "Id": 1,
        "rpyMode": rpy_mode,
        "roll": roll,
        "pitch": pitch,
        "yaw": yaw,
        "rValue": float(r),
        "pValue": float(p),
        "yValue": float(y),
        "focusMode": 1,
        "zoomMode": 1,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="192.168.1.88")
    ap.add_argument("--uav-id", type=int, default=1)
    ap.add_argument("--home", action="store_true", help="回中")
    ap.add_argument("--hold", action="store_true", help="固定角度")
    ap.add_argument("--pitch", type=float, default=0.0, help="俯仰角（度，负=向下）")
    ap.add_argument("--roll", type=float, default=0.0)
    ap.add_argument("--yaw", type=float, default=0.0)
    ap.add_argument("--repeat", type=int, default=1, help="重复次数（2Hz）")
    ap.add_argument("--monitor", type=float, default=6.0, help="发送后监听秒数")
    args = ap.parse_args()

    threading.Thread(target=heartbeat_server, daemon=True).start()
    threading.Thread(target=udp_listener, daemon=True).start()
    time.sleep(0.5)

    # 握手（订阅状态）
    send_msg(args.ip, P.MsgId.MODESELECTION,
             P.p_mode_selection(mode=1, select_id=(args.uav_id,)), args.uav_id)
    print("已握手")

    try:
        if args.home:
            n = send_msg(args.ip, P.MsgId.GIMBALCONTROL, gimbal_control(rpy_mode=2), args.uav_id)
            print(f"已发送【回中】({n} bytes)")
            time.sleep(2.0)
        if args.hold:
            payload = gimbal_control(rpy_mode=1, roll=2, pitch=2, yaw=2,
                                     r=args.roll, p=args.pitch, y=args.yaw)
            for i in range(max(1, args.repeat)):
                send_msg(args.ip, P.MsgId.GIMBALCONTROL, payload, args.uav_id)
                print(f"已发送【固定角度】#{i+1} roll={args.roll} pitch={args.pitch} yaw={args.yaw}")
                time.sleep(0.5)
        t_end = time.time() + args.monitor
        while time.time() < t_end:
            if GIMBAL:
                imu = GIMBAL.get("imuAngle") or []
                print(f"[gimbal] mode={GIMBAL.get('mode')} imu={[round(float(x),1) for x in imu]}")
                time.sleep(0.5)
            else:
                time.sleep(0.3)
    finally:
        STOP.set()

    print("\n最近机载消息:")
    for m in TEXT[-6:]:
        print("  ", m)
    if not GIMBAL:
        print("注意：仍未收到 GIMBALSTATE —— 云台状态回传链路可能异常（见说明）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
