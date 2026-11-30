"""视频解码管线：ffmpeg 子进程 → rawvideo → QImage → UI。

设计（见 docs/TECH-DESIGN.md §3）：
- 单进程单连接，减码后 rawvideo 输出到 stdout；
- 断流自动重连（指数退避 1/2/4/8s）；
- 所有阻塞 IO 在本 QThread 内，UI 线程只收 QImage。
"""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from typing import Optional

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtGui import QImage

from app.config import Config
from app.video import ffmpeg_util

log = logging.getLogger(__name__)


class VideoWorker(QThread):
    frameReady = pyqtSignal(object)      # QImage
    statusChanged = pyqtSignal(dict)     # {state,width,height,fps,frames,last_frame_ts,error}

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._stop = False
        self._proc: Optional[subprocess.Popen] = None
        self._frames = 0
        self._last_status_ts = 0.0
        self._fps_window_start = time.time()
        self._fps_window_frames = 0
        self._fps = 0.0

    # ------------------------------------------------------------------
    def _cmd(self) -> list[str]:
        cfg = self.cfg
        # 注意：不要加 `-fflags nobuffer -flags low_delay`。
        # 实测在 Windows + 管道输出 + -stream_loop 组合下，这两个参数会让 ffmpeg
        # 把整段输出攒到文件 EOF 才吐（首帧延迟 ~10s）；去掉后首帧 0.8s。
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            *ffmpeg_util.input_args(cfg),
            "-an",
            "-vf", f"scale={cfg.display_width}:{cfg.display_height}",
            "-r", str(cfg.display_fps),
            "-f", "rawvideo", "-pix_fmt", "bgra", "-",
        ]

    def stop(self) -> None:
        self._stop = True
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    def _emit_status(self, **kwargs) -> None:
        status = {"state": "playing", "width": self.cfg.display_width, "height": self.cfg.display_height,
                  "fps": round(self._fps, 1), "frames": self._frames, "last_frame_ts": time.time(), "error": ""}
        status.update(kwargs)
        self.statusChanged.emit(status)

    _CHUNK = 65536

    def _read_exact(self, stream, size: int) -> Optional[bytearray]:
        """从裸管道精确读满一帧。

        注意：Windows 的匿名管道上，ReadFile 请求超过当前可用数据时会把整个请求挂起，
        因此必须用小 chunk 循环读，不能一次 read(frame_size)。这是实测踩到的坑。
        """
        buf = bytearray(size)
        mv = memoryview(buf)
        filled = 0
        while filled < size:
            want = min(self._CHUNK, size - filled)
            chunk = stream.read(want)
            if not chunk:
                return None
            mv[filled:filled + len(chunk)] = chunk
            filled += len(chunk)
        return buf

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        """把 ffmpeg 的错误输出转进日志，避免管道写满阻塞。"""
        try:
            assert proc.stderr is not None
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "ignore").strip()
                if line:
                    log.info("[ffmpeg] %s", line)
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:  # noqa: C901 - 重连状态机
        cfg = self.cfg
        frame_size = cfg.display_width * cfg.display_height * 4
        backoff = list(cfg.video_restart_backoff_s) or [1, 2, 4, 8]
        attempt = 0
        while not self._stop:
            self.statusChanged.emit({"state": "connecting", "error": "", "fps": 0.0,
                                     "frames": self._frames, "width": cfg.display_width,
                                     "height": cfg.display_height, "last_frame_ts": time.time()})
            cmd = self._cmd()
            log.info("启动视频管线(第 %d 次): %s", attempt + 1, " ".join(cmd))
            try:
                # pythonw(GUI 子系统) 下启动 ffmpeg 控制台程序会弹出黑窗，用 CREATE_NO_WINDOW 隐藏
                _flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                self._proc = subprocess.Popen(
                    cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    bufsize=0, creationflags=_flags,
                )
            except FileNotFoundError:
                log.error("未找到 ffmpeg，请确认已安装并在 PATH 中")
                self.statusChanged.emit({"state": "error", "error": "ffmpeg not found", "frames": self._frames})
                return
            threading.Thread(target=self._drain_stderr, args=(self._proc,), daemon=True).start()
            got_frame = False
            self._fps_window_start = time.time()
            self._fps_window_frames = 0
            try:
                while not self._stop:
                    buf = self._read_exact(self._proc.stdout, frame_size)  # type: ignore[union-attr]
                    if buf is None:
                        break
                    img = QImage(bytes(buf), cfg.display_width, cfg.display_height,
                                 cfg.display_width * 4, QImage.Format_ARGB32).copy()
                    self._frames += 1
                    self._fps_window_frames += 1
                    got_frame = True
                    now = time.time()
                    if now - self._last_status_ts >= 1.0:
                        self._last_status_ts = now
                        dt = now - self._fps_window_start
                        if dt > 0:
                            self._fps = self._fps_window_frames / dt
                        self._fps_window_start, self._fps_window_frames = now, 0
                        self._emit_status()
                    self.frameReady.emit(img)
            finally:
                self._terminate_proc()

            if self._stop:
                break
            attempt = 0 if got_frame else attempt + 1
            wait = backoff[min(attempt, len(backoff) - 1)]
            log.warning("视频流中断，%ss 后重连", wait)
            self.statusChanged.emit({"state": "error", "error": "stream lost", "frames": self._frames,
                                     "fps": 0.0, "width": cfg.display_width, "height": cfg.display_height,
                                     "last_frame_ts": time.time()})
            end = time.time() + wait
            while time.time() < end and not self._stop:
                self.msleep(100)
        self.statusChanged.emit({"state": "idle", "error": "", "frames": self._frames, "fps": 0.0,
                                 "width": cfg.display_width, "height": cfg.display_height,
                                 "last_frame_ts": time.time()})

    def _terminate_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        except Exception:  # noqa: BLE001
            pass
