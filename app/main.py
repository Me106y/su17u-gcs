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


def _post_json(url: str, payload: dict, timeout: float = 5.0) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 本机回环
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            body = {"error": str(exc)}
        return exc.code, body
    except Exception as exc:  # noqa: BLE001
        return 0, {"error": str(exc)}


def _run_selftest(service, server, cfg: Config, seconds: float) -> int:
    """无界面自测（P1+P2）：遥测 → 视频 → API → 检查清单 → 下发任务 → 到达 → 录制/截图。"""
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    from app.core.mission import MissionTarget

    app = QApplication.instance()
    base = f"http://{cfg.api_host}:{cfg.api_port}"
    deadline = time.time() + max(seconds, 8.0)

    st: dict[str, Any] = {"api_ready": False, "checklist": False, "mission": None,
                          "arrived": False, "final": None, "record": None, "snapshot": None}
    mission_ts: list[float] = []

    def finish() -> None:
        state = st["final"] or {}
        snap = service.snapshot()
        v = snap["video"]
        t = snap["telemetry"]
        m = snap.get("mission") or {}
        checks = {
            "telemetry_connected": bool(t.get("connected")),
            "telemetry_has_fix": t.get("lat") is not None,
            "video_frames_gt_0": v.get("frames", 0) > 0,
            "video_playing": v.get("state") == "playing",
            "api_ready": st["api_ready"],
            "checklist_set": st["checklist"],
            "mission_uploaded": bool(st["mission"] and st["mission"].get("ok")),
            "mission_arrived": st["arrived"] or m.get("status") == "arrived",
            "record_started": bool(st["record"] and st["record"].get("recording")),
            "snapshot_saved": bool(st["snapshot"]),
        }
        result = {"checks": checks, "mission": m, "state": state,
                  "record": st["record"], "snapshot": st["snapshot"]}
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        ok = all(checks.values())
        log.info("自测结果: %s", "通过" if ok else "未通过")
        if server:
            server.should_exit = True
        service.stop()
        if app:
            app._selftest_ok = ok  # type: ignore[attr-defined]
            app.quit()

    def finalize() -> None:
        st["record"] = service.set_recording(True)
        _ = service.set_recording(False)
        st["snapshot"] = str(service.save_snapshot() or "")
        st["final"] = _fetch_json(f"{base}/api/v1/state")
        finish()

    def poll() -> None:
        now = time.time()
        snap = service.snapshot()
        if not st["api_ready"]:
            data = _fetch_json(f"{base}/api/v1/health")
            if data:
                st["api_ready"] = True
                log.info("API 可用: %s", data)
        # 阶段 2：检查清单 + 下发任务（需 API 与遥测就绪）
        if st["api_ready"] and snap["telemetry"].get("connected") and st["mission"] is None:
            code, body = _post_json(f"{base}/api/v1/checklist", {"ok": True, "items": {}})
            if code == 200:
                st["checklist"] = True
                home = snap.get("home") or {}
                if home.get("lat") is not None:
                    from app.core import geo

                    lat, lon = geo.offset_latlon(home["lat"], home["lon"], north_m=20.0, east_m=0.0)
                    code, body = _post_json(f"{base}/api/v1/mission",
                                            {"lat": lat, "lon": lon, "alt_rel": 5.0,
                                             "speed": 5.0, "confirm": True})
                    log.info("任务下发返回: %s %s", code, body)
                    st["mission"] = {"ok": code == 200, "code": code, "body": body}
                    mission_ts.append(now)
        # 阶段 3：等待到达
        if st["mission"] and st["mission"].get("ok") and not st["arrived"]:
            m = snap.get("mission") or {}
            if m.get("status") == "arrived" or (m.get("distance") is not None and m["distance"] < cfg.arrival_radius_m):
                st["arrived"] = True
                log.info("任务到达目标点")
        if now >= deadline:
            finalize()
            return
        QTimer.singleShot(300, poll)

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
    p.add_argument("--demo-mission", action="store_true",
                   help="演示模式下自动下发一个 72m 外目标点（用于演示/截图）")
    return p


def _schedule_demo_mission(service) -> None:
    """演示模式：等定位就绪后自动设置清单并下发一个 72m 外目标点。"""
    from PyQt5.QtCore import QTimer

    from app.core import geo
    from app.core.mission import MissionTarget

    def try_go() -> None:
        snap = service.snapshot()
        home = snap.get("home") or {}
        if home.get("lat") is None:
            QTimer.singleShot(500, try_go)
            return
        lat, lon = geo.offset_latlon(home["lat"], home["lon"], north_m=60.0, east_m=40.0)
        service.set_checklist(True, {})
        res = service.upload_mission(MissionTarget(lat=lat, lon=lon, alt_rel=8.0, speed=5.0))
        log.info("演示任务下发结果: %s", res)

    QTimer.singleShot(2500, try_go)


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
    service = FlightService(cfg)
    server = None if args.no_api else _start_api(service, cfg)

    window = MainWindow(service, cfg)
    if args.selftest:
        window.hide()
    else:
        window.show()
    service.start()
    if args.demo_mission and cfg.demo:
        _schedule_demo_mission(service)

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
