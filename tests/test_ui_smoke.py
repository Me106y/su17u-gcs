"""界面冒烟测试：离屏构造主窗口，确保工具栏信号都有对应方法。"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PyQt5")

from PyQt5.QtWidgets import QApplication  # noqa: E402

from app.config import Config  # noqa: E402
from app.core.service import FlightService  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

_APP = None


def _get_app():
    global _APP
    _APP = QApplication.instance() or QApplication([])
    return _APP


def test_main_window_builds_and_swagger_action(tmp_path, monkeypatch):
    _get_app()
    cfg = Config(flights_dir=str(tmp_path / "flights"), map_cache_dir=str(tmp_path / "map"))
    svc = FlightService(cfg)
    win = MainWindow(svc, cfg)
    try:
        assert win.windowTitle() == "SU17U-GCS"
        # 工具栏 connect(self._xxx) 的每个方法必须真实存在
        assert hasattr(win, "_open_swagger")
        # 只保留 起飞/悬停/降落 三个飞行按钮
        panel = win.mission_panel
        assert hasattr(panel, "btn_takeoff") and panel.btn_takeoff.text() == "起飞"
        assert hasattr(panel, "btn_hover") and panel.btn_hover.text() == "悬停"
        assert hasattr(panel, "btn_land") and panel.btn_land.text() == "降落"
        for gone in ("btn_check", "btn_upload", "btn_clear", "btn_checklist", "btn_gimbal"):
            assert not hasattr(panel, gone), gone
        # 三个按钮在同一行（同一父容器）
        assert panel.btn_takeoff.parent() is panel.btn_hover.parent()
        assert panel.btn_hover.parent() is panel.btn_land.parent()
        # 触发「API 文档」：不应抛异常，且 URL 指向 /docs
        opened = {}
        monkeypatch.setattr("app.ui.main_window.QDesktopServices.openUrl",
                            lambda url: opened.setdefault("url", url.toString()))
        win._open_swagger()
        assert opened.get("url", "").endswith("/docs")
        # 模拟一帧遥测：未解锁 + 遥控器档位，检查右侧面板文字
        snap = {
            "telemetry": {"connected": True, "armed": False, "mode": "ALTCTL",
                          "lat": 30.7, "lon": 103.8, "alt_rel": 0.0, "groundspeed": 0.0,
                          "roll": 0.0, "pitch": 0.0, "yaw": 0.0,
                          "battery_pct": 55, "battery_voltage": 22.2,
                          "satellites": 0, "fix_type": 0, "location_source": "MID360"},
            "video": {"state": "idle", "fps": 0.0},
            "prometheus": {"control": {"control_state_name": "INIT"}},
            "rc": {"connected": True, "channels": [1500] * 16, "switches": {
                "SWA": {"channel": 5, "pwm": 1000, "position": "最上", "meaning": "上锁档"},
                "SWB": {"channel": 6, "pwm": 1500, "position": "中间", "meaning": "遥控器位置控制"},
                "SWC": {"channel": 7, "pwm": 1500, "position": "中间", "meaning": "--"},
                "SWD": {"channel": 8, "pwm": 2000, "position": "最下", "meaning": "降落模式 LAND_CONTROL"},
            }},
        }
        win.status_panel.update_state(snap)
        hint = win.status_panel._armed_hint
        assert hint is not None and "SWA" in hint.text()
        assert "最上" in win.status_panel._labels["sw_a"].text()
        assert "1000" in win.status_panel._labels["sw_a"].text()
        assert "最下" in win.status_panel._labels["sw_d"].text()
        # 已解锁时提示切换
        snap["telemetry"]["armed"] = True
        win.status_panel.update_state(snap)
        assert "已解锁" in hint.text()
    finally:
        win.close()
        svc.stop()
