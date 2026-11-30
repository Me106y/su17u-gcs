"""视频源设置对话框：查看/修改 RTSP 地址，可先 ffprobe 测试。"""
from __future__ import annotations

import subprocess
import sys

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from app.core.service import FlightService


class VideoSourceDialog(QDialog):
    def __init__(self, service: FlightService, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.setWindowTitle("视频源设置（RTSP）")
        self.resize(720, 300)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("当前视频流地址（RTSP）："))
        self.edit = QLineEdit(service.cfg.rtsp_url)
        self.edit.setFont(QFont("Consolas", 10))
        lay.addWidget(self.edit)

        btns = QHBoxLayout()
        self.btn_test = QPushButton("测试（ffprobe）")
        self.btn_test.clicked.connect(self._test)
        self.btn_apply = QPushButton("应用并重连")
        self.btn_apply.clicked.connect(self._apply)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        btns.addWidget(self.btn_test)
        btns.addWidget(self.btn_apply)
        btns.addStretch(1)
        btns.addWidget(self.btn_close)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("Consolas", 9))
        lay.addLayout(btns)
        lay.addWidget(self.log, 1)

    # ------------------------------------------------------------------
    def _test(self) -> None:
        url = self.edit.text().strip()
        if not url.lower().startswith("rtsp://"):
            self.log.appendPlainText("地址必须以 rtsp:// 开头")
            return
        self.log.appendPlainText(f"ffprobe {url} ...")
        cmd = ["ffprobe", "-v", "error", "-rtsp_transport", "tcp",
               "-show_entries", "stream=codec_name,width,height,avg_frame_rate",
               "-of", "default=nw=1", url]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=12,
                             creationflags=(subprocess.CREATE_NO_WINDOW
                                           if sys.platform == "win32" else 0))
            if out.returncode == 0:
                self.log.appendPlainText("  OK:\n" + out.stdout.strip())
            else:
                self.log.appendPlainText("  失败: " + (out.stderr or "").strip()[:500])
        except subprocess.TimeoutExpired:
            self.log.appendPlainText("  失败: 探测超时（流不可达）")
        except FileNotFoundError:
            self.log.appendPlainText("  失败: 未找到 ffprobe（请确认 ffmpeg 在 PATH）")

    def _apply(self) -> None:
        url = self.edit.text().strip()
        res = self.service.set_rtsp_url(url)
        if res.get("ok"):
            msg = "地址未变化" if res.get("unchanged") else "已应用，正在重连视频流"
            self.log.appendPlainText(msg + f": {res.get('url')}")
            QMessageBox.information(self, "视频源", msg)
        else:
            QMessageBox.warning(self, "视频源", res.get("reason", "设置失败"))
