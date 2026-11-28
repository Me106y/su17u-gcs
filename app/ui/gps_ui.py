"""GPS 配置对话框（PX4 参数 + 重启飞控）。"""
from __future__ import annotations

import logging

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from app.core.service import FlightService

log = logging.getLogger(__name__)


class GpsConfigDialog(QDialog):
    def __init__(self, service: FlightService, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.setWindowTitle("GPS 配置（PX4 参数）")
        self.resize(680, 460)

        lay = QVBoxLayout(self)
        tip = QLabel(
            "用途：当前机载 GPS 驱动未启用（GPS_1_CONFIG=0），定位源只有 MID360/视觉，\n"
            "所以经纬度是「固定原点 + 局部里程计」的推算值。\n\n"
            "启用 GPS 会修改 PX4 参数并【重启飞控】（约 20~30 秒）：\n"
            "  · GPS_1_CONFIG = 1（启用 GPS1）\n"
            "  · EKF2_AID_MASK = 1（使用 GPS）\n"
            "  · EKF2_HGT_MODE = 2（高度源 GPS）\n\n"
            "重启后请到室外等星数 ≥10、fix=3D，再在工具栏把「定位源」切到 GPS。\n"
            "若 GPS 未接线/未装天线，启用后仍不会有卫星——那是硬件问题。"
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        lay.addWidget(self.log_view, 1)

        btns = QHBoxLayout()
        self.btn_gps = QPushButton("启用 GPS（重启飞控）")
        self.btn_gps.clicked.connect(lambda: self._start("gps"))
        self.btn_vision = QPushButton("还原视觉/雷达定位（重启飞控）")
        self.btn_vision.clicked.connect(lambda: self._start("vision"))
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        btns.addWidget(self.btn_gps)
        btns.addWidget(self.btn_vision)
        btns.addStretch(1)
        btns.addWidget(self.btn_close)
        lay.addLayout(btns)

        service.gpsProgress.connect(self._on_progress)
        service.gpsFinished.connect(self._on_finished)
        self._append("提示：操作前请确认飞机落地、未解锁、周围无人。")

    # ------------------------------------------------------------------
    def _append(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _set_busy(self, busy: bool) -> None:
        self.btn_gps.setEnabled(not busy)
        self.btn_vision.setEnabled(not busy)

    def _start(self, target: str) -> None:
        text = ("将修改 PX4 参数并重启飞控，确认执行？\n\n"
                "重启期间飞控离线属于正常现象，请勿断电。")
        if QMessageBox.question(self, "确认", text) != QMessageBox.Yes:
            return
        res = self.service.set_gps_mode(target)
        if not res.get("ok"):
            QMessageBox.warning(self, "无法开始", res.get("reason", ""))
            return
        self._set_busy(True)
        self._append(f"--- 开始 {'启用 GPS' if target == 'gps' else '还原视觉定位'} ---")

    def _on_progress(self, level: str, message: str) -> None:
        self._append(f"[{level}] {message}")

    def _on_finished(self, result: dict) -> None:
        self._set_busy(False)
        gps = result.get("gps") or {}
        self._append(f"--- 结束: ok={result.get('ok')} gps={gps} ---")
        if result.get("error"):
            self._append(f"错误: {result['error']}")
