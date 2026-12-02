"""SU17U-GCS 入口（真实链路，不使用任何模拟数据）。

用法：
    py -m app.main                  # 正常启动（RTSP 视频 + MAVLink UDP 1120）
    py -m app.main --selftest 10    # 只读自检：检查 API/遥测/视频/录制/截图，不发送任何指令
    py -m app.main --shot ui.png    # 启动后截图并退出（用于验收留档）
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import urllib.error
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
    # log_config=None：pythonw 无控制台时 uvicorn 默认日志配置会因 sys.stdout=None 报错
    uv_config = uvicorn.Config(api_app, host=cfg.api_host, port=cfg.api_port,
                               log_level="warning", access_log=False, log_config=None)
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
    """只读自检：不发送任何控制/任务指令，只观察链路、视频与服务是否正常。"""
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance()
    base = f"http://{cfg.api_host}:{cfg.api_port}"
    deadline = time.time() + max(seconds, 5.0)
    st: dict[str, Any] = {"api_ready": False, "record": None, "snapshot": None, "final": None}

    def finish() -> None:
        snap = service.snapshot()
        v = snap["video"]
        t = snap["telemetry"]
        checks = {
            "api_ready": st["api_ready"],
            "telemetry_connected": bool(t.get("connected")),
            "telemetry_has_fix": t.get("lat") is not None and t.get("lon") is not None,
            "video_playing": v.get("state") == "playing",
            "video_frames_gt_0": v.get("frames", 0) > 0,
            "record_started": bool(st["record"] and st["record"].get("recording")),
            "snapshot_saved": bool(st["snapshot"]),
        }
        print(json.dumps({"note": "只读自检：未下发任何控制/任务指令",
                          "checks": checks, "state": snap},
                         ensure_ascii=False, indent=2, default=str))
        ok = all(checks.values())
        log.info("只读自检结果: %s", "通过" if ok else "未通过")
        if server:
            server.should_exit = True
        service.stop()
        if app:
            app._selftest_ok = ok  # type: ignore[attr-defined]
            app.quit()

    def finalize() -> None:
        snap = service.snapshot()
        if snap["video"].get("state") == "playing":
            st["record"] = service.set_recording(True)
            time.sleep(1.0)
            service.set_recording(False)
            st["snapshot"] = str(service.save_snapshot() or "")
        st["final"] = _fetch_json(f"{base}/api/v1/state")
        finish()

    def poll() -> None:
        if not st["api_ready"]:
            data = _fetch_json(f"{base}/api/v1/health")
            if data:
                st["api_ready"] = True
                log.info("API 可用: %s", data)
        if time.time() >= deadline:
            finalize()
            return
        QTimer.singleShot(300, poll)

    QTimer.singleShot(300, poll)
    return 0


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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SU17U 自研地面站（真实链路）")
    p.add_argument("--config", type=str, default=None, help="config.json 路径")
    p.add_argument("--no-api", action="store_true", help="不启动 FastAPI 服务")
    p.add_argument("--port", type=int, default=None, help="覆盖 API 端口")
    p.add_argument("--rtsp", type=str, default=None, help="覆盖 RTSP 地址")
    p.add_argument("--link-mode", type=str, default=None, choices=["mavlink", "prometheus"],
                   help="覆盖链路模式：mavlink（标准）或 prometheus（官方协议）")
    p.add_argument("--selftest", type=float, default=None, metavar="SECONDS",
                   help="只读自检 N 秒，输出 JSON 结果并退出（不下发任何指令）")
    p.add_argument("--headless", action="store_true", help="强制 offscreen（无窗口）")
    p.add_argument("--shot", type=str, default=None, metavar="PNG",
                   help="启动后抓取界面截图到指定文件并退出")
    p.add_argument("--shot-delay", type=float, default=5.0, help="截图前等待秒数")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.headless or args.selftest:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    cfg = load_config(args.config, {
        "api_port": args.port,
        "rtsp_url": args.rtsp,
        "link_mode": args.link_mode,
    })
    logs_dir = PROJECT_ROOT / "logs"
    setup_logging(logs_dir)
    log.info("启动 SU17U-GCS  api=%s:%s link=%s rtsp=%s", cfg.api_host, cfg.api_port, cfg.link_mode, cfg.rtsp_url)

    from PyQt5.QtWidgets import QApplication

    from app.core.service import FlightService
    from app.core.single_instance import SingleInstance
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName("SU17U-GCS")
    app.setOrganizationName("SU17U")
    icon_path = PROJECT_ROOT / "assets" / "icon-256.png"
    if icon_path.exists():
        from PyQt5.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon_path)))
    try:  # 任务栏/Alt-Tab 用独立图标，而不是 python.exe 的图标
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SU17U.GCS")
    except Exception:  # noqa: BLE001
        pass

    window = MainWindow.__new__(MainWindow)  # 占位，稍后真正创建
    activate_holder = {}

    def _activate_existing() -> None:
        win = activate_holder.get("window")
        if win is not None:
            win.showNormal()
            win.raise_()
            win.activateWindow()

    # 普通 GUI 启动才做单实例保护（--selftest / --shot 为无界面工具，允许独立运行）
    guard = None
    if not args.selftest and not args.shot:
        guard = SingleInstance(_activate_existing)
        if not guard.acquire():
            log.info("SU17-GCS 已在运行，本进程退出并切换到已有窗口")
            return 0

    service = FlightService(cfg)
    server = None if args.no_api else _start_api(service, cfg)

    window = MainWindow(service, cfg)
    activate_holder["window"] = window
    if args.selftest:
        window.hide()
    else:
        window.show()
    if guard is not None and not args.selftest:
        try:
            window.raise_()
            window.activateWindow()
        except Exception:  # noqa: BLE001
            pass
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
    if guard is not None:
        guard.release()
    if args.selftest:
        ok = getattr(app, "_selftest_ok", None)
        log.info("只读自检退出，结果=%s", ok)
        return 0 if ok else 1
    log.info("退出，code=%s", code)
    return code


def _show_fatal(title: str, text: str) -> None:
    """pythonw.exe 没有控制台；启动失败时用系统弹窗告知，避免"双击没反应"。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001 - 无控制台时必须弹窗
        import traceback

        detail = traceback.format_exc()
        try:
            log.exception("启动失败")
        except Exception:  # noqa: BLE001
            pass
        _show_fatal("SU17U-GCS 启动失败", detail[-1500:])
        raise SystemExit(1)
