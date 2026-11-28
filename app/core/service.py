"""FlightService：唯一事实源 + 告警 + 日志 + 录制，供 UI 与 HTTP 服务共用。"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from app.config import Config
from app.core.flight_log import FlightLog
from app.core.state import FlightState, Telemetry
from app.link.mavlink_client import MavlinkWorker
from app.service.hub import Hub
from app.video.pipeline import VideoWorker
from app.video.recorder import Recorder

log = logging.getLogger(__name__)

_TELEM_FIELDS = {"ts", "connected", "lat", "lon", "alt_rel", "alt_msl", "groundspeed",
                 "roll", "pitch", "yaw", "battery_voltage", "battery_pct", "satellites",
                 "fix_type", "mode", "armed", "source"}


class FlightService(QObject):
    telemetryUpdated = pyqtSignal(dict)
    frameReady = pyqtSignal(object)       # QImage
    alertRaised = pyqtSignal(str, str)    # level, message
    linkChanged = pyqtSignal(bool)
    videoStatusChanged = pyqtSignal(dict)

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        cfg.ensure_dirs()
        self.state = FlightState()
        session_dir = cfg.flights_path / time.strftime("%Y%m%d_%H%M%S")
        self.session_dir = session_dir
        self.state.session_dir = str(session_dir)
        self.flight_log = FlightLog(session_dir)
        self.hub = Hub()

        self.video = VideoWorker(cfg)
        self.mav = MavlinkWorker(cfg)
        self.recorder = Recorder(cfg, session_dir)

        self._last_image = None
        self._last_publish = 0.0
        self._alert_ts: Dict[str, float] = {}
        self._was_linked = False
        self._video_err_reported = False

        self.video.frameReady.connect(self._on_frame)
        self.video.statusChanged.connect(self._on_video_status)
        self.mav.telemetry.connect(self._on_telemetry)
        self.mav.linkChanged.connect(self._on_link)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._check_alerts)
        self._stopped = False

    # ------------------------------------------------------------------
    def start(self) -> None:
        log.info("会话目录: %s", self.session_dir)
        self.flight_log.event("session_start", demo=self.cfg.demo,
                              api=f"{self.cfg.api_host}:{self.cfg.api_port}")
        self.video.start()
        self.mav.start()
        self._timer.start()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._timer.stop()
        self.video.stop()
        self.video.wait(4000)
        self.mav.stop()
        self.mav.wait(3000)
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
        if t["connected"] and age is not None and age > self.cfg.link_timeout_s:
            self._alert("critical", f"链路中断 {age:.1f}s")
        dist = snap["distance_from_home_m"]
        if dist is not None and dist > self.cfg.max_distance_m:
            self._alert("critical", f"距起飞点 {dist:.0f}m，超过 {self.cfg.max_distance_m:.0f}m 限制")
        if t["battery_pct"] is not None and 0 <= t["battery_pct"] < self.cfg.low_battery_pct:
            self._alert("critical", f"电量低：{t['battery_pct']}%")

    # ------------------------------------------------------------------
    # 对外动作（UI / API 共用）
    # ------------------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        snap = self.state.snapshot()
        snap["api"] = f"http://{self.cfg.api_host}:{self.cfg.api_port}"
        snap["recording"] = self.recorder.recording
        return snap

    def set_recording(self, on: bool) -> Dict[str, Any]:
        if on:
            if self.recorder.recording:
                return {"recording": True, "path": str(self.recorder.path)}
            path = self.recorder.start()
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
