"""MAVLink 链路（P1 只做连接/心跳/遥测；P2 增加任务上传）。

两种模式：
- 真实模式：`udpin:0.0.0.0:1120` 监听飞控发来的 MAVLink（与 QGC 同款配置）；
- 演示模式（--demo）：本地合成遥测，便于无飞机时开发/自测。

安全约束 C1：本模块 **不发送** 任何解锁/起降/模式切换指令。
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Optional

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

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._stop = False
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
        home_lat, home_lon = 30.5728, 104.0668
        t0 = time.time()
        log.info("MAVLink 演示模式启动（合成遥测）")
        emitted = False
        while not self._stop:
            t = time.time() - t0
            angle = 2 * math.pi * (t / 60.0)  # 60s 一圈
            radius = 30.0
            lat, lon = geo.offset_latlon(home_lat, home_lon,
                                         north_m=radius * math.sin(angle),
                                         east_m=radius * math.cos(angle))
            self._state.update({
                "connected": True, "lat": lat, "lon": lon,
                "alt_rel": 5.0 + 0.5 * math.sin(t / 5.0), "alt_msl": 505.0,
                "groundspeed": 2.0, "roll": 0.0, "pitch": 0.0,
                "yaw": (math.degrees(angle) + 90.0) % 360.0,
                "battery_voltage": max(21.0, 25.2 - t * 0.01),
                "battery_pct": max(0, int(100 - t * 0.1)),
                "satellites": 12, "fix_type": 3, "mode": "AUTO.MISSION", "armed": t > 2.0,
            })
            now = time.time()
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
