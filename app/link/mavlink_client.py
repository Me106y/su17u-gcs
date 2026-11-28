"""MAVLink 链路（P1 只做连接/心跳/遥测；P2 增加任务上传）。

两种模式：
- 真实模式：`udpin:0.0.0.0:1120` 监听飞控发来的 MAVLink（与 QGC 同款配置）；
- 演示模式（--demo）：本地合成遥测，便于无飞机时开发/自测。

安全约束 C1：本模块 **不发送** 任何解锁/起降/模式切换指令。
"""
from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import QThread, pyqtSignal

from app.config import Config
from app.core import geo

log = logging.getLogger(__name__)

# 需要提高频率的消息（PX4 支持 SET_MESSAGE_INTERVAL）
_MSG_INTERVALS = {
    30: 10.0,   # ATTITUDE
    33: 10.0,   # GLOBAL_POSITION_INT
    24: 2.0,    # GPS_RAW_INT
    1: 1.0,     # SYS_STATUS
    147: 2.0,   # BATTERY_STATUS
    74: 5.0,    # VFR_HUD
    62: 5.0,    # NAV_CONTROLLER_OUTPUT
    35: 5.0,    # RC_CHANNELS
}


class MavlinkWorker(QThread):
    telemetry = pyqtSignal(dict)
    linkChanged = pyqtSignal(bool)
    missionEvent = pyqtSignal(dict)   # {type: uploading|ack|error|cleared|arrived, ...}

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._stop = False
        self._mission_lock = threading.Lock()
        self._mission_req: Optional[Dict[str, Any]] = None
        self._demo_target: Optional[Dict[str, Any]] = None
        self._demo_arrived = False
        self._state: Dict[str, Any] = {
            "connected": False, "lat": None, "lon": None, "alt_rel": None, "alt_msl": None,
            "groundspeed": 0.0, "roll": 0.0, "pitch": 0.0, "yaw": 0.0,
            "battery_voltage": 0.0, "battery_pct": -1, "satellites": 0, "fix_type": 0,
            "mode": "UNKNOWN", "armed": False, "source": "demo" if cfg.demo else "mavlink",
        }
        self._last_emit = 0.0
        self._last_rx = 0.0

    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._stop = True

    # ------------------------------------------------------------------
    # 任务（P2）：上传 / 清除
    # ------------------------------------------------------------------
    def request_mission_upload(self, items: List[Dict[str, Any]]) -> None:
        with self._mission_lock:
            self._mission_req = {"type": "upload", "items": items, "ts": time.time()}
        if self.cfg.demo and items:
            it = items[0]
            self._demo_target = {"lat": it["x"] / 1e7, "lon": it["y"] / 1e7,
                                 "alt_rel": float(it["z"]), "speed": float(it.get("speed", 3.0))}
            self._demo_arrived = False
            log.info("演示模式任务已下发: %.6f, %.6f @ %.1fm", it["x"] / 1e7, it["y"] / 1e7, it["z"])
            self.missionEvent.emit({"type": "ack", "ok": True, "demo": True, "result": 0})

    def request_mission_clear(self) -> None:
        with self._mission_lock:
            self._mission_req = {"type": "clear", "ts": time.time()}
        if self.cfg.demo:
            self._demo_target = None
            self._demo_arrived = False
            self.missionEvent.emit({"type": "cleared", "demo": True})

    def _take_mission_req(self) -> Optional[Dict[str, Any]]:
        with self._mission_lock:
            req, self._mission_req = self._mission_req, None
        return req

    def _maybe_handle_mission(self, conn, mavutil) -> None:
        req = self._take_mission_req()
        if not req:
            return
        if time.time() - req.get("ts", 0) > 30:
            return  # 过期请求丢弃
        try:
            if req["type"] == "upload":
                self._upload_mission(conn, mavutil, req["items"])
            else:
                self._clear_mission(conn, mavutil)
        except Exception as exc:  # noqa: BLE001
            log.exception("任务操作失败")
            self.missionEvent.emit({"type": "error", "message": str(exc)})

    def _upload_mission(self, conn, mavutil, items: List[Dict[str, Any]]) -> None:
        log.info("开始上传航点，共 %d 个", len(items))
        self.missionEvent.emit({"type": "uploading", "count": len(items)})
        conn.mav.mission_count_send(conn.target_system, conn.target_component, len(items), 0)
        deadline = time.time() + 15.0
        while time.time() < deadline and not self._stop:
            msg = conn.recv_match(type=["MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"],
                                  blocking=True, timeout=0.5)
            if msg is None:
                continue
            mtype = msg.get_type()
            if mtype in ("MISSION_REQUEST", "MISSION_REQUEST_INT"):
                seq = msg.seq
                if 0 <= seq < len(items):
                    it = items[seq]
                    conn.mav.mission_item_int_send(
                        conn.target_system, conn.target_component,
                        it["seq"], it["frame"], it["command"], it["current"], it["autocontinue"],
                        it["param1"], it["param2"], it["param3"], it["param4"],
                        it["x"], it["y"], float(it["z"]),
                    )
                    self.missionEvent.emit({"type": "progress", "seq": seq, "total": len(items)})
            else:  # MISSION_ACK
                ok = msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED
                log.info("航点上传结果: %s (type=%s)", "成功" if ok else "失败", msg.type)
                self.missionEvent.emit({"type": "ack", "ok": ok, "result": int(msg.type)})
                return
        log.warning("航点上传超时")
        self.missionEvent.emit({"type": "error", "message": "航点上传超时（15s 无 ACK）"})

    def _clear_mission(self, conn, mavutil) -> None:
        log.info("清除航点")
        conn.mav.mission_clear_all_send(conn.target_system, conn.target_component, 0)
        deadline = time.time() + 8.0
        while time.time() < deadline and not self._stop:
            msg = conn.recv_match(type=["MISSION_ACK"], blocking=True, timeout=0.5)
            if msg is not None:
                self.missionEvent.emit({"type": "cleared", "result": int(msg.type)})
                return
        self.missionEvent.emit({"type": "cleared", "result": -1})

    def _emit(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_emit < 0.05:  # ≤20Hz
            return
        self._last_emit = now
        self._state["ts"] = now
        self.telemetry.emit(dict(self._state))

    def run(self) -> None:
        if self.cfg.demo:
            self._run_demo()
        else:
            self._run_real()

    # ------------------------------------------------------------------
    # 演示模式
    # ------------------------------------------------------------------
    def _run_demo(self) -> None:
        """演示模式：无目标点时绕圈；上传任务后按设定速度飞向目标点并在 1m 内悬停。"""
        home_lat, home_lon = 30.5728, 104.0668
        t0 = time.time()
        pos_lat, pos_lon = home_lat, home_lon
        log.info("MAVLink 演示模式启动（合成遥测，支持任务飞行）")
        emitted = False
        while not self._stop:
            now = time.time()
            t = now - t0
            tgt = self._demo_target
            if tgt:
                speed = float(tgt.get("speed", 3.0))
                step = speed * 0.1
                dist = geo.haversine_m(pos_lat, pos_lon, tgt["lat"], tgt["lon"])
                if dist <= max(1.0, step):
                    pos_lat, pos_lon = tgt["lat"], tgt["lon"]
                    if not self._demo_arrived:
                        self._demo_arrived = True
                        self.missionEvent.emit({"type": "arrived", "lat": pos_lat, "lon": pos_lon})
                else:
                    brg = geo.bearing_deg(pos_lat, pos_lon, tgt["lat"], tgt["lon"])
                    pos_lat, pos_lon = geo.offset_latlon(
                        pos_lat, pos_lon,
                        north_m=step * math.cos(math.radians(brg)),
                        east_m=step * math.sin(math.radians(brg)),
                    )
                yaw = geo.bearing_deg(pos_lat, pos_lon, tgt["lat"], tgt["lon"])
                alt = float(tgt.get("alt_rel", 5.0))
                mode = "AUTO.MISSION"
            else:
                angle = 2 * math.pi * (t / 60.0)  # 60s 一圈
                radius = 30.0
                pos_lat, pos_lon = geo.offset_latlon(
                    home_lat, home_lon,
                    north_m=radius * math.sin(angle),
                    east_m=radius * math.cos(angle),
                )
                yaw = (math.degrees(angle) + 90.0) % 360.0
                alt = 5.0 + 0.5 * math.sin(t / 5.0)
                mode = "AUTO.MISSION" if t > 2.0 else "POSITION"
            self._state.update({
                "connected": True, "lat": pos_lat, "lon": pos_lon,
                "alt_rel": alt, "alt_msl": 500.0 + alt,
                "groundspeed": 3.0 if tgt else 2.0, "roll": 0.0, "pitch": 0.0,
                "yaw": float(yaw),
                "battery_voltage": max(21.0, 25.2 - t * 0.01),
                "battery_pct": max(0, int(100 - t * 0.1)),
                "satellites": 12, "fix_type": 3, "mode": mode, "armed": t > 2.0,
            })
            if not emitted:
                emitted = True
                self.linkChanged.emit(True)
            self._last_rx = now
            self._emit()
            self.msleep(100)
        self._state["connected"] = False
        self.linkChanged.emit(False)

    # ------------------------------------------------------------------
    # 真实模式
    # ------------------------------------------------------------------
    def _run_real(self) -> None:
        try:
            from pymavlink import mavutil
        except ImportError:
            log.error("pymavlink 未安装，无法连接真实飞控；先 `pip install pymavlink` 或使用 --demo")
            return

        addr = f"udpin:0.0.0.0:{self.cfg.mavlink_udp_port}"
        log.info("MAVLink 监听: %s", addr)
        try:
            conn = mavutil.mavlink_connection(addr, source_system=255, source_component=190)
        except Exception:  # noqa: BLE001
            log.exception("MAVLink 连接失败")
            return

        last_stream_req = 0.0
        was_link = False
        try:
            while not self._stop:
                self._maybe_handle_mission(conn, mavutil)
                if last_stream_req == 0.0 or time.time() - last_stream_req > 5.0:
                    self._request_streams(conn, mavutil)
                    last_stream_req = time.time()
                try:
                    msg = conn.recv_match(blocking=True, timeout=0.5)
                except Exception:  # noqa: BLE001
                    log.warning("recv_match 异常，1s 后重试", exc_info=True)
                    self.msleep(1000)
                    continue
                now = time.time()
                if msg is not None:
                    self._handle_msg(msg, mavutil, now)
                    if not was_link:
                        was_link = True
                        self.linkChanged.emit(True)
                        log.info("MAVLink 链路已建立 (system=%s component=%s)", conn.target_system, conn.target_component)

                linked = (now - self._last_rx) <= self.cfg.link_timeout_s if self._last_rx else False
                if was_link and not linked:
                    was_link = False
                    self._state["connected"] = False
                    self.linkChanged.emit(False)
                    self._emit(force=True)
                    log.warning("MAVLink 链路超时（>%.1fs 无消息）", self.cfg.link_timeout_s)
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def _request_streams(self, conn, mavutil) -> None:
        try:
            conn.mav.request_data_stream_send(
                conn.target_system, conn.target_component,
                mavutil.mavlink.MAV_DATA_STREAM_ALL, int(self.cfg.telemetry_log_hz), 1)
            for msg_id, hz in _MSG_INTERVALS.items():
                conn.mav.command_long_send(
                    conn.target_system, conn.target_component,
                    mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0,
                    float(msg_id), float(int(1e6 / hz)), 0, 0, 0, 0, 0)
        except Exception:  # noqa: BLE001 - 发送失败不影响接收
            log.debug("请求数据流失败（可忽略）", exc_info=True)

    def _handle_msg(self, msg, mavutil, now: float) -> None:
        mtype = msg.get_type()
        self._last_rx = now
        s = self._state
        if mtype == "HEARTBEAT":
            s["connected"] = True
            s["mode"] = mavutil.mode_string_v10(msg)
            try:
                armed_bit = mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
                s["armed"] = bool(msg.base_mode & armed_bit)
            except Exception:  # noqa: BLE001
                pass
            self._emit(force=True)
            return
        if mtype == "GLOBAL_POSITION_INT":
            s["lat"] = msg.lat / 1e7
            s["lon"] = msg.lon / 1e7
            s["alt_msl"] = msg.alt / 1000.0
            s["alt_rel"] = msg.relative_alt / 1000.0
            s["yaw"] = (msg.hdg / 100.0) if msg.hdg != 65535 else s.get("yaw", 0.0)
        elif mtype == "GPS_RAW_INT":
            s["satellites"] = msg.satellites_visible
            s["fix_type"] = msg.fix_type
        elif mtype == "VFR_HUD":
            s["groundspeed"] = float(msg.groundspeed)
            s["alt_rel"] = float(msg.alt)
        elif mtype == "ATTITUDE":
            s["roll"] = math.degrees(msg.roll)
            s["pitch"] = math.degrees(msg.pitch)
            s["yaw"] = (math.degrees(msg.yaw) + 360.0) % 360.0
        elif mtype == "SYS_STATUS":
            s["battery_voltage"] = msg.voltage_battery / 1000.0
            if msg.battery_remaining >= 0:
                s["battery_pct"] = int(msg.battery_remaining)
        elif mtype == "BATTERY_STATUS":
            if msg.voltages and msg.voltages[0] != 65535:
                s["battery_voltage"] = sum(v for v in msg.voltages if v != 65535) / 1000.0
            if msg.battery_remaining >= 0:
                s["battery_pct"] = int(msg.battery_remaining)
        else:
            return
        self._emit()
