"""SU17U-GCS 入口。

用法：
    py -m app.main                 # 真实模式（RTSP + MAVLink UDP 1120）
    py -m app.main --demo          # 演示模式（本地合成遥测 + 本地测试视频）
    py -m app.main --selftest 6    # 无界面自测 6 秒，验证链路/视频/API
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Config, load_config  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402

log = logging.getLogger("main")


def _start_api(service, cfg: Config):
    """在后台线程跑 uvicorn；返回 server 对象用于退出。"""
    from app.service.api import create_app

    try:
        import uvicorn
    except ImportError:
        log.error("uvicorn 未安装，跳过 HTTP 服务")
        return None

    api_app = create_app(service, cfg)
    uv_config = uvicorn.Config(api_app, host=cfg.api_host, port=cfg.api_port,
                               log_level="warning", access_log=False)
    server = uvicorn.Server(uv_config)
    t = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    t.start()
    log.info("HTTP 服务启动中: http://%s:%s", cfg.api_host, cfg.api_port)
    return server


def _fetch_json(url: str, timeout: float = 3.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - 本机回环
            return json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _run_selftest(service, server, cfg: Config, seconds: float) -> int:
    """无界面自测：等待 N 秒，检查遥测/视频/API/录制/截图。"""
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance()
    deadline = time.time() + seconds
    state: dict[str, Any] = {"api_ready": False, "state": None, "record": None, "snapshot": None}

    def poll() -> None:
        now = time.time()
        if not state["api_ready"]:
            data = _fetch_json(f"http://{cfg.api_host}:{cfg.api_port}/api/v1/health")
            if data:
                state["api_ready"] = True
                log.info("API 可用: %s", data)
        if now < deadline:
            QTimer.singleShot(300, poll)
            return

        # 收尾验证
        if state["api_ready"]:
            state["state"] = _fetch_json(f"http://{cfg.api_host}:{cfg.api_port}/api/v1/state")
        state["record"] = service.set_recording(True)
        time.sleep(1.0)
        state["record_stop"] = service.set_recording(False)
        state["snapshot"] = str(service.save_snapshot() or "")

        snap = service.snapshot()
        v = snap["video"]
        t = snap["telemetry"]
        checks = {
            "telemetry_connected": bool(t.get("connected")),
            "telemetry_has_fix": t.get("lat") is not None,
            "video_frames_gt_0": v.get("frames", 0) > 0,
            "video_playing": v.get("state") == "playing",
            "api_ready": state["api_ready"],
            "record_started": bool(state["record"] and state["record"].get("recording")),
            "snapshot_saved": bool(state["snapshot"]),
        }
        result = {"checks": checks, "snapshot": snap, "record": state["record"],
                  "record_stop": state.get("record_stop")}
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        ok = all(checks.values())
        log.info("自测结果: %s", "通过" if ok else "未通过")
        if server:
            server.should_exit = True
        service.stop()
        if app:
            app._selftest_ok = ok  # type: ignore[attr-defined]
            app.quit()

    QTimer.singleShot(300, poll)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SU17U 自研地面站")
    p.add_argument("--config", type=str, default=None, help="config.json 路径")
    p.add_argument("--demo", action="store_true", help="演示模式：合成遥测 + 本地测试视频")
    p.add_argument("--no-api", action="store_true", help="不启动 FastAPI 服务")
    p.add_argument("--port", type=int, default=None, help="覆盖 API 端口")
    p.add_argument("--rtsp", type=str, default=None, help="覆盖 RTSP 地址")
    p.add_argument("--selftest", type=float, default=None, metavar="SECONDS",
                   help="无界面自测，运行 N 秒后输出 JSON 结果并退出")
    p.add_argument("--headless", action="store_true", help="强制 offscreen（无窗口）")
    p.add_argument("--shot", type=str, default=None, metavar="PNG",
                   help="启动后抓取界面截图到指定文件并退出（配合 --demo 做验收留档）")
    p.add_argument("--shot-delay", type=float, default=5.0, help="截图前等待秒数")
    return p


def _capture_and_quit(window, path: str, app, server, service) -> None:
    """抓取窗口渲染结果（offscreen 平台也可用），然后退出。"""
    try:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        ok = window.grab().save(str(out), "PNG")
        log.info("界面截图 %s: %s", "成功" if ok else "失败", out)
    except Exception:  # noqa: BLE001
        log.exception("截图失败")
    if server:
        server.should_exit = True
    service.stop()
    app.quit()


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.headless or args.selftest:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    cfg = load_config(args.config, {
        "demo": args.demo or None,
        "api_port": args.port,
        "rtsp_url": args.rtsp,
    })
    logs_dir = PROJECT_ROOT / "logs"
    setup_logging(logs_dir)
    log.info("启动 SU17U-GCS  demo=%s api=%s:%s rtsp=%s",
             cfg.demo, cfg.api_host, cfg.api_port, cfg.rtsp_url)

    from PyQt5.QtWidgets import QApplication

    from app.core.service import FlightService
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    service = FlightService(cfg)
    server = None if args.no_api else _start_api(service, cfg)

    window = MainWindow(service, cfg)
    if args.selftest:
        window.hide()
    else:
        window.show()
    service.start()

    if args.selftest:
        _run_selftest(service, server, cfg, args.selftest)
    if args.shot:
        from PyQt5.QtCore import QTimer

        QTimer.singleShot(int(max(1.0, args.shot_delay) * 1000),
                          lambda: _capture_and_quit(window, args.shot, app, server, service))

    code = app.exec_()
    if server:
        server.should_exit = True
    try:
        service.stop()
    except Exception:  # noqa: BLE001
        log.exception("退出清理失败")
    if args.selftest:
        ok = getattr(app, "_selftest_ok", None)
        log.info("自测退出，结果=%s", ok)
        return 0 if ok else 1
    log.info("退出，code=%s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
