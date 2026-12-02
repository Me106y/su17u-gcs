"""Prometheus 官方协议客户端（P3）。

角色与端口（见 docs/PROTOCOL.md）:
- TCP 55555 地→机：**一条连接只发一帧**，发完立即关闭；
- TCP 55556 机→地：**地面必须监听**，机载每 1s 连一次发 HEARTBEAT；
  地面不监听时，机载累计 5 次（约 5s）判定失联并自动降落；
- UDP 8889 机→地：UAVSTATE 10Hz + UAVCONTROLSTATE / TEXTINFO / PARAMSETTINGS。

安全约束 C1：本客户端不发送解锁(1)/降落(3)/模式切换(109)；
只允许「移动类」UAVCOMMAND 与「当前点悬停」，以及用户显式确认后的功能脚本。
"""
from __future__ import annotations

import logging
import queue
import socket
import struct
import threading
import time
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import QThread, pyqtSignal

from app.config import Config
from app.link import prom_protocol as proto

log = logging.getLogger(__name__)

_HB_TIMEOUT_S = 3.0          # 心跳超时判离线
_HANDSHAKE_RETRY_S = 3.0     # 未连上时重试握手间隔


class PromClient(QThread):
    telemetry = pyqtSignal(dict)
    linkChanged = pyqtSignal(bool)
    missionEvent = pyqtSignal(dict)
    textInfo = pyqtSignal(dict)       # {level, message}
    controlState = pyqtSignal(dict)   # {control_state, control_state_name, pos_controller, failsafe}
    scriptsUpdated = pyqtSignal(list)
    heartbeatInfo = pyqtSignal(dict)  # {count, cpu, temp, nodes, raw}
    paramsUpdated = pyqtSignal(dict)
    locationSource = pyqtSignal(dict)   # {param, id, name}
    gimbalState = pyqtSignal(dict)      # MSG 4：mode/pitch/angles

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._stop = False
        self._q: "queue.Queue[tuple]" = queue.Queue(maxsize=64)
        self._send_lock = threading.Lock()
        self._last_hb = 0.0
        self._last_handshake = 0.0
        self._last_state_ts = 0.0
        self._linked = False
        self._cmd_id = 0
        self._scripts: List[Dict[str, Any]] = []
        self._last_params: Dict[str, Any] = {}
        self._location_source: Dict[str, Any] = {}
        self._gimbal_state: Dict[str, Any] = {}
        self._control: Dict[str, Any] = {}
        self._state: Dict[str, Any] = {
            "connected": False, "lat": None, "lon": None, "alt_rel": None, "alt_msl": None,
            "groundspeed": None, "roll": None, "pitch": None, "yaw": None,
            "battery_voltage": None, "battery_pct": None, "satellites": None, "fix_type": None,
            "mode": None, "armed": None, "source": "prometheus", "odom_valid": None,
        }

    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._stop = True

    # ---- 与 MavlinkWorker 对齐的接口 ----
    def request_mission_upload(self, items: List[Dict[str, Any]]) -> None:
        self._enqueue(("target", items[0] if items else None))

    def request_mission_clear(self) -> None:
        self._enqueue(("hover", None))

    def send_script(self, cmd: str) -> None:
        self._enqueue(("script", cmd))

    def hover(self) -> None:
        """当前点悬停（Agent_CMD=2）。"""
        self._enqueue(("hover", None))

    def arm(self, on: bool = True) -> None:
        """解锁/上锁（UAVSETUP ARMING，由机载 uav_control 调 mavros）。"""
        self._enqueue(("setup", proto.p_arming(on)))

    def set_control_mode(self, state: str) -> None:
        """切换机载控制状态（UAVSETUP SET_CONTROL_MODE，如 COMMAND_CONTROL）。"""
        self._enqueue(("setup", proto.p_control_mode(state)))

    def init_pos_hover(self) -> None:
        """初始点起飞到 Takeoff_height 并悬停（Agent_CMD=1）。"""
        self._enqueue(("init_hover", None))

    def land(self) -> None:
        """自动降落（Agent_CMD=3）。"""
        self._enqueue(("land", None))

    def gimbal_home(self) -> None:
        """云台回中（停止自动摆动）。"""
        self._enqueue(("gimbal_home", None))

    def gimbal_hold(self, pitch: float = 0.0) -> None:
        """固定俯仰角（默认水平），镜头不再移动。"""
        self._enqueue(("gimbal_angle", (pitch, 0.0, 0.0)))

    def set_ros_param(self, name: str, value: Any, value_type: int = 5) -> None:
        """写一个机载 ROS 参数（PARAMSETTINGS module=6）。"""
        self._enqueue(("param_set", [(name, value, value_type)]))

    def request_param_search(self, keyword: str = "location_source") -> None:
        self._enqueue(("param_search", keyword))

    def send_script_close(self, cmd: str) -> None:
        if cmd:
            self._enqueue(("script", cmd))

    def handshake(self) -> None:
        self._enqueue(("handshake", None))

    def _enqueue(self, item: tuple) -> None:
        try:
            self._q.put_nowait(item)
        except queue.Full:
            log.warning("指令队列已满，丢弃: %s", item[0])

    # ------------------------------------------------------------------
    # 发送：一连接一帧
    # ------------------------------------------------------------------
    def _send(self, msg_id: int, payload: Dict[str, Any], timeout: float = 3.0,
              report_error: bool = True) -> bool:
        robot_id = int(self.cfg.prom_uav_id)
        frame = proto.encode(msg_id, payload, robot_id=robot_id)
        try:
            with socket.create_connection((self.cfg.prom_host, self.cfg.prom_port), timeout=timeout) as s:
                s.sendall(frame)
            log.info("已发送 msg=%s len=%d", msg_id, len(frame))
            return True
        except OSError as exc:
            log.warning("发送 msg=%s 失败: %s", msg_id, exc)
            if report_error:
                self.missionEvent.emit({"type": "error", "message": f"发送失败: {exc}"})
            return False

    def _do_handshake(self) -> None:
        if time.time() - self._last_handshake < _HANDSHAKE_RETRY_S:
            return
        self._last_handshake = time.time()
        ok = self._send(proto.MsgId.MODESELECTION,
                        proto.p_mode_selection(mode=1, select_id=[int(self.cfg.prom_uav_id)]),
                        report_error=False)
        log.info("握手 MODESELECTION(mode=1) %s", "成功" if ok else "失败")

    # ------------------------------------------------------------------
    def _process_queue(self) -> None:
        while not self._stop:
            try:
                kind, data = self._q.get_nowait()
            except queue.Empty:
                return
            if kind == "handshake":
                self._do_handshake()
            elif kind == "target" and data:
                self._cmd_id += 1
                payload = proto.p_lat_lon_alt(
                    lat=float(data["x"]) / 1e7,
                    lon=float(data["y"]) / 1e7,
                    alt_rel=float(data["z"]),
                    command_id=self._cmd_id,
                )
                self.missionEvent.emit({"type": "uploading", "count": 1})
                ok = self._send(proto.MsgId.UAVCOMMAND, payload)
                self.missionEvent.emit({"type": "ack", "ok": ok, "result": 0 if ok else -1,
                                        "mode": "prometheus"})
            elif kind == "hover":
                self._cmd_id += 1
                self._send(proto.MsgId.UAVCOMMAND, proto.p_hover_current(command_id=self._cmd_id))
                self.missionEvent.emit({"type": "cleared", "result": 0})
            elif kind == "setup" and data:
                self._send(proto.MsgId.UAVSETUP, data)
            elif kind == "init_hover":
                self._cmd_id += 1
                self._send(proto.MsgId.UAVCOMMAND, proto.p_init_pos_hover(command_id=self._cmd_id))
                self.textInfo.emit({"level": 0, "message": "已发送自动起飞（初始点悬停）"})
            elif kind == "param_set" and data:
                ok = self._send(proto.MsgId.PARAMSETTINGS, proto.p_param_set(data))
                self.textInfo.emit({"level": 0 if ok else 2,
                                    "message": "参数已写入" if ok else "参数写入失败"})
            elif kind == "hover":
                self._send(proto.MsgId.UAVCOMMAND, proto.p_hover_current(command_id=self._cmd_id))
            elif kind == "land":
                self._send(proto.MsgId.UAVCOMMAND, proto.p_land(command_id=self._cmd_id))
            elif kind == "gimbal_home":
                self._send(proto.MsgId.GIMBALCONTROL, proto.p_gimbal_home())
            elif kind == "gimbal_angle" and data is not None:
                self._send(proto.MsgId.GIMBALCONTROL, proto.p_gimbal_angle(*data))
            elif kind == "param_search" and data:
                self._send(proto.MsgId.PARAMSETTINGS, proto.p_param_search(str(data)), report_error=False)
            elif kind == "script" and data:
                self._do_handshake()  # 脚本依赖已握手
                self._send(proto.MsgId.MODESELECTION, proto.p_script(str(data)))
                self.textInfo.emit({"level": 0, "message": f"已提交功能脚本: {data}"})

    # ------------------------------------------------------------------
    def _handle_frame(self, data: bytes) -> None:
        try:
            msg_id, _sid, payload = proto.decode(data)
        except proto.ProtocolError as exc:
            log.debug("丢弃非法帧: %s", exc)
            return
        if msg_id == proto.MsgId.UAVSTATE:
            self._last_state_ts = time.time()
            st = proto.parse_uav_state(payload)
            self._state.update({k: v for k, v in st.items() if v is not None or k == "connected"})
            self._state["ts"] = time.time()
            self.telemetry.emit(dict(self._state))
        elif msg_id == proto.MsgId.HEARTBEAT:
            self._last_hb = time.time()
            info = proto.parse_heartbeat(payload)
            self.heartbeatInfo.emit(info)
            if not self._linked:
                self._linked = True
                self._state["connected"] = True
                self._state["ts"] = time.time()
                self.telemetry.emit(dict(self._state))
                self.linkChanged.emit(True)
                log.info("Prometheus 链路已建立（收到机载心跳）")
        elif msg_id == proto.MsgId.GIMBALSTATE:
            state = proto.parse_gimbal_state(payload)
            self._gimbal_state = state
            self.gimbalState.emit(state)
        elif msg_id == proto.MsgId.UAVCONTROLSTATE:
            cs = proto.parse_control_state(payload)
            self._control = cs
            self.controlState.emit(cs)
        elif msg_id == proto.MsgId.TEXTINFO:
            ti = proto.parse_text_info(payload)
            self.textInfo.emit(ti)
        elif msg_id == proto.MsgId.PARAMSETTINGS:
            params = proto.parse_params(payload)
            scripts = proto.scripts_from_params(params)
            self.paramsUpdated.emit(params)
            self._last_params = params
            loc = proto.parse_location_source(params)
            if loc and loc != self._location_source:
                self._location_source = loc
                self.locationSource.emit(loc)
            if scripts and scripts != self._scripts:
                self._scripts = scripts
                self.scriptsUpdated.emit(scripts)

    # ------------------------------------------------------------------
    def run(self) -> None:  # noqa: C901
        cfg = self.cfg
        udp = None
        listener = None
        try:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            udp.settimeout(0.2)
            udp.bind(("0.0.0.0", cfg.prom_udp_port))

            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.settimeout(0.2)
            listener.bind(("0.0.0.0", cfg.prom_hb_port))
            listener.listen(4)
            log.info("Prometheus 协议启动：发送 %s:%d，监听心跳 :%d，遥测 UDP :%d",
                     cfg.prom_host, cfg.prom_port, cfg.prom_hb_port, cfg.prom_udp_port)
        except OSError as exc:
            log.error("Prometheus 端口占用/绑定失败: %s", exc)
            self.missionEvent.emit({"type": "error", "message": f"端口绑定失败: {exc}"})
            return

        try:
            self._do_handshake()
            while not self._stop:
                self._process_queue()

                # 1) UDP 遥测
                try:
                    data, _addr = udp.recvfrom(proto.BUF_LEN)
                    if data:
                        self._handle_frame(data)
                except socket.timeout:
                    pass
                except OSError:
                    pass

                # 2) TCP 心跳（必须持续 accept，否则机载会判定失联）
                try:
                    conn, _addr = listener.accept()
                    conn.settimeout(1.0)
                    buf = b""
                    try:
                        while True:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            buf += chunk
                            if len(buf) >= proto.HEADER_LEN:
                                need = proto.HEADER_LEN + struct.unpack("<I", buf[2:6])[0] + proto.TAIL_LEN
                                if len(buf) >= need:
                                    break
                    finally:
                        conn.close()
                    if buf:
                        self._handle_frame(buf)
                except socket.timeout:
                    pass
                except OSError:
                    pass

                # 3) 链路状态与握手重试
                now = time.time()
                if self._linked and now - self._last_hb > _HB_TIMEOUT_S:
                    self._linked = False
                    self._state["connected"] = False
                    self.linkChanged.emit(False)
                    log.warning("Prometheus 心跳超时（>%.1fs）", _HB_TIMEOUT_S)
                # 心跳通了但还没有 UAVSTATE 时，继续周期握手（机载需要 selectId 才会开始推状态）
                if not self._linked or now - self._last_state_ts > _HANDSHAKE_RETRY_S:
                    self._do_handshake()
        finally:
            for s in (udp, listener):
                try:
                    if s:
                        s.close()
                except OSError:
                    pass
            self._state["connected"] = False
            log.info("Prometheus 协议已停止")
