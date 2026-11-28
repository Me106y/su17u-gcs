"""FFmpeg 封装：只有真实 RTSP 输入，不生成/使用任何本地测试视频。"""
from __future__ import annotations

import time
from pathlib import Path

from app.config import Config


def input_args(cfg: Config) -> list[str]:
    """输入侧参数：拉取真实 RTSP 流。"""
    return ["-rtsp_transport", "tcp", "-i", cfg.rtsp_url]


def record_output_path(cfg: Config, session_dir: Path) -> Path:
    return session_dir / f"video_{time.strftime('%H%M%S')}.mp4"
