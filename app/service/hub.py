"""线程安全的状态广播 Hub：Qt 线程 publish → asyncio WebSocket clients。"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional, Set

log = logging.getLogger(__name__)


class Hub:
    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: Set[asyncio.Queue] = set()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def register(self, maxsize: int = 32) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._clients.add(q)
        return q

    def unregister(self, q: asyncio.Queue) -> None:
        self._clients.discard(q)

    def publish(self, payload: dict) -> None:
        """可从任意线程调用。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._fanout, payload)
        except RuntimeError:  # 事件循环已关闭
            pass

    def _fanout(self, payload: dict) -> None:
        dead = []
        for q in self._clients:
            if q.full():
                try:
                    q.get_nowait()  # 丢最旧，保证实时性
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._clients.discard(q)
