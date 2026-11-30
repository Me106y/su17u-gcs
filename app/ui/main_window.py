"""主窗口：视频 + 状态 + 告警。"""
from __future__ import annotations

import logging
from typing import Optional

from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QFont
from PyQt5.QtWidgets import (
    QAction,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.config import Config
from app.core.service import LINK_MODES, FlightService
from app.ui.gps_ui import GpsConfigDialog
from app.ui.video_source_ui import VideoSourceDialog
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
        self.setWindowTitle("SU17U-GCS")
        self.resize(1360, 820)

        self._build_ui()
        self._build_toolbar()

        service.frameReady.connect(self.video.set_frame)
        service.telemetryUpdated.connect(self._on_telemetry)
        service.alertRaised.connect(self.status_panel.add_alert)
        service.videoStatusChanged.connect(self._on_video_status)
        service.linkChanged.connect(self._on_link)
        service.scriptsChanged.connect(lambda _s: self._update_script_action())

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

        self.act_video_source = QAction("视频源…", self)
        self.act_video_source.triggered.connect(self._on_video_source)
        tb.addAction(self.act_video_source)

        tb.addSeparator()
        self.act_mission = QAction("设点飞行", self)
        self.act_mission.triggered.connect(lambda: self.mission_panel.lat.setFocus())
        tb.addAction(self.act_mission)

        tb.addSeparator()
        tb.addWidget(QLabel(" 链路: "))
        self.combo_link = QComboBox()
        for mode, name in LINK_MODES.items():
            self.combo_link.addItem(name, mode)
        idx = self.combo_link.findData(self.service.link_mode)
        if idx >= 0:
            self.combo_link.setCurrentIndex(idx)
        self.combo_link.currentIndexChanged.connect(self._on_link_mode_changed)
        tb.addWidget(self.combo_link)

        tb.addWidget(QLabel(" 定位源: "))
        self.combo_loc = QComboBox()
        for loc_name in ("GPS", "MID360", "BSA_SLAM", "MOCAP", "T265", "RTK", "UWB", "VINS"):
            self.combo_loc.addItem(loc_name, loc_name)
        tb.addWidget(self.combo_loc)
        self.act_loc = QAction("切换定位源", self)
        self.act_loc.triggered.connect(self._on_switch_location)
        tb.addAction(self.act_loc)

        self.act_docs = QAction("API 文档", self)
        self.act_docs.triggered.connect(self._open_swagger)
        tb.addAction(self.act_docs)

        self.act_hover = QAction("悬停", self)
        self.act_hover.triggered.connect(self._on_hover)
        tb.addAction(self.act_hover)

        self.act_land = QAction("降落", self)
        self.act_land.triggered.connect(self._on_land)
        tb.addAction(self.act_land)

        self.act_gimbal = QAction("云台锁定", self)
        self.act_gimbal.triggered.connect(self._on_gimbal_hold)
        tb.addAction(self.act_gimbal)

        self.act_gps = QAction("GPS 配置…", self)
        self.act_gps.triggered.connect(self._on_gps_config)
        tb.addAction(self.act_gps)

        self.act_scripts = QAction("功能脚本", self)
        self.act_scripts.triggered.connect(self._on_scripts)
        tb.addAction(self.act_scripts)
        self._update_script_action()

    # ------------------------------------------------------------------
    # 链路模式 / 功能脚本（P3）
    # ------------------------------------------------------------------
    def _update_script_action(self) -> None:
        enabled = self.service.link_mode == "prometheus"
        self.act_scripts.setEnabled(enabled)
        self.act_loc.setEnabled(enabled)
        self.combo_loc.setEnabled(enabled)
        self.act_scripts.setText(f"功能脚本({len(self.service.prom_scripts)})" if enabled else "功能脚本（官方模式）")

    def _on_link_mode_changed(self, _index: int) -> None:
        mode = self.combo_link.currentData()
        if mode == self.service.link_mode:
            return
        text = ("切换到 Prometheus 官方协议：\n"
                "· 需要监听 TCP 55556（机载心跳），否则机载约 5 秒后会自动降落；\n"
                "· 与官方地面站互斥，不能同时连接；\n"
                "· 会断开当前 MAVLink 链路。\n\n确认切换？")
        if QMessageBox.question(self, "切换链路", text) != QMessageBox.Yes:
            idx = self.combo_link.findData(self.service.link_mode)
            self.combo_link.blockSignals(True)
            self.combo_link.setCurrentIndex(idx)
            self.combo_link.blockSignals(False)
            return
        res = self.service.switch_link_mode(mode)
        if not res.get("ok"):
            QMessageBox.critical(self, "切换失败", "；".join(res.get("reasons", [])))
            idx = self.combo_link.findData(self.service.link_mode)
            self.combo_link.setCurrentIndex(idx)
        self._update_script_action()

    def _flight_cmd_confirm(self, action: str) -> None:
        from app.core.flight_cmd import RC_GUIDE, describe

        if action == "land":
            text = ("确认发送【自动降落】？\n\n"
                    "· 确认飞机下方无人、场地安全；\n"
                    "· 如定位异常请立即把遥控器 SWB 拨回最上方改手动降落，"
                    "必要时 SWC 下拨紧急停桨。\n\n" + RC_GUIDE)
        else:
            text = ("确认发送【当前点悬停】？\n\n" + RC_GUIDE)
        if QMessageBox.question(self, describe(action), text) != QMessageBox.Yes:
            return
        res = self.service.flight_command(action)
        if res.get("ok"):
            self.statusBar().showMessage(f"已发送{res.get('name')}指令", 8000)
        else:
            QMessageBox.warning(self, describe(action) + " 被拒绝", res.get("reason", ""))

    def _on_hover(self) -> None:
        self._flight_cmd_confirm("hover")

    def _on_land(self) -> None:
        self._flight_cmd_confirm("land")

    def _on_gimbal_hold(self) -> None:
        if QMessageBox.question(
                self, "云台锁定",
                "发送云台「回中 + 锁定水平」命令，让镜头停止移动？\n"
                "（仅在官方协议模式下有效）") != QMessageBox.Yes:
            return
        res = self.service.gimbal_hold(0.0)
        if res.get("ok"):
            self.statusBar().showMessage("已发送云台锁定命令（回中 + 水平）", 8000)
        else:
            QMessageBox.warning(self, "云台锁定", res.get("reason", "发送失败"))

    def _open_swagger(self) -> None:
        cfg = self.service.cfg
        url = f"http://{cfg.api_host}:{cfg.api_port}/docs"
        QDesktopServices.openUrl(QUrl(url))
        self.statusBar().showMessage(f"已打开 Swagger UI: {url}", 8000)

    def _on_video_source(self) -> None:
        dlg = VideoSourceDialog(self.service, self)
        dlg.exec_()

    def _on_gps_config(self) -> None:
        dlg = GpsConfigDialog(self.service, self)
        dlg.exec_()

    def _on_switch_location(self) -> None:
        name = self.combo_loc.currentData()
        cur = self._current_location_name()
        if name == cur:
            QMessageBox.information(self, "定位源", f"当前已是 {cur}，无需切换。")
            return
        text = (f"即将把机载定位源从 {cur or '未知'} 切换为 {name}。\n\n"
                "注意：\n"
                "· 必须在**飞机落地、未解锁**时操作；切换后位置可能跳变；\n"
                "· 切换后请确认定位数据正常再起飞；\n"
                "· GPS 需室外有星（室内 0 星属正常）；PX4 EKF2/GPS 参数仍需官方 GCS 配置。\n\n确认切换？")
        if QMessageBox.question(self, "切换定位源", text) != QMessageBox.Yes:
            return
        res = self.service.switch_location_source(name)
        if res.get("ok"):
            self.statusBar().showMessage(f"已请求切换定位源: {res.get('name')}（id={res.get('id')}）", 8000)
        else:
            QMessageBox.warning(self, "切换失败", res.get("reason", ""))

    def _current_location_name(self) -> Optional[str]:
        snap = self.service.snapshot()
        loc = (snap.get("prometheus") or {}).get("location") or {}
        if loc.get("name"):
            return str(loc["name"])
        return snap["telemetry"].get("location_source")

    def _on_scripts(self) -> None:
        scripts = self.service.prom_scripts
        if not scripts:
            QMessageBox.information(self, "功能脚本",
                                    "尚未从机载收到功能脚本列表。\n"
                                    "需在 Prometheus 协议模式下连接机载后自动获取。")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("机载功能脚本（等同官方地面站按钮）")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("双击执行；脚本在机载上以 system() 执行，请确认命令无误。"))
        lst = QListWidget()
        for s in scripts:
            lst.addItem(f"{s.get('name')}   →   {s.get('cmd')}")
        lst.setMinimumSize(620, 260)
        lay.addWidget(lst)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)

        def run_selected() -> None:
            row = lst.currentRow()
            if row < 0:
                return
            s = scripts[row]
            cmd = s.get("cmd") or ""
            if QMessageBox.question(dlg, "执行脚本", f"确认在机载执行：\n\n{cmd}") != QMessageBox.Yes:
                return
            res = self.service.send_script(cmd)
            if res.get("ok"):
                QMessageBox.information(dlg, "已提交", "脚本已提交，结果查看机载消息反馈。")
            else:
                QMessageBox.warning(dlg, "失败", res.get("reason", ""))

        lst.itemDoubleClicked.connect(lambda _item: run_selected())
        if dlg.exec_() == QDialog.Accepted:
            run_selected()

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

    def _sync_location_combo(self) -> None:
        cur = self._current_location_name()
        if cur:
            idx = self.combo_loc.findData(cur)
            if idx >= 0 and idx != self.combo_loc.currentIndex():
                self.combo_loc.blockSignals(True)
                self.combo_loc.setCurrentIndex(idx)
                self.combo_loc.blockSignals(False)

    def _refresh_statusbar(self) -> None:
        self._sync_location_combo()
        snap = self.service.snapshot()
        v = snap["video"]
        link = (snap.get("link") or {}).get("name", self.service.link_mode)
        src = snap.get("video_source") or self.service.cfg.rtsp_url
        if len(src) > 52:
            src = src[:49] + "..."
        self.status_label.setText(
            f"API {snap['api']}   链路 {link}   视频源 {src}   "
            f"视频 {v['state']} {v['fps']:.0f}fps 帧 {v['frames']}"
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            self.service.stop()
        except Exception:  # noqa: BLE001
            log.exception("停止服务失败")
        super().closeEvent(event)

