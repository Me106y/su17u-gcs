"""单实例保护（离屏）。"""
import os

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


def test_second_instance_is_rejected():
    _app()
    activated = []
    first = SingleInstance(lambda: activated.append(1))
    assert first.acquire() is True
    try:
        second = SingleInstance()
        assert second.acquire() is False      # 检测到已有实例
    finally:
        first.release()


def test_can_acquire_again_after_release():
    _app()
    first = SingleInstance()
    assert first.acquire() is True
    first.release()
    again = SingleInstance()
    assert again.acquire() is True
    again.release()
