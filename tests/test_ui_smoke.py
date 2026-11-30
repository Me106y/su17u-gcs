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
        # 悬停/降落/云台锁定 三个按钮应在任务面板同一行
        panel = win.mission_panel
        assert hasattr(panel, "btn_hover") and panel.btn_hover.text() == "悬停"
        assert hasattr(panel, "btn_land") and panel.btn_land.text() == "降落"
        assert hasattr(panel, "btn_gimbal") and panel.btn_gimbal.text() == "云台锁定"
        # 与「清除航点」同一父容器（同一个按钮行）
        assert panel.btn_hover.parent() is panel.btn_clear.parent()
        assert panel.btn_land.parent() is panel.btn_clear.parent()
        assert panel.btn_gimbal.parent() is panel.btn_clear.parent()
        # 触发「API 文档」：不应抛异常，且 URL 指向 /docs
        opened = {}
        monkeypatch.setattr("app.ui.main_window.QDesktopServices.openUrl",
                            lambda url: opened.setdefault("url", url.toString()))
        win._open_swagger()
        assert opened.get("url", "").endswith("/docs")
    finally:
        win.close()
        svc.stop()
