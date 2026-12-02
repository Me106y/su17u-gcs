"""FlightService：唯一事实源 + 告警 + 日志 + 录制，供 UI 与 HTTP 服务共用。"""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import threading

from app.config import Config
from app.core.flight_log import FlightLog
from app.core.mission import (MissionTarget, build_mission_items, distance_to_target, estimate_eta_s,
                               validate_target)
from app.core.state import FlightState, Telemetry
from app.link.mavlink_client import MavlinkWorker
from app.link.prom_client import PromClient
from app.link.px4_link import GpsEnabler
from app.link.rc_monitor import RcMonitor
from app.service.hub import Hub
from app.video.pipeline import VideoWorker
from app.video.recorder import Recorder

log = logging.getLogger(__name__)

LINK_MODES = {"mavlink": "MAVLink（标准）", "prometheus": "Prometheus（官方协议）"}

_TEXT_LEVELS = {0: "info", 1: "warn", 2: "critical", 3: "critical"}

_TELEM_FIELDS = {"ts", "connected", "lat", "lon", "alt_rel", "alt_msl", "groundspeed",
                 "roll", "pitch", "yaw", "battery_voltage", "battery_pct", "satellites",
                 "fix_type", "mode", "armed", "source", "location_source", "odom_valid"}


class FlightService(QObject):
    telemetryUpdated = pyqtSignal(dict)
    frameReady = pyqtSignal(object)       # QImage
    alertRaised = pyqtSignal(str, str)    # level, message
    linkChanged = pyqtSignal(bool)
    videoStatusChanged = pyqtSignal(dict)
    missionChanged = pyqtSignal(dict)
    checklistChanged = pyqtSignal(bool)
    scriptsChanged = pyqtSignal(list)
    gpsProgress = pyqtSignal(str, str)   # level, message
    gpsFinished = pyqtSignal(dict)

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        cfg.ensure_dirs()
        self.state = FlightState()
        self.checklist_ok = False
        self.mission: Dict[str, Any] = {"status": "idle", "target": None, "distance": None,
                                        "message": "", "task_id": 0}
        session_dir = cfg.flights_path / time.strftime("%Y%m%d_%H%M%S")
        self.session_dir = session_dir
        self.state.session_dir = str(session_dir)
        self.flight_log = FlightLog(session_dir)
        self.hub = Hub()

        self.video = VideoWorker(cfg)
        self.recorder = Recorder(cfg, session_dir)

        self.link_mode: str = cfg.link_mode if cfg.link_mode in LINK_MODES else "mavlink"
        self.link: Any = None
        self.prom: Optional[PromClient] = None
        self.prom_control: Dict[str, Any] = {}
        self.prom_text: list = []
        self.prom_heartbeat: Dict[str, Any] = {}
        self.prom_scripts: list = []
        self.prom_params: Dict[str, Any] = {}
        self.prom_location: Dict[str, Any] = {}
        self.prom_gimbal: Dict[str, Any] = {}
        self._create_link()

        self._last_image = None
        self._last_publish = 0.0
        self._alert_ts: Dict[str, float] = {}
        self._was_linked = False
        self._video_err_reported = False

        self.video.frameReady.connect(self._on_frame)
        self.video.statusChanged.connect(self._on_video_status)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._check_alerts)
        self._stopped = False
        self._gps_job: Optional[GpsEnabler] = None
        self.gps_last: Dict[str, Any] = {}
        self.rc_state: Dict[str, Any] = {}
        self._prom_hb_ts: float = 0.0
        self.rc_monitor: Optional[RcMonitor] = None

    # ------------------------------------------------------------------
    # GPS 启用（PX4 参数 + 重启飞控）
    # ------------------------------------------------------------------
    def set_gps_mode(self, target: str = "gps", with_flow: bool = False) -> Dict[str, Any]:
        """target: gps（启用 GPS）/ vision（还原视觉雷达定位）。会重启飞控。"""
        if target not in ("gps", "vision"):
            return {"ok": False, "reason": f"未知模式: {target}"}
        if self._gps_job is not None and self._gps_job.isRunning():
            return {"ok": False, "reason": "GPS 配置任务正在进行中"}
        self.flight_log.event("gps_mode_start", target=target)
        job = GpsEnabler(self.cfg, target, with_flow)
        job.progress.connect(self._on_gps_progress)
        job.finishedWith.connect(self._on_gps_finished)
        self._gps_job = job
        job.start()
        return {"ok": True, "started": True, "target": target}

    def _on_gps_progress(self, level: str, message: str) -> None:
        self.gpsProgress.emit(level, message)
        self._alert(level if level in ("info", "warn", "critical") else "info",
                    f"GPS 配置：{message}", dedupe_s=0)

    def _on_gps_finished(self, result: Dict[str, Any]) -> None:
        self.gps_last = dict(result)
        self.flight_log.event("gps_mode_done", **{k: result.get(k) for k in ("ok", "target", "error")})
        self.gpsFinished.emit(dict(result))
        if result.get("ok"):
            gps = result.get("gps") or {}
            self._alert("info", f"GPS 配置完成：{gps}", dedupe_s=0)
        else:
            self._alert("critical", f"GPS 配置失败：{result.get('error')}", dedupe_s=0)

    # ------------------------------------------------------------------
    # 链路：标准 MAVLink / 官方 Prometheus 协议
    # ------------------------------------------------------------------
    def _create_link(self) -> None:
        if self.link_mode == "prometheus":
            worker = PromClient(self.cfg)
            worker.textInfo.connect(self._on_text_info)
            worker.controlState.connect(self._on_control_state)
            worker.scriptsUpdated.connect(self._on_scripts)
            worker.heartbeatInfo.connect(self._on_heartbeat)
            worker.paramsUpdated.connect(self._on_params)
            worker.locationSource.connect(self._on_location_source)
            worker.gimbalState.connect(self._on_gimbal_state)
            self.prom = worker
        else:
            worker = MavlinkWorker(self.cfg)
            self.prom = None
        worker.telemetry.connect(self._on_telemetry)
        worker.linkChanged.connect(self._on_link)
        worker.missionEvent.connect(self._on_mission_event)
        self.link = worker

    def switch_link_mode(self, mode: str) -> Dict[str, Any]:
        """运行时切换链路（会断开当前链路并重建）。安全：切换期间不发送任何指令。"""
        if mode not in LINK_MODES:
            return {"ok": False, "reasons": [f"未知链路模式: {mode}"]}
        if mode == self.link_mode:
            return {"ok": True, "mode": mode}
        self.flight_log.event("switch_link_mode", frm=self.link_mode, to=mode)
        try:
            if self.link is not None:
                self.link.stop()
                self.link.wait(3000)
        except Exception:  # noqa: BLE001
            log.exception("停止旧链路失败")
        self.link_mode = mode
        self.cfg.link_mode = mode
        # 重置实时状态，避免上一个链路的旧数据残留
        self.state.telemetry = Telemetry()
        self.prom_control, self.prom_scripts, self.prom_heartbeat = {}, [], {}
        self._create_link()
        if not self._stopped:
            self.link.start()
        self._alert("info", f"已切换链路: {LINK_MODES[mode]}", dedupe_s=0)
        return {"ok": True, "mode": mode}

    def link_summary(self) -> Dict[str, Any]:
        return {"mode": self.link_mode, "name": LINK_MODES.get(self.link_mode, self.link_mode)}

    # ------------------------------------------------------------------
    def _cleanup_old_flights(self) -> None:
        """按 log_keep_days 清理历史飞行目录（PRD §7 可观测性）。"""
        keep_s = max(1, int(self.cfg.log_keep_days)) * 86400
        cutoff = time.time() - keep_s
        try:
            for d in self.cfg.flights_path.iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
                    log.info("清理过期飞行目录: %s", d)
        except OSError:
            log.debug("清理旧飞行目录失败", exc_info=True)

    def _disk_free_bytes(self) -> int:
        try:
            return shutil.disk_usage(self.session_dir).free
        except OSError:
            return -1

    def _autodiscover_video(self) -> None:
        """按本机网段自动发现无人机 RTSP 地址；发现后更新配置供视频管线重连使用。"""
        try:
            from urllib.parse import urlsplit, urlunsplit

            from app.core.drone_discovery import RTSP_CANDIDATE_PORTS, discover_rtsp_host, tcp_open

            parts = urlsplit(self.cfg.rtsp_url)
            host = parts.hostname or ""
            port = parts.port or self.cfg.rtsp_port
            if host and tcp_open(host, port, timeout=0.5):
                return  # 当前地址可用，不折腾
            ports = [self.cfg.rtsp_port]
            ports += [p for p in RTSP_CANDIDATE_PORTS if p not in ports]
            found = discover_rtsp_host(self.cfg.drone_ip, ports=ports)
            if not found:
                self._alert("warn", "未自动发现无人机视频流（请检查网线/图传，或在配置中填 drone_ip）",
                            dedupe_s=0)
                return
            ip, found_port = found
            new_url = urlunsplit(("rtsp", f"{ip}:{found_port}", parts.path or "/test.sdp", "", ""))
            if new_url != self.cfg.rtsp_url:
                self.cfg.rtsp_url = new_url
                self.flight_log.event("video_autodiscover", url=new_url)
                self._alert("info", f"自动发现无人机视频源: {new_url}", dedupe_s=0)
        except Exception:  # noqa: BLE001
            log.debug("视频源自动发现失败", exc_info=True)

    def _on_rc(self, state: Dict[str, Any]) -> None:
        self.rc_state = dict(state)

    def start(self) -> None:
        log.info("会话目录: %s", self.session_dir)
        self._cleanup_old_flights()
        self.flight_log.event("session_start",
                              api=f"{self.cfg.api_host}:{self.cfg.api_port}")
        self.video.start()
        if self.link is not None:
            self.link.start()
        self.rc_monitor = RcMonitor(self.cfg)
        self.rc_monitor.rcUpdated.connect(self._on_rc)
        self.rc_monitor.start()
        self._timer.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._timer.stop()
        if self.rc_monitor is not None:
            self.rc_monitor.stop()
            self.rc_monitor.wait(2000)
            self.rc_monitor = None
        self.video.stop()
        self.video.wait(4000)
        if self.link is not None:
            self.link.stop()
            self.link.wait(3000)
        rec = self.recorder.stop()
        self.flight_log.event("session_stop", recorded=str(rec) if rec else None)
        self.flight_log.close({"alerts": self.state.alerts})
        self.state.update_video(recording=False)
        log.info("已停止")

    # ------------------------------------------------------------------
    # 槽：遥测
    # ------------------------------------------------------------------
    def _on_telemetry(self, data: Dict[str, Any]) -> None:
        t = Telemetry(**{k: v for k, v in data.items() if k in _TELEM_FIELDS})
        self.state.update_telemetry(t)
        self.flight_log.write(data)
        now = time.time()
        if now - self._last_publish >= 1.0 / max(0.1, self.cfg.ws_push_hz):
            self._last_publish = now
            self.hub.publish(self.snapshot())
        self.telemetryUpdated.emit(self.snapshot())

    def _on_link(self, connected: bool) -> None:
        self._was_linked = connected
        if not connected:
            self.state.link_lost()
        self.linkChanged.emit(connected)
        self.flight_log.event("link", connected=connected)

    # ------------------------------------------------------------------
    # 槽：视频
    # ------------------------------------------------------------------
    def _on_frame(self, image) -> None:
        self._last_image = image
        self.state.mark_frame()
        self.frameReady.emit(image)

    def _on_video_status(self, status: Dict[str, Any]) -> None:
        self.state.update_video(
            state=status.get("state", "idle"),
            width=int(status.get("width") or 0),
            height=int(status.get("height") or 0),
            fps=float(status.get("fps") or 0.0),
            frames=int(status.get("frames") or self.state.video.frames),
            error=status.get("error", ""),
            recording=self.recorder.recording,
            record_path=str(self.recorder.path) if self.recorder.path else "",
        )
        if status.get("state") == "error" and not self._video_err_reported:
            self._video_err_reported = True
            self._alert("warn", f"视频流异常：{status.get('error') or '未知'}")
        if status.get("state") == "playing":
            self._video_err_reported = False
        self.videoStatusChanged.emit(self.state.video.to_dict())

    # ------------------------------------------------------------------
    # 告警
    # ------------------------------------------------------------------
    def _alert(self, level: str, message: str, dedupe_s: float = 10.0) -> None:
        now = time.time()
        last = self._alert_ts.get(message, 0.0)
        if now - last < dedupe_s:
            return
        self._alert_ts[message] = now
        self.state.add_alert(level, message)
        self.flight_log.event("alert", level=level, message=message)
        log.warning("告警[%s] %s", level, message)
        self.alertRaised.emit(level, message)

    def _check_alerts(self) -> None:
        snap = self.state.snapshot()
        t = snap["telemetry"]
        age = snap["telemetry_age_s"]
        if self.link_mode == "mavlink" and t["connected"] and age is not None and age > self.cfg.link_timeout_s:
            self._alert("critical", f"链路中断 {age:.1f}s")
        dist = snap["distance_from_home_m"]
        if dist is not None and dist > self.cfg.max_distance_m:
            self._alert("critical", f"距起飞点 {dist:.0f}m，超过 {self.cfg.max_distance_m:.0f}m 限制")
        # GPS 未定位提示：位置来自局部定位源（VIO/雷达）推算，不能用于导航
        try:
            gps_ready = int(t.get("fix_type") or 0) >= 3 and int(t.get("satellites") or 0) >= 6
        except (TypeError, ValueError):
            gps_ready = False
        loc_src = str(t.get("location_source") or "")
        if t["connected"] and not gps_ready:
            if loc_src in ("GPS", "RTK"):
                msg = (f"GPS 定位源已选（{loc_src}），但当前无卫星/无 fix（{t.get('satellites')} 星）："
                       "经纬度不可用，请到室外等待定位或切回 MID360/视觉定位")
            else:
                msg = (f"当前无 GPS 定位（{t.get('satellites')} 星，定位源 {loc_src or '未知'}）："
                       "界面经纬度为局部定位推算值，不可用于导航/设点飞行")
            self._alert("warn", msg, dedupe_s=60.0)
        # 官方协议模式：没连上/心跳超时 → 提示检查网线/电源
        if self.link_mode == "prometheus":
            if self._prom_hb_ts > 0:
                age = time.time() - self._prom_hb_ts
                if age > 5.0:
                    self._alert("warn",
                                f"机载链路中断（{age:.0f}s 未收到心跳）："
                                "请检查网线是否插好、图传模块与飞机是否上电",
                                dedupe_s=30.0)
                else:
                    self._prom_hb_ts = time.time()
            elif not t["connected"]:
                self._alert("warn",
                            "机载链路未连接：请检查网线是否插好、图传模块与飞机是否上电",
                            dedupe_s=30.0)
        if t["battery_pct"] is not None and 0 <= t["battery_pct"] < self.cfg.low_battery_pct:
            self._alert("critical", f"电量低：{t['battery_pct']}%")
        # 录制中磁盘空间检查（PRD FR-2：空间不足告警并停止录制）
        if self.recorder.recording:
            free = self._disk_free_bytes()
            if 0 <= free < 500 * 1024 * 1024:
                self._alert("critical", f"磁盘剩余 {free / 1024 / 1024:.0f}MB，已停止录制", dedupe_s=30.0)
                self.set_recording(False)
        # 任务进行中：更新距目标距离 + 到达判定
        tgt = self.mission.get("target")
        if tgt:
            d = distance_to_target(MissionTarget(**tgt), snap)
            if d is not None:
                status = self.mission.get("status")
                if status in ("uploaded", "flying") and d <= self.cfg.arrival_radius_m:
                    self._set_mission(status="arrived", message="已抵达目标点（悬停）", distance=d)
                    self._alert("info", "已抵达目标点", dedupe_s=10.0)
                    self.flight_log.event("arrived", distance=d)
                else:
                    new_status = "flying" if status == "uploaded" else status
                    self._set_mission(status=new_status, distance=d)

    # ------------------------------------------------------------------
    # 对外动作（UI / API 共用）
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 任务（P2）
    # ------------------------------------------------------------------
    def set_checklist(self, ok: bool, items: Optional[Dict[str, bool]] = None) -> None:
        self.checklist_ok = bool(ok)
        self.flight_log.event("checklist", ok=self.checklist_ok, items=items or {})
        self.checklistChanged.emit(self.checklist_ok)

    def _set_mission(self, **kwargs: Any) -> Dict[str, Any]:
        self.mission.update(kwargs)
        snap = dict(self.mission)
        self.missionChanged.emit(snap)
        self.hub.publish(self.snapshot())
        return snap

    def upload_mission(self, target: MissionTarget) -> Dict[str, Any]:
        """校验 → 上传单航点。返回 {ok, reasons|task_id}。"""
        snap = self.state.snapshot()
        chk = validate_target(self.cfg, snap, target, self.checklist_ok)
        if not chk.ok:
            self.flight_log.event("mission_rejected", reasons=chk.reasons)
            return {"ok": False, "reasons": chk.reasons}
        items = build_mission_items(target)
        self.mission["task_id"] += 1
        self._set_mission(status="uploading", target=target.to_dict(), distance=None, message="")
        self.flight_log.event("mission_upload", task_id=self.mission["task_id"], target=target.to_dict())
        self.link.request_mission_upload(items)
        return {"ok": True, "task_id": self.mission["task_id"], "items": len(items)}

    def cancel_mission(self) -> Dict[str, Any]:
        self.link.request_mission_clear()
        msg = "已发送『当前点悬停』指令" if self.link_mode == "prometheus" else "已清除航点"
        self._set_mission(status="idle", target=None, distance=None, message=msg)
        return {"ok": True}

    def _on_mission_event(self, ev: Dict[str, Any]) -> None:
        etype = ev.get("type")
        if etype == "uploading":
            self._set_mission(status="uploading", message=f"发送中 0/{ev.get('count', 1)}")
        elif etype == "progress":
            self._set_mission(status="uploading", message=f"发送中 {ev.get('seq', 0) + 1}/{ev.get('total', 1)}")
        elif etype == "ack":
            if ev.get("ok"):
                if self.link_mode == "prometheus":
                    self._set_mission(status="uploaded", message="目标点指令已发送（LAT_LON_ALT）")
                    self._alert("info", "目标点指令已发送；需飞机处于 COMMAND_CONTROL 才会执行", dedupe_s=0)
                else:
                    self._set_mission(status="uploaded", message="航点已上传，等待飞手切任务模式")
                    self._alert("info", "航点已上传：请由飞手切换任务模式", dedupe_s=0)
            else:
                self._set_mission(status="failed", message=f"发送失败（result={ev.get('result')}）")
                self._alert("critical", f"任务指令发送失败 result={ev.get('result')}")
        elif etype == "error":
            self._set_mission(status="failed", message=ev.get("message", "发送失败"))
            self._alert("critical", f"任务失败：{ev.get('message')}")
        elif etype == "cleared":
            msg = "已发送当前点悬停" if self.link_mode == "prometheus" else "航点已清除"
            self._set_mission(status="idle", target=None, distance=None, message=msg)
        elif etype == "arrived":
            self._set_mission(status="arrived", message="已抵达目标点（悬停）")
            self._alert("info", "已抵达目标点", dedupe_s=10.0)

    # ------------------------------------------------------------------
    # 槽：Prometheus 官方协议扩展（P3）
    # ------------------------------------------------------------------
    def _on_text_info(self, info: Dict[str, Any]) -> None:
        level = _TEXT_LEVELS.get(int(info.get("level") or 0), "info")
        message = str(info.get("message") or "")
        if not message:
            return
        self.prom_text = (self.prom_text + [{"ts": time.time(), "level": level, "message": message}])[-20:]
        self.flight_log.event("prom_text", level=level, message=message)
        self._alert(level, f"机载反馈：{message}", dedupe_s=5.0)

    def _on_control_state(self, cs: Dict[str, Any]) -> None:
        self.prom_control = dict(cs)
        self.flight_log.event("prom_control_state", **cs)
        if cs.get("failsafe"):
            self._alert("critical", "机载控制状态 failsafe=True")

    def _on_scripts(self, scripts: list) -> None:
        self.prom_scripts = list(scripts)
        self.flight_log.event("prom_scripts", count=len(scripts))
        log.info("收到机载功能脚本 %d 个", len(scripts))
        self.scriptsChanged.emit(list(scripts))

    def _on_heartbeat(self, hb: Dict[str, Any]) -> None:
        self._prom_hb_ts = time.time()
        self.prom_heartbeat = dict(hb)

    def _on_gimbal_state(self, state: Dict[str, Any]) -> None:
        self.prom_gimbal = dict(state)

    def flight_command(self, action: str) -> Dict[str, Any]:
        """悬停/降落：带安全校验（必须已解锁 + COMMAND_CONTROL）。"""
        from app.core.flight_cmd import check_flight_command, describe

        reason = check_flight_command(action, self.link_mode,
                                      bool(self.state.telemetry.connected),
                                      bool(self.state.telemetry.armed),
                                      self.prom_control.get("control_state_name")
                                      or self.prom_control.get("control_state"))
        if reason and not self.state.telemetry.armed:
            swa = ((self.rc_state.get("switches") or {}).get("SWA") or {})
            if swa.get("position") == "最下":
                reason = ("SWA 已在解锁档，但飞控仍未解锁（armed=false）。"
                          "常见原因：定位数据未就绪（MID360 定位脚本未启动，EKF 无水平位置）、"
                          "SWC 紧急停桨开关在下方、或传感器检查未通过。"
                          "请先在官方地面站用功能脚本启动「SU17_MID360定位」后再解锁")
        if reason:
            self._alert("warn", f"{describe(action)}被拒绝：{reason}", dedupe_s=0)
            return {"ok": False, "reason": reason}
        self.flight_log.event("flight_command", action=action)
        if action == "hover":
            self.link.hover()
        elif action == "land":
            self.link.land()
        self._alert("warn", f"已发送【{describe(action)}】指令", dedupe_s=0)
        return {"ok": True, "action": action, "name": describe(action)}

    # ------------------------------------------------------------------
    # 一键起飞：UAVSETUP 解锁 → SET_CONTROL_MODE(COMMAND_CONTROL) → Init_Pos_Hover
    # ------------------------------------------------------------------
    def takeoff(self) -> Dict[str, Any]:
        """自动起飞到机载 Takeoff_height 并悬停（需定位有效）。"""
        from app.core.flight_cmd import check_flight_command, describe

        t = self.state.telemetry
        reason = check_flight_command(
            "takeoff", self.link_mode, bool(t.connected), bool(t.armed),
            self.prom_control.get("control_state_name") or self.prom_control.get("control_state"),
            battery_pct=t.battery_pct,
            location_source=t.location_source,
            fix_type=t.fix_type or 0,
            satellites=t.satellites or 0,
            odom_valid=t.odom_valid,
        )
        if reason:
            self._alert("warn", f"自动起飞被拒绝：{reason}", dedupe_s=0)
            return {"ok": False, "reason": reason}
        self.flight_log.event("takeoff_request", battery_pct=t.battery_pct,
                              location_source=t.location_source)
        self._alert("warn", "开始自动起飞：解锁 → 切 COMMAND_CONTROL → 起飞到设定高度", dedupe_s=0)
        th = threading.Thread(target=self._takeoff_worker, name="takeoff", daemon=True)
        th.start()
        return {"ok": True, "action": "takeoff", "name": describe("takeoff"),
                "message": "正在自动起飞"}

    def _takeoff_worker(self) -> None:
        link = self.link
        t = self.state.telemetry
        try:
            link.arm(True)
        except Exception:  # noqa: BLE001
            log.exception("发送解锁失败")
            self._alert("error", "自动起飞失败：无法发送解锁指令", dedupe_s=0)
            return
        deadline = time.time() + 8.0
        while time.time() < deadline and not self.state.telemetry.armed:
            time.sleep(0.2)
        if not self.state.telemetry.armed:
            self._alert("error",
                        "自动起飞失败：飞控未解锁（检查 SWC 是否在最上、GPS fix/卫星数、"
                        "电池电压、是否有未通过的飞行前检查）", dedupe_s=0)
            return
        self._alert("info", "已解锁，切换到 COMMAND_CONTROL…", dedupe_s=0)
        try:
            link.set_control_mode("COMMAND_CONTROL")
        except Exception:  # noqa: BLE001
            log.exception("发送控制模式失败")
        deadline = time.time() + 6.0
        while time.time() < deadline:
            name = str(self.prom_control.get("control_state_name")
                       or self.prom_control.get("control_state") or "")
            if name == "COMMAND_CONTROL":
                break
            time.sleep(0.2)
        name = str(self.prom_control.get("control_state_name")
                   or self.prom_control.get("control_state") or "")
        if name != "COMMAND_CONTROL":
            self._alert("error",
                        f"自动起飞失败：已解锁但未进入 COMMAND_CONTROL（当前 {name or '未知'}），"
                        "可继续用遥控器手动起飞，或把 SWB 拨到最下后点「起飞」重试", dedupe_s=0)
            return
        try:
            link.init_pos_hover()
        except Exception:  # noqa: BLE001
            log.exception("发送起飞指令失败")
            self._alert("error", "自动起飞失败：发送起飞指令异常", dedupe_s=0)
            return
        self.flight_log.event("takeoff_sent")
        self._alert("info", "已发送自动起飞指令（飞到设定高度后自动悬停）", dedupe_s=0)

    def hover(self) -> Dict[str, Any]:
        return self.flight_command("hover")

    def land(self) -> Dict[str, Any]:
        return self.flight_command("land")

    def gimbal_home(self) -> Dict[str, Any]:
        """云台回中。"""
        if self.link_mode != "prometheus":
            return {"ok": False, "reason": "仅 Prometheus 协议模式支持云台控制"}
        self.link.gimbal_home()
        return {"ok": True}

    def gimbal_hold(self, pitch: float = 0.0) -> Dict[str, Any]:
        """固定云台俯仰角（默认水平），镜头停止移动。"""
        if self.link_mode != "prometheus":
            return {"ok": False, "reason": "仅 Prometheus 协议模式支持云台控制"}
        self.link.gimbal_home()
        self.link.gimbal_hold(pitch)
        self.flight_log.event("gimbal_hold", pitch=pitch)
        self._alert("info", f"已发送云台锁定命令（pitch={pitch}°）", dedupe_s=0)
        return {"ok": True, "pitch": pitch}

    def _on_params(self, params: Dict[str, Any]) -> None:
        self.prom_params = dict(params)

    def _on_location_source(self, loc: Dict[str, Any]) -> None:
        self.prom_location = dict(loc)
        self.flight_log.event("location_source", **loc)
        self._alert("info", f"机载定位源 = {loc.get('name')}（id={loc.get('id')}）", dedupe_s=5.0)

    def switch_location_source(self, name_or_id: Any) -> Dict[str, Any]:
        """切换机载定位源（写 ROS 参数 /uav_control_main_1/control/location_source）。

        注意：这是官方「定位源切换」的 ROS 参数部分；PX4 EKF2/GPS 参数（AID_MASK/HGT_MODE/GPS_1_CONFIG）
        仍需由官方 GCS 或 MAVLink 配置，切换后请确认定位数据正常再飞。
        """
        from app.link import prom_protocol as proto

        if self.link_mode != "prometheus":
            return {"ok": False, "reason": "仅 Prometheus 协议模式支持定位源切换"}
        if isinstance(name_or_id, str) and name_or_id.strip().upper() in proto.LOCATION_SOURCE_IDS:
            sid = proto.LOCATION_SOURCE_IDS[name_or_id.strip().upper()]
            name = name_or_id.strip().upper()
        else:
            try:
                sid = int(name_or_id)
                name = {v: k for k, v in proto.LOCATION_SOURCE_IDS.items()}.get(sid, str(sid))
            except (TypeError, ValueError):
                return {"ok": False, "reason": f"未知定位源: {name_or_id}"}
        self.flight_log.event("switch_location_source", id=sid, name=name)
        # 1) ROS 参数：control/location_source + px4_params 预设 + enable_px4_params_load
        from app.core import location_source as loc

        writes = loc.ros_param_writes(name)
        for pname, pvalue, ptype in writes:
            self.link.set_ros_param(pname, pvalue, ptype)
        # 2) 重新搜索参数，确认机载已应用
        self.link.request_param_search("location_source")
        px4 = loc.PRESETS[name]["px4"]
        self._alert("warn",
                    f"已请求切换定位源为 {name}（id={sid}），同时写入 PX4 预设 "
                    f"{', '.join(f'{k}={v}' for k, v in px4.items())}；"
                    "机载会写入飞控（必要时自动重启飞控），请确认定位数据正常",
                    dedupe_s=0)
        return {"ok": True, "id": sid, "name": name, "px4": px4}

    def refresh_params(self) -> Dict[str, Any]:
        if self.link_mode != "prometheus":
            return {"ok": False, "reason": "仅 Prometheus 协议模式可用"}
        self.link.request_param_search("location_source")
        return {"ok": True}

    def send_script(self, cmd: str) -> Dict[str, Any]:
        """执行机载「功能脚本」（等同官方 GCS 点击功能脚本按钮）。C3：只触发既有脚本。"""
        if self.link_mode != "prometheus":
            return {"ok": False, "reason": "仅 Prometheus 协议模式支持功能脚本"}
        if not cmd:
            return {"ok": False, "reason": "脚本命令为空"}
        self.flight_log.event("prom_script", cmd=cmd)
        self.link.send_script(cmd)
        return {"ok": True, "cmd": cmd}

    # ------------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        snap = self.state.snapshot()
        snap["api"] = f"http://{self.cfg.api_host}:{self.cfg.api_port}"
        snap["recording"] = self.recorder.recording
        snap["video_source"] = self.cfg.rtsp_url
        snap["checklist_ok"] = self.checklist_ok
        snap["link"] = self.link_summary()
        snap["rc"] = self.rc_state
        snap["gps_job"] = {"running": bool(self._gps_job and self._gps_job.isRunning()),
                           "last": self.gps_last}
        if self.link_mode == "prometheus":
            snap["prometheus"] = {
                "control": self.prom_control,
                "heartbeat": self.prom_heartbeat,
                "scripts": self.prom_scripts,
                "text": self.prom_text[-5:],
                "location": self.prom_location,
                "params": {k: v for k, v in self.prom_params.items() if k != "_module"},
                "gimbal": self.prom_gimbal,
            }
        mission = dict(self.mission)
        tgt = mission.get("target")
        if tgt:
            d = distance_to_target(MissionTarget(**tgt), snap)
            mission["distance"] = d
            eta = estimate_eta_s(d, float(tgt.get("speed") or 0.0))
            mission["eta_s"] = eta
            snap["telemetry"]["distance_to_target_m"] = d
            snap["telemetry"]["eta_s"] = eta
        snap["mission"] = mission
        return snap

    def video_info(self) -> Dict[str, Any]:
        return {"url": self.cfg.rtsp_url, "state": self.state.video.state,
                "fps": self.state.video.fps, "frames": self.state.video.frames}

    def set_rtsp_url(self, url: str) -> Dict[str, Any]:
        """切换视频源并重启解码管线（不需要重启软件）。"""
        url = (url or "").strip()
        if not url.lower().startswith("rtsp://"):
            return {"ok": False, "reason": "只支持 rtsp:// 地址"}
        if url == self.cfg.rtsp_url:
            return {"ok": True, "url": url, "unchanged": True}
        self.flight_log.event("video_source", old=self.cfg.rtsp_url, new=url)
        self.cfg.rtsp_url = url
        # 重建视频管线
        self.video.stop()
        self.video.wait(3000)
        self.video = VideoWorker(self.cfg)
        self.video.frameReady.connect(self._on_frame)
        self.video.statusChanged.connect(self._on_video_status)
        self.video.start()
        self._alert("info", f"视频源已切换: {url}", dedupe_s=0)
        return {"ok": True, "url": url}

    def set_recording(self, on: bool) -> Dict[str, Any]:
        if on:
            if self.recorder.recording:
                return {"recording": True, "path": str(self.recorder.path)}
            try:
                path = self.recorder.start()
            except Exception as exc:  # noqa: BLE001
                self._alert("critical", f"无法开始录制：{exc}", dedupe_s=0)
                return {"recording": False, "error": str(exc)}
            self.flight_log.event("record_start", path=str(path))
            self.state.update_video(recording=True, record_path=str(path))
            log.info("录制开始: %s", path)
            return {"recording": True, "path": str(path)}
        path = self.recorder.stop()
        self.flight_log.event("record_stop", path=str(path) if path else None)
        self.state.update_video(recording=False)
        log.info("录制停止: %s", path)
        return {"recording": False, "path": str(path) if path else None}

    def save_snapshot(self) -> Optional[Path]:
        img = self._last_image
        if img is None:
            return None
        shots = self.session_dir / "screenshots"
        shots.mkdir(parents=True, exist_ok=True)
        path = shots / f"snap_{time.strftime('%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.png"
        if img.copy().save(str(path), "PNG"):
            self.flight_log.event("snapshot", path=str(path))
            return path
        return None
