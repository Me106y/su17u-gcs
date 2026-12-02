"""右侧面板：状态 + 告警。"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

_FIELDS = [
    ("link", "链路"), ("mode", "模式"), ("armed", "解锁"),
    ("sw_a", "SWA"), ("sw_b", "SWB"), ("sw_c", "SWC"), ("sw_d", "SWD"),
    ("pos", "位置"), ("alt", "高度"), ("speed", "地速"),
    ("att", "姿态"), ("battery", "电量"), ("gps", "GPS"),
    ("loc", "定位源"), ("ctl", "控制状态"),
    ("home", "距起飞点"), ("video", "视频"),
]


class StatusPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        box = QGroupBox("状态")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._labels: Dict[str, QLabel] = {}
        self._armed_hint: Optional[QLabel] = None
        for key, title in _FIELDS:
            lab = QLabel("--")
            lab.setFont(QFont("Consolas", 10))
            self._labels[key] = lab
            if key == "armed":
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(8)
                h.addWidget(lab)
                self._armed_hint = QLabel("SWA 下拨 2 秒解锁")
                self._armed_hint.setFont(QFont("Microsoft YaHei", 8))
                self._armed_hint.setWordWrap(True)
                self._armed_hint.setStyleSheet("color:#e67e22;")
                self._armed_hint.setToolTip(
                    "解锁步骤：\n"
                    "1) 确认 SWC 在最上方（紧急停桨开关未下拨）\n"
                    "2) 电池电量 ≥40%（电压约 22V 以上）\n"
                    "3) 把 SWA 拨到最下方并保持 2 秒\n"
                    "4) 界面“解锁”变为 ARMED 即成功")
                h.addWidget(self._armed_hint, 1)
                form.addRow(f"{title}:", row)
            else:
                form.addRow(f"{title}:", lab)
        layout.addWidget(box)

        abox = QGroupBox("告警（最近 3 条）")
        alayout = QVBoxLayout(abox)
        self.alerts = QListWidget()
        self.alerts.setMaximumHeight(110)
        alayout.addWidget(self.alerts)
        layout.addWidget(abox)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    def update_state(self, snap: Dict[str, Any]) -> None:
        t = snap.get("telemetry", {})
        v = snap.get("video", {})
        s = self._labels
        if t.get("connected"):
            s["link"].setText("已连接")
            s["link"].setStyleSheet("color:#2e9e4f;")
        else:
            s["link"].setText("未连接（检查网线/飞机电源）")
            s["link"].setStyleSheet("color:#c0392b; font-weight:bold;")
        s["mode"].setText(str(t.get("mode", "--")))
        armed = bool(t.get("armed"))
        s["armed"].setText("ARMED" if armed else "DISARMED")
        s["armed"].setStyleSheet("color:#e67e22;" if armed else "color:#888;")
        if self._armed_hint is not None:
            if armed:
                self._armed_hint.setText("已解锁（SWA 在解锁档）")
                self._armed_hint.setStyleSheet("color:#2e9e4f;")
            else:
                swa_down = False
                try:
                    swa = ((snap.get("rc") or {}).get("switches") or {}).get("SWA") or {}
                    swa_down = swa.get("position") == "最下"
                except Exception:  # noqa: BLE001
                    swa_down = False
                if swa_down:
                    self._armed_hint.setText("SWA 已下拨但飞控未解锁：定位/传感器未就绪")
                    self._armed_hint.setStyleSheet("color:#c0392b;")
                else:
                    self._armed_hint.setText("SWA 下拨 2 秒解锁")
                self._armed_hint.setStyleSheet("color:#e67e22;")
                self._armed_hint.setToolTip(
                    "解锁步骤：\n"
                    "1) 确认 SWC 在最上方（紧急停桨开关未下拨）\n"
                    "2) 电池电量 ≥40%（电压约 22V 以上）\n"
                    "3) 把 SWA 拨到最下方并保持 2 秒\n"
                    "4) 界面“解锁”变为 ARMED 即成功")
        rc = snap.get("rc") or {}
        switches = rc.get("switches") or {}
        for key, name in (("sw_a", "SWA"), ("sw_b", "SWB"), ("sw_c", "SWC"), ("sw_d", "SWD")):
            sw = switches.get(name) or {}
            pos = sw.get("position") or "--"
            pwm = sw.get("pwm")
            meaning = sw.get("meaning") or ""
            if not rc.get("connected") or pwm is None:
                s[key].setText("--（未收到遥控器数据）")
                s[key].setStyleSheet("color:#888;")
                continue
            s[key].setText(f"{pos}（{pwm}）{meaning}")
            if name == "SWC" and pos == "最下":
                s[key].setStyleSheet("color:#c0392b; font-weight:bold;")
            elif name == "SWA" and pos == "最下":
                s[key].setStyleSheet("color:#e67e22;")
            elif name == "SWB" and pos == "最下":
                s[key].setStyleSheet("color:#2e9e4f;")
            else:
                s[key].setStyleSheet("")
        lat, lon = t.get("lat"), t.get("lon")
        try:
            gps_ready = int(t.get("fix_type") or 0) >= 3 and int(t.get("satellites") or 0) >= 6
        except (TypeError, ValueError):
            gps_ready = False
        if lat is not None and lon is not None:
            src = str(t.get("location_source") or "")
            if gps_ready:
                s["pos"].setText(f"{lat:.6f}, {lon:.6f}")
            elif src in ("GPS", "RTK"):
                s["pos"].setText(f"{lat:.6f}, {lon:.6f}（GPS未定位）")
            else:
                s["pos"].setText(f"{lat:.6f}, {lon:.6f}（非GPS推算）")
            s["pos"].setStyleSheet("" if gps_ready else "color:#e67e22;")
        else:
            s["pos"].setText("--")
            s["pos"].setStyleSheet("")
        s["alt"].setText(f"{t.get('alt_rel'):.1f} m" if t.get("alt_rel") is not None else "--")
        s["speed"].setText(f"{float(t.get('groundspeed') or 0):.1f} m/s")
        s["att"].setText(f"{float(t.get('roll') or 0):.0f}° / {float(t.get('pitch') or 0):.0f}° / {float(t.get('yaw') or 0):.0f}°")
        s["battery"].setText(f"{t.get('battery_pct', -1)}%  {float(t.get('battery_voltage') or 0):.1f} V")
        fix = {0: "NO", 1: "NO", 2: "2D", 3: "3D", 4: "DGPS", 5: "RTK-F", 6: "RTK"}.get(int(t.get("fix_type") or 0), "--")
        s["gps"].setText(f"{t.get('satellites', 0)} 星 / {fix}")
        s["gps"].setStyleSheet("color:#2e9e4f;" if gps_ready else "color:#c0392b;")
        s["loc"].setText(str(t.get("location_source") or "--"))
        prom = (snap.get("prometheus") or {}).get("control") or {}
        s["ctl"].setText(str(prom.get("control_state_name") or "--"))
        if prom.get("failsafe"):
            s["ctl"].setStyleSheet("color:#c0392b;")
        dist = snap.get("distance_from_home_m")
        s["home"].setText(f"{dist:.0f} m" if dist is not None else "--")
        state = v.get("state", "idle")
        s["video"].setText(f"{state} {v.get('fps', 0):.0f}fps" + ("  ●REC" if v.get("recording") else ""))
        s["video"].setStyleSheet("color:#2e9e4f;" if state == "playing" else "color:#c0392b;")

    def add_alert(self, level: str, message: str) -> None:
        color = {"critical": "#c0392b", "warn": "#e67e22"}.get(level, "#555")
        item = QListWidgetItem(f"{time.strftime('%H:%M:%S')}  {message}")
        item.setForeground(QColor(color))
        self.alerts.insertItem(0, item)
        while self.alerts.count() > 3:
            self.alerts.takeItem(self.alerts.count() - 1)


class MapPlaceholder(QWidget):
    """P2 地图占位：说明这里将接入 WGS84 瓦片地图。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        label = QLabel("地图（P2 里程碑）\n\n将接入 WGS84 在线瓦片 + 本地缓存，\n点击地图选点 → 上传 PX4 航点。")
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet("color:#777; font-size:13px; background:#1a1a1a; border:1px dashed #444;")
        label.setMinimumHeight(180)
        layout.addWidget(label)
