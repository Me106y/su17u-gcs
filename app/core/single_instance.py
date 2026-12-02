"""单实例保护：避免双击多次后出现两个 SU17-GCS 抢端口（55556/8889/8000）。

实现：QLocalServer/QLocalSocket。
- 第一个实例：监听本地命名管道，正常启动；
- 第二个实例：连接成功后发送 "show"，把已有窗口切到前台，然后退出。
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PyQt5.QtCore import QObject
from PyQt5.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger(__name__)

SERVER_NAME = "SU17U-GCS-single-instance"


class SingleInstance(QObject):
    def __init__(self, on_activate: Optional[Callable[[], None]] = None, parent=None,
                 server_name: str = SERVER_NAME) -> None:
        super().__init__(parent)
        self._on_activate = on_activate
        self._server: Optional[QLocalServer] = None
        self._name = server_name

    def acquire(self) -> bool:
        """True=本进程是主实例；False=已有实例（已请求其切到前台）。"""
        probe = QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(400):
            probe.write(b"show")
            probe.flush()
            probe.waitForBytesWritten(300)
            probe.disconnectFromServer()
            log.info("检测到已有 SU17-GCS 实例，已请求其切到前台")
            return False

        # 清理可能的残留（上次异常退出）
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        if not self._server.listen(self._name):
            log.warning("单实例监听失败（%s），继续启动", self._server.errorString())
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        conn = self._server.nextPendingConnection()
        if conn is not None:
            conn.waitForReadyRead(200)
            try:
                conn.readAll()
            finally:
                conn.disconnectFromServer()
        if self._on_activate is not None:
            try:
                self._on_activate()
            except Exception:  # noqa: BLE001
                log.debug("激活已有窗口失败", exc_info=True)

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        QLocalServer.removeServer(self._name)
