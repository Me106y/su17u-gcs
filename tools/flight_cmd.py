"""悬停 / 降落命令（户外测试用，带安全校验）。

前提（与官方手册一致）：
1. 遥控器 SWA 拨到最下方保持 2 秒 → 解锁（armed=true）
2. SWB 拨到最下方 → COMMAND_CONTROL（OFFBOARD）
3. 若还没起飞：先手动推油门起飞，或先切回 SWB 最上再起飞
4. 本工具只在 armed=true 且 control_state=COMMAND_CONTROL 时才发送

用法：
    py tools/flight_cmd.py --status                 # 只看当前是否满足执行条件（不发任何指令）
    py tools/flight_cmd.py --hover --confirm        # 悬停（当前点保持）
    py tools/flight_cmd.py --land --confirm         # 自动降落

运行前请关闭 SU17-GCS / 官方地面站（55556、8889 端口互斥）。
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.flight_cmd import RC_GUIDE, check_flight_command, control_state_name  # noqa: E402
from app.link import prom_protocol as P  # noqa: E402

STOP = threading.Event()
STATE: dict = {}
CONTROL: dict = {}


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
                P.decode(data)   # 消费心跳，避免机载 5s 超时降落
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
        if mid == P.MsgId.UAVSTATE:
            STATE.clear()
            STATE.update(payload)
        elif mid == P.MsgId.UAVCONTROLSTATE:
            CONTROL.clear()
            CONTROL.update(payload)
    sock.close()


def send(ip: str, msg_id: int, payload: dict, uav_id: int = 1) -> int:
    frame = P.encode(msg_id, payload, uav_id)
    sock = socket.create_connection((ip, 55555), timeout=5)
    try:
        sock.sendall(frame)
    finally:
        sock.close()
    return len(frame)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default="192.168.1.88")
    ap.add_argument("--uav-id", type=int, default=1)
    ap.add_argument("--status", action="store_true", help="只查询是否满足条件")
    ap.add_argument("--hover", action="store_true")
    ap.add_argument("--land", action="store_true")
    ap.add_argument("--confirm", action="store_true", help="确认发送（安全开关）")
    ap.add_argument("--wait", type=float, default=6.0, help="等待状态就绪秒数")
    args = ap.parse_args()

    threading.Thread(target=heartbeat_server, daemon=True).start()
    threading.Thread(target=udp_listener, daemon=True).start()
    time.sleep(0.5)
    send(args.ip, P.MsgId.MODESELECTION, P.p_mode_selection(mode=1, select_id=(args.uav_id,)), args.uav_id)

    deadline = time.time() + args.wait
    while time.time() < deadline and not (STATE and CONTROL):
        send(args.ip, P.MsgId.MODESELECTION, P.p_mode_selection(mode=1, select_id=(args.uav_id,)),
             args.uav_id)
        time.sleep(1.5)

    try:
        if not STATE:
            print("[失败] 未收到 UAVSTATE，检查链路/是否已关闭 SU17-GCS 与官方地面站")
            return 1
        armed = bool(STATE.get("armed"))
        ctrl = CONTROL.get("control_state")
        ctrl_name = control_state_name(ctrl)
        print(f"连接正常：armed={armed}  control_state={ctrl_name}  mode={STATE.get('mode')}  "
              f"batt={STATE.get('battery_percetage')}%  pos={[round(float(x),2) for x in (STATE.get('position') or [])]}")
        print("遥控器指南：\n" + RC_GUIDE)

        actions = []
        if args.hover:
            actions.append("hover")
        if args.land:
            actions.append("land")
        if args.status or not actions:
            for a in ("hover", "land"):
                reason = check_flight_command(a, "prometheus", True, armed, ctrl_name)
                print(f"  {a}: {'允许' if reason is None else '拒绝 - ' + reason}")
            return 0

        if not args.confirm:
            print("\n[未发送] 需要加 --confirm 才会真正下发指令")
            return 1

        for a in actions:
            reason = check_flight_command(a, "prometheus", True, armed, ctrl_name)
            if reason:
                print(f"[拒绝] {a}: {reason}")
                return 1
            payload = P.p_hover_current() if a == "hover" else P.p_land()
            n = send(args.ip, P.MsgId.UAVCOMMAND, payload, args.uav_id)
            print(f"[已发送] {a}（Agent_CMD={payload['Agent_CMD']}, {n} bytes）")
            time.sleep(0.5)
        print("指令已下发。请持续观察飞机状态；异常立即 SWB 拨最上方改手动控制。")
        return 0
    finally:
        STOP.set()


if __name__ == "__main__":
    sys.exit(main())
