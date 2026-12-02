"""P2 UI：小地图（无瓦片，ENU 相对视图）+ 飞行控制（起飞 / 悬停 / 降落）。"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.config import Config
from app.core import geo
from app.core.flight_cmd import position_ready
from app.core.service import FlightService


class MiniMap(QWidget):
    """免瓦片的相对位置视图：HOME 为原点，北向上，比例自适应。"""

    targetClicked = pyqtSignal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(200)
        self.setMouseTracking(True)
        self.setStyleSheet("background:#0d1117;")
        self.home: Optional[Tuple[float, float]] = None
        self.plane: Optional[Tuple[float, float]] = None
        self.yaw: float = 0.0
        self.target: Optional[Tuple[float, float]] = None
        self._scale = 1.0
        self._center = QPointF(0, 0)

    def update_context(self, home: Optional[Tuple[float, float]], plane: Optional[Tuple[float, float]],
                       yaw: float, target: Optional[Tuple[float, float]]) -> None:
        self.home, self.plane, self.yaw, self.target = home, plane, yaw, target
        self.update()

    # ------------------------------------------------------------------
    def _enu(self, lat: float, lon: float) -> Tuple[float, float]:
        assert self.home is not None
        return geo.latlon_to_enu(lat, lon, self.home[0], self.home[1])

    def _to_screen(self, east: float, north: float) -> QPointF:
        return QPointF(self._center.x() + east * self._scale, self._center.y() - north * self._scale)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#0d1117"))
        p.setPen(QPen(QColor("#1f2937"), 1))
        for i in range(1, 6):
            x = self.width() * i / 6
            y = self.height() * i / 6
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            p.drawLine(QPointF(0, y), QPointF(self.width(), y))

        if self.home is None:
            p.setPen(QColor("#6b7280"))
            p.setFont(QFont("Microsoft YaHei", 10))
            p.drawText(self.rect(), Qt.AlignCenter, "等待定位…")
            p.end()
            return

        rng = 60.0
        if self.plane:
            e, n = self._enu(*self.plane)
            rng = max(rng, math.hypot(e, n) * 1.3)
        if self.target:
            e, n = self._enu(*self.target)
            rng = max(rng, math.hypot(e, n) * 1.3)
        rng = min(rng, 2000.0)
        self._scale = min(self.width(), self.height()) * 0.42 / rng
        self._center = QPointF(self.width() / 2, self.height() / 2)

        h = self._center
        p.setPen(QPen(QColor("#22c55e"), 2))
        p.drawEllipse(h, 5, 5)
        p.setFont(QFont("Consolas", 8))
        p.drawText(QPointF(h.x() + 8, h.y() + 4), "HOME")

        if self.target:
            ts = self._to_screen(*self._enu(*self.target))
            p.setPen(QPen(QColor("#ef4444"), 2, Qt.DashLine))
            p.drawLine(h, ts)
            p.setPen(QPen(QColor("#ef4444"), 2))
            p.drawLine(QPointF(ts.x() - 5, ts.y() - 5), QPointF(ts.x() + 5, ts.y() + 5))
            p.drawLine(QPointF(ts.x() - 5, ts.y() + 5), QPointF(ts.x() + 5, ts.y() - 5))
            p.drawText(QPointF(ts.x() + 8, ts.y() - 8), "TARGET")

        if self.plane:
            ps = self._to_screen(*self._enu(*self.plane))
            ang = math.radians(self.yaw)
            size = 8
            tri = QPolygonF([
                QPointF(ps.x() + size * math.cos(ang), ps.y() - size * math.sin(ang)),
                QPointF(ps.x() + size * math.cos(ang + 2.5), ps.y() - size * math.sin(ang + 2.5)),
                QPointF(ps.x() + size * math.cos(ang - 2.5), ps.y() - size * math.sin(ang - 2.5)),
            ])
            p.setBrush(QColor("#f59e0b"))
            p.setPen(QPen(QColor("#fbbf24"), 1))
            p.drawPolygon(tri)

        bar_m = 10 ** math.floor(math.log10(max(10.0, rng / 4)))
        bar_px = bar_m * self._scale
        x0, y0 = 12, self.height() - 16
        p.setPen(QPen(QColor("#94a3b8"), 1))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + bar_px, y0))
        p.drawText(QPointF(x0 + bar_px + 6, y0 + 4), f"{bar_m:.0f} m")
        p.setPen(QColor("#4b5563"))
        p.drawText(QPointF(12, 16), "北 ↑")
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.home is None or event.button() != Qt.LeftButton:
            return
        pos = event.pos()
        east = (pos.x() - self._center.x()) / self._scale
        north = (self._center.y() - pos.y()) / self._scale
        lat, lon = geo.enu_to_latlon(east, north, self.home[0], self.home[1])
        self.targetClicked.emit(lat, lon)


class MissionPanel(QWidget):
    """飞行控制：起飞 / 悬停 / 降落（全部带安全校验）。"""

    def __init__(self, service: FlightService, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.cfg = cfg
        self._takeoff_inflight = False
        self._build()
        service.telemetryUpdated.connect(self._on_telemetry)

    def _build(self) -> None:
        box = QGroupBox("飞行控制（自动起飞需要定位有效）")
        grid = QGridLayout(box)

        row = QHBoxLayout()
        self.btn_takeoff = QPushButton("起飞")
        self.btn_takeoff.setToolTip("自动解锁 → 切换 COMMAND_CONTROL → 起飞到设定高度并悬停")
        self.btn_takeoff.clicked.connect(self._on_takeoff)
        self.btn_hover = QPushButton("悬停")
        self.btn_hover.setToolTip("当前位置定点悬停（需已解锁 + SWB 最下 COMMAND_CONTROL）")
        self.btn_hover.clicked.connect(self._on_hover)
        self.btn_land = QPushButton("降落")
        self.btn_land.setToolTip("自动降落（需已解锁 + COMMAND_CONTROL）")
        self.btn_land.clicked.connect(self._on_land)
        for b in (self.btn_takeoff, self.btn_hover, self.btn_land):
            b.setMinimumWidth(96)
            row.addWidget(b)
        row.addStretch(1)
        self.status = QLabel("等待遥测…")
        self.status.setStyleSheet("color:#9ca3af; font-family:Consolas;")
        row.addWidget(self.status)
        grid.addLayout(row, 0, 0)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#f59e0b;")
        grid.addWidget(self.hint, 1, 0)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)

        self.btn_takeoff.setEnabled(False)
        self.btn_hover.setEnabled(False)
        self.btn_land.setEnabled(False)

    # ------------------------------------------------------------------
    def set_target(self, lat: float, lon: float) -> None:
        """兼容旧接口：当前版本不再支持设点飞行。"""
        return

    def _on_telemetry(self, snap: Dict[str, Any]) -> None:
        t = snap.get("telemetry") or {}
        ctl = ((snap.get("prometheus") or {}).get("control") or {})
        ctl_name = str(ctl.get("control_state_name") or ctl.get("control_state") or "UNKNOWN")
        armed = bool(t.get("armed"))
        connected = bool(t.get("connected"))
        battery = t.get("battery_pct")
        src = t.get("location_source")
        fix = t.get("fix_type") or 0
        sats = t.get("satellites") or 0
        odom = t.get("odom_valid")
        ready = position_ready(src, fix, sats, odom)

        loc_txt = f"定位:{src or '--'}"
        if str(src or "").upper() in ("GPS", "RTK"):
            loc_txt += f" {sats}星/fix{fix}"
        elif odom is not None:
            loc_txt += " 有效" if odom else " 无效"
        self.status.setText(
            f"{loc_txt}  |  解锁:{'ARMED' if armed else 'DISARMED'}  |  控制:{ctl_name}"
            f"  |  电量:{battery if battery is not None else '--'}%"
        )
        self.btn_takeoff.setEnabled(connected and not armed and ready and not self._takeoff_inflight)
        self.btn_hover.setEnabled(connected and armed and ctl_name == "COMMAND_CONTROL")
        self.btn_land.setEnabled(connected and armed and ctl_name == "COMMAND_CONTROL")

        if not connected:
            self.hint.setText("链路未连接")
        elif not armed and not ready:
            self.hint.setText("自动起飞需要定位有效：GPS fix≥3 且卫星≥6（户外），或 MID360/视觉定位有效")
        elif armed and ctl_name != "COMMAND_CONTROL":
            self.hint.setText("已解锁：把 SWB 拨到最下（COMMAND_CONTROL）才能用「悬停/降落」按钮")
        else:
            self.hint.setText("")

    # ------------------------------------------------------------------
    def _on_takeoff(self) -> None:
        t = self.service.snapshot().get("telemetry") or {}
        text = (
            "确认【自动起飞】？\n\n"
            "流程：自动解锁 → 切换 COMMAND_CONTROL → 起飞到设定高度并悬停。\n\n"
            "起飞前请确认：\n"
            "· 场地空旷、无人员，飞机周围 ≥2 米无障碍；\n"
            "· SWC（紧急停桨）在最上方；\n"
            "· 电量 ≥40%，定位有效；\n"
            "· 如出现异常立即把 SWB 拨回最上方改手动，必要时 SWC 下拨停桨。\n\n"
            f"当前：{t.get('location_source') or '--'} / {t.get('satellites') or 0} 星 / "
            f"电量 {t.get('battery_pct') if t.get('battery_pct') is not None else '--'}%"
        )
        if QMessageBox.question(self, "自动起飞", text) != QMessageBox.Yes:
            return
        self._takeoff_inflight = True
        self.btn_takeoff.setEnabled(False)
        try:
            res = self.service.takeoff()
        finally:
            self._takeoff_inflight = False
        if res.get("ok"):
            self.statusBar_msg("已开始自动起飞…")
        else:
            QMessageBox.warning(self, "自动起飞被拒绝", res.get("reason", ""))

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
            self.statusBar_msg(f"已发送{res.get('name')}指令")
        else:
            QMessageBox.warning(self, describe(action) + " 被拒绝", res.get("reason", ""))

    def _on_hover(self) -> None:
        self._flight_cmd_confirm("hover")

    def _on_land(self) -> None:
        self._flight_cmd_confirm("land")

    def statusBar_msg(self, text: str) -> None:
        parent = self.window()
        if hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(text, 5000)
