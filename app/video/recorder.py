"""录制：独立的 ffmpeg 进程做 `-c copy` 零转码封装。"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from app.config import Config
from app.video import ffmpeg_util

log = logging.getLogger(__name__)


class Recorder:
    """开始/停止录制。使用单独 RTSP 连接做 stream copy，不重编码。"""

    def __init__(self, cfg: Config, session_dir: Path) -> None:
        self.cfg = cfg
        self.session_dir = session_dir
        self._proc: Optional[subprocess.Popen] = None
        self._path: Optional[Path] = None
        self._started_ts: float = 0.0

    @property
    def recording(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def path(self) -> Optional[Path]:
        return self._path

    def start(self, path: Optional[Path] = None) -> Path:
        free = shutil.disk_usage(self.session_dir).free
        if free < 1024 * 1024 * 1024:
            raise RuntimeError(f"磁盘剩余空间不足（{free / 1024 / 1024:.0f}MB < 1GB），已拒绝开始录制")
        if self.recording:
            assert self._path is not None
            return self._path
        self.session_dir.mkdir(parents=True, exist_ok=True)
        out = path or ffmpeg_util.record_output_path(self.cfg, self.session_dir)
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            *ffmpeg_util.input_args(self.cfg),
            "-map", "0:v:0", "-c", "copy", "-movflags", "+faststart",
            str(out),
        ]
        log.info("开始录制: %s", " ".join(cmd))
        _flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_flags,
        )
        self._path = out
        self._started_ts = time.time()
        return out

    def stop(self) -> Optional[Path]:
        if self._proc is None:
            return self._path
        proc, path = self._proc, self._path
        log.info("停止录制: %s", path)
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write(b"q")
                proc.stdin.flush()
                proc.wait(timeout=2)
        except Exception:  # noqa: BLE001 - 退出 ffmpeg 的兜底
            log.warning("录制进程未优雅退出，强制结束", exc_info=True)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            self._proc = None
        return path

    def cleanup(self) -> None:
        if self.recording:
            self.stop()
