"""P2 UI：小地图（无瓦片，ENU 相对视图）+ 任务面板 + 飞行前检查清单。"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.config import Config
from app.core import geo
from app.core.mission import MissionTarget, validate_target
from app.core.service import FlightService

CHECKLIST = [
    ("remote", "遥控器已开机，模式档位正确"),
    ("gcs_closed", "官方 GCS-Pro 已断开"),
    ("gps_source", "定位源为 GPS"),
    ("gps_fix", "GPS 卫星数 ≥10 且 fix 正常"),
    ("battery", "电量 ≥40%"),
    ("video", "视频流正常"),
    ("site", "场地空旷、无人员（目视确认）"),
]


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
            p.drawText(self.rect(), Qt.AlignCenter, "等待 GPS 定位…\n（点击地图可选目标点）")
            p.end()
            return

        # 计算范围与比例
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

        # HOME
        h = self._center
        p.setPen(QPen(QColor("#22c55e"), 2))
        p.drawEllipse(h, 5, 5)
        p.setFont(QFont("Consolas", 8))
        p.drawText(QPointF(h.x() + 8, h.y() + 4), "HOME")

        # 目标
        if self.target:
            ts = self._to_screen(*self._enu(*self.target))
            p.setPen(QPen(QColor("#ef4444"), 2, Qt.DashLine))
            p.drawLine(h, ts)
            p.setPen(QPen(QColor("#ef4444"), 2))
            p.drawLine(QPointF(ts.x() - 5, ts.y() - 5), QPointF(ts.x() + 5, ts.y() + 5))
            p.drawLine(QPointF(ts.x() - 5, ts.y() + 5), QPointF(ts.x() + 5, ts.y() - 5))
            p.drawText(QPointF(ts.x() + 8, ts.y() - 8), "TARGET")

        # 飞机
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

        # 比例尺
        bar_m = 10 ** math.floor(math.log10(max(10.0, rng / 4)))
        bar_px = bar_m * self._scale
        x0, y0 = 12, self.height() - 16
        p.setPen(QPen(QColor("#94a3b8"), 1))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + bar_px, y0))
        p.drawText(QPointF(x0 + bar_px + 6, y0 + 4), f"{bar_m:.0f} m")
        p.setPen(QColor("#4b5563"))
        p.drawText(QPointF(12, 16), "北 ↑  点击地图选择目标点（WGS84）")
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.home is None or event.button() != Qt.LeftButton:
            return
        pos = event.pos()
        east = (pos.x() - self._center.x()) / self._scale
        north = (self._center.y() - pos.y()) / self._scale
        lat, lon = geo.enu_to_latlon(east, north, self.home[0], self.home[1])
        self.targetClicked.emit(lat, lon)


class ChecklistDialog(QDialog):
    def __init__(self, parent=None, initial: Optional[Dict[str, bool]] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("飞行前检查清单（PRD FR-4.5）")
        self.boxes = {}
        lay = QVBoxLayout(self)
        tip = QLabel("全部确认后才允许下发任务。任一项未确认，上传按钮保持禁用。")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        for key, text in CHECKLIST:
            cb = QCheckBox(text)
            cb.setChecked(bool((initial or {}).get(key)))
            self.boxes[key] = cb
            lay.addWidget(cb)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def items(self) -> Dict[str, bool]:
        return {k: cb.isChecked() for k, cb in self.boxes.items()}

    def all_ok(self) -> bool:
        return all(self.items().values())


class MissionPanel(QWidget):
    """目标输入 + 校验 + 上传 + 清除 + 检查清单。"""

    def __init__(self, service: FlightService, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.cfg = cfg
        self._build()
        service.missionChanged.connect(self.on_mission)
        service.checklistChanged.connect(self._on_checklist)

    def _build(self) -> None:
        box = QGroupBox("设点飞行（P2）")
        grid = QGridLayout(box)
        self.lat = QLineEdit()
        self.lon = QLineEdit()
        self.lat.setPlaceholderText("30.572800")
        self.lon.setPlaceholderText("104.066800")
        self.alt = QDoubleSpinBox()
        self.alt.setRange(1.0, 30.0)
        self.alt.setValue(5.0)
        self.alt.setSuffix(" m")
        self.speed = QDoubleSpinBox()
        self.speed.setRange(1.0, 5.0)
        self.speed.setValue(3.0)
        self.speed.setSuffix(" m/s")
        grid.addWidget(QLabel("纬度:"), 0, 0)
        grid.addWidget(self.lat, 0, 1)
        grid.addWidget(QLabel("经度:"), 0, 2)
        grid.addWidget(self.lon, 0, 3)
        grid.addWidget(QLabel("高度:"), 0, 4)
        grid.addWidget(self.alt, 0, 5)
        grid.addWidget(QLabel("速度:"), 0, 6)
        grid.addWidget(self.speed, 0, 7)

        row = QHBoxLayout()
        self.btn_check = QPushButton("校验")
        self.btn_check.clicked.connect(self._on_check)
        self.btn_upload = QPushButton("上传航点")
        self.btn_upload.clicked.connect(self._on_upload)
        self.btn_clear = QPushButton("清除航点")
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_checklist = QPushButton("检查清单")
        self.btn_checklist.clicked.connect(self._on_checklist_dialog)
        # 悬停 / 降落 / 云台锁定 与 清除航点、检查清单 同一行
        self.btn_hover = QPushButton("悬停")
        self.btn_hover.clicked.connect(self._on_hover)
        self.btn_land = QPushButton("降落")
        self.btn_land.clicked.connect(self._on_land)
        self.btn_gimbal = QPushButton("云台锁定")
        self.btn_gimbal.clicked.connect(self._on_gimbal_hold)
        for b in (self.btn_check, self.btn_upload, self.btn_clear, self.btn_checklist):
            row.addWidget(b)
        row.addSpacing(18)
        for b in (self.btn_hover, self.btn_land, self.btn_gimbal):
            row.addWidget(b)
        row.addStretch(1)
        grid.addLayout(row, 1, 0, 1, 8)

        self.status = QLabel("目标点：未设置    |    任务状态：idle")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#9ca3af; font-family:Consolas;")
        grid.addWidget(self.status, 2, 0, 1, 8)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(box)

    # ------------------------------------------------------------------
    def set_target(self, lat: float, lon: float) -> None:
        self.lat.setText(f"{lat:.6f}")
        self.lon.setText(f"{lon:.6f}")

    def target(self) -> Optional[MissionTarget]:
        try:
            return MissionTarget(lat=float(self.lat.text()), lon=float(self.lon.text()),
                                 alt_rel=float(self.alt.value()), speed=float(self.speed.value()))
        except ValueError:
            return None

    def _on_check(self) -> None:
        tgt = self.target()
        if tgt is None:
            QMessageBox.warning(self, "校验失败", "请输入有效的经纬度。")
            return
        chk = validate_target(self.cfg, self.service.snapshot(), tgt, self.service.checklist_ok)
        if chk.ok:
            QMessageBox.information(self, "校验通过", "目标点合法，可以上传。")
        else:
            QMessageBox.warning(self, "校验未通过", "\n".join(f"· {r}" for r in chk.reasons))

    def _on_upload(self) -> None:
        tgt = self.target()
        if tgt is None:
            QMessageBox.warning(self, "无法上传", "请输入有效的经纬度。")
            return
        snap = self.service.snapshot()
        chk = validate_target(self.cfg, snap, tgt, self.service.checklist_ok)
        if not chk.ok:
            QMessageBox.warning(self, "无法上传", "\n".join(f"· {r}" for r in chk.reasons))
            return
        dist = snap.get("distance_from_home_m")
        msg = (f"目标：{tgt.lat:.6f}, {tgt.lon:.6f}\n高度：{tgt.alt_rel:.1f} m   速度：{tgt.speed:.1f} m/s\n"
               f"距起飞点：{dist:.0f} m\n\n上传后请由飞手用遥控器切换任务模式。是否确认？")
        if QMessageBox.question(self, "确认上传", msg) != QMessageBox.Yes:
            return
        res = self.service.upload_mission(tgt)
        if res.get("ok"):
            self.statusBar_msg(f"已上传任务 #{res.get('task_id')}，等待飞手切模式")
        else:
            QMessageBox.warning(self, "上传失败", "\n".join(res.get("reasons", [])))

    def _on_clear(self) -> None:
        if QMessageBox.question(self, "清除航点", "确认清除飞机上的航点？（不会改变飞行模式）") != QMessageBox.Yes:
            return
        self.service.cancel_mission()
        self.statusBar_msg("已清除航点")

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

    def _on_gimbal_hold(self) -> None:
        if QMessageBox.question(
                self, "云台锁定",
                "发送云台「回中 + 锁定水平」命令，让镜头停止移动？\n"
                "（仅在官方协议模式下有效）") != QMessageBox.Yes:
            return
        res = self.service.gimbal_hold(0.0)
        if res.get("ok"):
            self.statusBar_msg("已发送云台锁定命令（回中 + 水平）")
        else:
            QMessageBox.warning(self, "云台锁定", res.get("reason", "发送失败"))

    def _on_checklist_dialog(self) -> None:
        dlg = ChecklistDialog(self)
        if dlg.exec_() == QDialog.Accepted:
            self.service.set_checklist(dlg.all_ok(), dlg.items())

    def _on_checklist(self, ok: bool) -> None:
        self.btn_checklist.setText("检查清单 ✓" if ok else "检查清单")
        self.btn_checklist.setStyleSheet("color:#22c55e;" if ok else "")
        self.btn_upload.setEnabled(ok)

    def on_mission(self, m: Dict[str, Any]) -> None:
        tgt = m.get("target") or {}
        d = m.get("distance")
        parts = [f"任务状态：{m.get('status', 'idle')}"]
        if tgt:
            parts.insert(0, f"目标：{tgt.get('lat', 0):.6f}, {tgt.get('lon', 0):.6f}")
        if d is not None:
            parts.append(f"距目标：{d:.0f} m")
        eta = m.get("eta_s")
        if eta is not None:
            parts.append(f"预计 {eta:.0f}s")
        if m.get("message"):
            parts.append(m["message"])
        self.status.setText("    |    ".join(parts))

    def statusBar_msg(self, text: str) -> None:
        parent = self.window()
        if hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(text, 5000)
