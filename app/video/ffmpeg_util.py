"""FFmpeg 封装：输入参数构造、演示视频源生成。"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from app.config import Config, PROJECT_ROOT

log = logging.getLogger(__name__)

DEMO_DIR = PROJECT_ROOT / "demo"
DEMO_FILE = DEMO_DIR / "demo_source.mp4"


def ensure_demo_source(seconds: int = 10, width: int = 1920, height: int = 1080) -> Path:
    """生成一段本地测试视频（带时间码），供无飞机/无 RTSP 时演示与自测。"""
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    if DEMO_FILE.exists() and DEMO_FILE.stat().st_size > 10_000:
        return DEMO_FILE
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=25",
        "-t", str(seconds),
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        str(DEMO_FILE),
    ]
    log.info("生成演示视频源: %s", DEMO_FILE)
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    return DEMO_FILE


def input_args(cfg: Config) -> list[str]:
    """输入侧参数：演示模式读本地文件，否则拉 RTSP。"""
    if cfg.demo:
        src = ensure_demo_source()
        return ["-stream_loop", "-1", "-re", "-i", str(src)]
    return ["-rtsp_transport", "tcp", "-i", cfg.rtsp_url]


def record_output_path(cfg: Config, session_dir: Path) -> Path:
    import time

    return session_dir / f"video_{time.strftime('%H%M%S')}.mp4"
