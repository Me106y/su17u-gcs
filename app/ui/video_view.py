"""视频显示控件：等比缩放 + OSD 叠加。"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from PyQt5.QtCore import Qt, QRect
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget


class VideoView(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._img: Optional[QImage] = None
        self._telemetry: Dict[str, Any] = {}
        self.osd_enabled = True
        self.setMinimumSize(640, 360)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background:#111;")

    def set_frame(self, image: QImage) -> None:
        self._img = image
        self.update()

    def set_telemetry(self, telemetry: Dict[str, Any]) -> None:
        self._telemetry = telemetry or {}
        # 不主动 update，避免 20Hz 重绘；由视频帧驱动

    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111111"))
        if self._img is None:
            painter.setPen(QColor("#888888"))
            painter.setFont(QFont("Microsoft YaHei", 12))
            painter.drawText(self.rect(), Qt.AlignCenter, "无视频信号\n（检查 RTSP 链路 / 吊舱电源）")
            painter.end()
            return

        target = self._fit_rect(self._img.width(), self._img.height())
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawImage(target, self._img)
        if self.osd_enabled:
            self._draw_osd(painter, target)
        painter.end()

    def _fit_rect(self, iw: int, ih: int) -> QRect:
        w, h = self.width(), self.height()
        if iw <= 0 or ih <= 0:
            return QRect(0, 0, w, h)
        scale = min(w / iw, h / ih)
        nw, nh = int(iw * scale), int(ih * scale)
        return QRect((w - nw) // 2, (h - nh) // 2, nw, nh)

    def _draw_osd(self, painter: QPainter, area: QRect) -> None:
        t = self._telemetry
        if not t:
            return
        lines = []
        lat, lon = t.get("lat"), t.get("lon")
        if lat is not None and lon is not None:
            lines.append(f"GPS {lat:.6f}, {lon:.6f}")
        else:
            lines.append("GPS --")
        lines.append(f"ALT {self._fmt(t.get('alt_rel'), 'm')}   SPD {self._fmt(t.get('groundspeed'), 'm/s')}")
        pct = t.get("battery_pct", -1)
        volt = t.get("battery_voltage", 0) or 0
        lines.append(f"BAT {pct}%  {volt:.1f}V")
        lines.append(f"SAT {t.get('satellites', 0)}   MODE {t.get('mode', '--')}")
        try:
            gps_ready = int(t.get("fix_type") or 0) >= 3 and int(t.get("satellites") or 0) >= 6
        except (TypeError, ValueError):
            gps_ready = False
        if not gps_ready:
            src = t.get("location_source") or "--"
            if src in ("GPS", "RTK"):
                lines.append(f"GPS 定位源已选（{src}），但无卫星/无 fix，经纬度不可用")
            else:
                lines.append(f"GPS 未定位（定位源 {src}，经纬度为推算值）")
        ts = t.get("ts") or 0
        if ts and time.time() - ts > 2.0:
            lines.append("LINK LOST")

        painter.setFont(QFont("Consolas", 11, QFont.Bold))
        pad = 8
        line_h = 20
        box_w = max(len(s) for s in lines) * 9 + pad * 2
        box_h = line_h * len(lines) + pad * 2
        x, y = area.left() + 12, area.top() + 12
        painter.fillRect(QRect(x, y, box_w, box_h), QColor(0, 0, 0, 140))
        painter.setPen(QPen(QColor(120, 255, 120)))
        for i, s in enumerate(lines):
            painter.drawText(x + pad, y + pad + line_h * (i + 1) - 5, s)

    @staticmethod
    def _fmt(v, unit: str) -> str:
        if v is None:
            return f"-- {unit}"
        return f"{float(v):.1f}{unit}"
