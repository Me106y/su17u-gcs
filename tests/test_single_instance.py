"""单实例保护（离屏，使用独立服务名避免与正在运行的 GUI 冲突）。"""
import os
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PyQt5")

from PyQt5.QtWidgets import QApplication  # noqa: E402

from app.core.single_instance import SingleInstance  # noqa: E402

_APP = None


def _app():
    global _APP
    _APP = QApplication.instance() or QApplication([])
    return _APP


def _name() -> str:
    return "SU17U-GCS-test-" + uuid.uuid4().hex


def test_second_instance_is_rejected():
    _app()
    name = _name()
    activated = []
    first = SingleInstance(lambda: activated.append(1), server_name=name)
    assert first.acquire() is True
    try:
        second = SingleInstance(server_name=name)
        assert second.acquire() is False      # 检测到已有实例
    finally:
        first.release()


def test_can_acquire_again_after_release():
    _app()
    name = _name()
    first = SingleInstance(server_name=name)
    assert first.acquire() is True
    first.release()
    again = SingleInstance(server_name=name)
    assert again.acquire() is True
    again.release()
