"""日志初始化：文件 + 控制台。"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FMT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"


def setup_logging(log_dir: Path | str, level: int = logging.INFO) -> logging.Logger:
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    # 避免重复添加 handler（selftest 多次调用）
    if getattr(root, "_su17_configured", False):
        return root
    fh = RotatingFileHandler(log_dir / "gcs.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter(_FMT))
    root.addHandler(fh)
    # pythonw.exe（无控制台）下 sys.stderr 为 None，此时只写文件日志
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter(_FMT))
        root.addHandler(sh)
    root._su17_configured = True  # type: ignore[attr-defined]
    return root
