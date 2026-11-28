"""主窗口：视频 + 状态 + 告警。"""
from __future__ import annotations

import logging
from typing import Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAction,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.config import Config
from app.core.service import FlightService
from app.ui.mission_ui import MissionPanel
from app.ui.panels import StatusPanel
from app.ui.tile_map import MapView
from app.ui.video_view import VideoView

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, service: FlightService, cfg: Config) -> None:
        super().__init__()
        self.service = service
        self.cfg = cfg
        self.setWindowTitle(f"SU17U-GCS  {'[演示模式]' if cfg.demo else ''}")
        self.resize(1360, 820)

        self._build_ui()
        self._build_toolbar()

        service.frameReady.connect(self.video.set_frame)
        service.telemetryUpdated.connect(self._on_telemetry)
        service.alertRaised.connect(self.status_panel.add_alert)
        service.videoStatusChanged.connect(self._on_video_status)
        service.linkChanged.connect(self._on_link)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh_statusbar)
        self._timer.start()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.video = VideoView()
        self.status_panel = StatusPanel()
        self.map_view = MapView(self.cfg)
        self.mission_panel = MissionPanel(self.service, self.cfg)

        left = QSplitter(Qt.Vertical)
        left.addWidget(self.video)
        left.addWidget(self.map_view)
        left.setSizes([520, 300])

        central = QSplitter(Qt.Horizontal)
        central.addWidget(left)
        central.addWidget(self.status_panel)
        central.setSizes([1000, 360])

        wrapper = QWidget()
        lay = QVBoxLayout(wrapper)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(central, 1)
        lay.addWidget(self.mission_panel)
        self.setCentralWidget(wrapper)

        self.map_view.targetClicked.connect(self.mission_panel.set_target)

        self.status_label = QLabel("初始化…")
        self.status_label.setFont(QFont("Consolas", 9))
        self.statusBar().addPermanentWidget(self.status_label)

    def _build_toolbar(self) -> None:
        tb = QToolBar("主操作")
        tb.setMovable(False)
        self.addToolBar(tb)

        self.act_snapshot = QAction("截图", self)
        self.act_snapshot.triggered.connect(self._on_snapshot)
        tb.addAction(self.act_snapshot)

        self.act_record = QAction("开始录制", self)
        self.act_record.setCheckable(True)
        self.act_record.triggered.connect(self._on_record)
        tb.addAction(self.act_record)

        self.act_osd = QAction("OSD", self)
        self.act_osd.setCheckable(True)
        self.act_osd.setChecked(True)
        self.act_osd.triggered.connect(self._on_osd)
        tb.addAction(self.act_osd)

        tb.addSeparator()
        self.act_mission = QAction("设点飞行", self)
        self.act_mission.triggered.connect(lambda: self.mission_panel.lat.setFocus())
        tb.addAction(self.act_mission)

    # ------------------------------------------------------------------
    def _on_snapshot(self) -> None:
        path = self.service.save_snapshot()
        if path is None:
            QMessageBox.warning(self, "截图失败", "当前没有可用视频帧。")
            return
        self.statusBar().showMessage(f"截图已保存：{path}", 5000)

    def _on_record(self, checked: bool) -> None:
        try:
            res = self.service.set_recording(checked)
        except Exception as exc:  # noqa: BLE001
            log.exception("录制操作失败")
            QMessageBox.critical(self, "录制失败", str(exc))
            self.act_record.setChecked(False)
            return
        self.act_record.setText("停止录制" if checked else "开始录制")
        self.statusBar().showMessage(f"录制：{res.get('path') or '--'}", 5000)

    def _on_osd(self, checked: bool) -> None:
        self.video.osd_enabled = checked

    # ------------------------------------------------------------------
    def _on_telemetry(self, snap: dict) -> None:
        self.status_panel.update_state(snap)
        t = snap.get("telemetry", {})
        self.video.set_telemetry(t)
        home = snap.get("home") or {}
        hlat, hlon = home.get("lat"), home.get("lon")
        home_pt = (hlat, hlon) if hlat is not None and hlon is not None else None
        plane = (t.get("lat"), t.get("lon")) if t.get("lat") is not None else None
        tgt = (snap.get("mission") or {}).get("target") or {}
        target = (tgt.get("lat"), tgt.get("lon")) if tgt.get("lat") is not None else None
        self.map_view.update_context(home_pt, plane, float(t.get("yaw") or 0.0), target)

    def _on_video_status(self, status: dict) -> None:
        state = status.get("state")
        if state == "playing":
            self.statusBar().showMessage(f"视频流已恢复 {status.get('width')}x{status.get('height')}", 3000)

    def _on_link(self, connected: bool) -> None:
        self.statusBar().showMessage("链路已连接" if connected else "链路断开", 4000)

    def _refresh_statusbar(self) -> None:
        snap = self.service.snapshot()
        v = snap["video"]
        self.status_label.setText(
            f"API {snap['api']}   视频 {v['state']} {v['fps']:.0f}fps 帧 {v['frames']}   "
            f"会话 {snap['session_dir']}"
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            self.service.stop()
        except Exception:  # noqa: BLE001
            log.exception("停止服务失败")
        super().closeEvent(event)

