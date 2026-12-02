"""FastAPI 服务：/state、WS /stream、视频与截图控制（FR-6）。

P1 只实现只读状态 + 视频控制；任务下发属 P2，返回 501 占位。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import (FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect)
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.config import Config
from app.core.service import FlightService
from app.core.video_url import VideoUrlError, build_rtsp_url, normalize_suffix, resolve_drone

log = logging.getLogger(__name__)


class RecordRequest(BaseModel):
    action: str  # start | stop


class VideoSourceRequest(BaseModel):
    url: str = Field(..., examples=["rtsp://192.168.1.99:1234/test.sdp"],
                     description="完整 RTSP 地址（二选一接口）")


class MissionRequest(BaseModel):
    lat: float
    lon: float
    alt_rel: float = 5.0
    speed: float = 3.0
    confirm: bool = False   # 三步确认的最后一步


class ChecklistRequest(BaseModel):
    ok: bool
    items: Dict[str, bool] = {}


class LinkSwitchRequest(BaseModel):
    mode: str  # mavlink | prometheus


class ScriptRequest(BaseModel):
    cmd: str
    confirm: bool = False


class FlightCommandRequest(BaseModel):
    action: str = Field(..., examples=["hover", "land"],
                        description="hover=当前点悬停；land=自动降落")
    confirm: bool = Field(False, description="必须为 true")


class LocationSourceRequest(BaseModel):
    source: Any      # "GPS" / "MID360" / 4 / 10 ...
    confirm: bool = False


class ParamRequest(BaseModel):
    name: str
    value: Any
    value_type: int = 5
    confirm: bool = False


def create_app(service: FlightService, cfg: Config) -> FastAPI:
    app = FastAPI(
        title="SU17U-GCS API",
        version="0.2.0",
        description=(
            "SU17U 无人机地面站 HTTP/WebSocket 接口。\n\n"
            "**视频接口只有一个**：\n"
            "- `GET /api/v1/video/url/{suffix}`：指定视频流后缀，返回**纯文本 RTSP 地址**，"
            "如 `GET /api/v1/video/url/test.sdp` → `rtsp://192.168.1.99:1234/test.sdp`。\n"
            "  无人机 IP **自动发现**（扫描本机以太网网段中开启 RTSP 端口的主机），"
            "部署到任意现场都可用；也可在 config.json 写 drone_ip 固定，"
            "或请求时加 ?drone=192.168.1.99 覆盖。\n\n"
            "其他：`GET /api/v1/state`（遥测快照）、`POST /api/v1/mission`（设点飞行，需检查清单+confirm）。\n"
            "交互式文档：本页（Swagger UI）；备用文档 `/redoc`；OpenAPI JSON `/openapi.json`。"
        ),
        openapi_tags=[
            {"name": "视频", "description": "视频源、地址拼装、录制、截图"},
            {"name": "状态", "description": "遥测与链路快照"},
            {"name": "任务", "description": "设点飞行与检查清单"},
            {"name": "官方协议", "description": "Prometheus 协议参数/定位源/脚本"},
            {"name": "遥测", "description": "只读查询：电量 / 位置 / 高度"},
        ],
    )

    @app.on_event("startup")
    async def _on_startup() -> None:
        import asyncio

        service.hub.attach_loop(asyncio.get_running_loop())
        log.info("HTTP 服务已启动: %s", service.snapshot()["api"])

    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        snap = service.snapshot()
        return {
            "ok": True,
            "connected": snap["telemetry"]["connected"],
            "video_state": snap["video"]["state"],
        }

    @app.get("/api/v1/state")
    def state() -> Dict[str, Any]:
        return service.snapshot()

    @app.get("/api/v1/telemetry/battery", tags=["遥测"], summary="获取电量")
    def telemetry_battery() -> Dict[str, Any]:
        """返回电量百分比、电压、是否低电（飞机未上电/未连接时字段为 null）。"""
        from app.service.telemetry_api import battery_payload

        return battery_payload(service.snapshot(), cfg.low_battery_pct)

    @app.get("/api/v1/telemetry/position", tags=["遥测"], summary="获取位置")
    def telemetry_position() -> Dict[str, Any]:
        """返回经纬度、定位源、GPS 卫星数/fix（未连接时字段为 null）。"""
        from app.service.telemetry_api import position_payload

        return position_payload(service.snapshot())

    @app.get("/api/v1/telemetry/altitude", tags=["遥测"], summary="获取高度")
    def telemetry_altitude() -> Dict[str, Any]:
        """返回相对起飞点高度（m）与海拔（m）。"""
        from app.service.telemetry_api import altitude_payload

        return altitude_payload(service.snapshot())

    @app.get("/api/v1/video/url/{suffix:path}", tags=["视频"],
             response_class=PlainTextResponse,
             summary="获取视频流 RTSP 地址（无人机 IP 自动发现）",
             responses={200: {"content": {"text/plain": {
                 "example": "rtsp://192.168.1.99:1234/test.sdp"}}},
                 503: {"description": "未发现无人机 RTSP 服务"}})
    def video_url(suffix: str,
                  drone: str = Query("auto", description="auto=自动发现无人机 IP；也可填 IP 强制指定"),
                  port: int = Query(0, ge=0, le=65535,
                                    description="0=自动（推荐，自动发现端口），否则强制端口")) -> PlainTextResponse:
        """**唯一视频接口**：指定后缀（+可选无人机），返回纯文本 RTSP 地址。

        - `GET /api/v1/video/url/test.sdp` → `rtsp://<自动发现的IP>:1234/test.sdp`
        - 无人机 IP 默认自动配置：扫描本机网段里开启 RTSP 端口的主机；
          部署时若固定 IP，可在 `config.json` 写 `"drone_ip": "192.168.1.99"`。
        """
        from app.core.drone_discovery import RTSP_CANDIDATE_PORTS, discover_rtsp_host

        use_port = port
        try:
            if drone and drone.strip().lower() != "auto":
                ip = resolve_drone(drone)
            else:
                ports = [cfg.rtsp_port] + [p for p in RTSP_CANDIDATE_PORTS if p != cfg.rtsp_port]
                found = discover_rtsp_host(cfg.drone_ip, ports=ports)
                if not found:
                    raise HTTPException(503, detail={
                        "code": "DRONE_NOT_FOUND",
                        "message": "未发现无人机 RTSP 服务：请检查网线/图传连接，"
                                   "或在 config.json 中指定 drone_ip"})
                ip, found_port = found
                use_port = use_port or found_port
            final_port = use_port or cfg.rtsp_port
            if port:  # 显式指定端口时必须真的是 RTSP 服务，否则返回 503 而不是假地址
                from app.core.drone_discovery import rtsp_probe
                if not rtsp_probe(ip, final_port, path=normalize_suffix(suffix)):
                    raise HTTPException(503, detail={
                        "code": "RTSP_PORT_UNREACHABLE",
                        "message": f"指定端口 {final_port} 上 {ip} 没有 RTSP 服务；"
                                   "去掉 port 参数（留 0）让系统自动发现端口"})
            url = build_rtsp_url(ip, suffix, final_port)
        except VideoUrlError as exc:
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": str(exc)})
        return PlainTextResponse(url)

    @app.get("/api/v1/video/source", tags=["视频"], summary="当前视频源与状态", include_in_schema=False)
    def video_source() -> Dict[str, Any]:
        return {"ok": True, **service.video_info()}

    @app.post("/api/v1/video/source", tags=["视频"], summary="直接设置完整 RTSP 地址", include_in_schema=False)
    def set_video_source(req: VideoSourceRequest) -> Dict[str, Any]:
        res = service.set_rtsp_url(req.url)
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": res.get("reason", "")})
        return res

    @app.get("/api/v1/video/status", tags=["视频"], summary="视频管线状态", include_in_schema=False)
    def video_status() -> Dict[str, Any]:
        return service.state.video.to_dict()

    @app.post("/api/v1/video/record", tags=["视频"], summary="开始/停止录制", include_in_schema=False)
    def record(req: RecordRequest) -> Dict[str, Any]:
        action = req.action.lower().strip()
        if action not in ("start", "stop"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": "action 必须是 start 或 stop"})
        if service.state.video.state != "playing" and action == "start":
            # 允许在无画面时启动录制（录制独立进程），但给出提示标记
            log.warning("视频未处于播放状态，仍尝试启动录制")
        return service.set_recording(action == "start")

    @app.post("/api/v1/snapshot", tags=["视频"], summary="保存当前帧截图", include_in_schema=False)
    def snapshot() -> Dict[str, Any]:
        path = service.save_snapshot()
        if path is None:
            raise HTTPException(503, detail={"code": "VIDEO_UNAVAILABLE", "message": "暂无可用视频帧"})
        return {"path": str(path)}

    # ---- P2：设点飞行 ----
    @app.post("/api/v1/checklist")
    def set_checklist(req: ChecklistRequest) -> Dict[str, Any]:
        service.set_checklist(req.ok, req.items)
        return {"ok": True, "checklist_ok": service.checklist_ok}

    @app.get("/api/v1/checklist")
    def get_checklist() -> Dict[str, Any]:
        return {"ok": True, "checklist_ok": service.checklist_ok}

    @app.post("/api/v1/mission")
    def mission(req: MissionRequest) -> Dict[str, Any]:
        from app.core.mission import MissionTarget

        if not req.confirm:
            raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED",
                                             "message": "需要 confirm=true（三步确认的最后一步）"})
        if not service.checklist_ok:
            raise HTTPException(409, detail={"code": "CHECKLIST_INCOMPLETE",
                                             "message": "飞行前检查清单未全部确认"})
        res = service.upload_mission(MissionTarget(lat=req.lat, lon=req.lon,
                                                   alt_rel=req.alt_rel, speed=req.speed))
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "VALIDATION_FAILED",
                                             "message": "目标校验未通过",
                                             "reasons": res.get("reasons", [])})
        return res

    @app.post("/api/v1/flight/command", tags=["任务"],
              summary="起飞 / 悬停 / 降落（自动起飞需定位有效；悬停/降落需已解锁 + COMMAND_CONTROL）")
    def flight_command(req: FlightCommandRequest) -> Dict[str, Any]:
        if not req.confirm:
            raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED",
                                             "message": "需要 confirm=true"})
        action = req.action.strip().lower()
        if action not in ("takeoff", "hover", "land"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST",
                                             "message": "action 必须是 takeoff / hover / land"})
        res = service.takeoff() if action == "takeoff" else service.flight_command(action)
        if not res.get("ok"):
            raise HTTPException(409, detail={"code": "REJECTED", "message": res.get("reason", "")})
        return res

    @app.post("/api/v1/mission/cancel")
    def mission_cancel() -> Dict[str, Any]:
        return service.cancel_mission()

    @app.get("/api/v1/mission")
    def mission_state() -> Dict[str, Any]:
        return service.snapshot()["mission"]

    # ---- P3：链路模式与官方协议 ----
    @app.get("/api/v1/link")
    def link_state() -> Dict[str, Any]:
        snap = service.snapshot()
        out = {"ok": True, **snap["link"], "connected": snap["telemetry"]["connected"]}
        if service.link_mode == "prometheus":
            out["prometheus"] = snap.get("prometheus", {})
        return out

    @app.post("/api/v1/link")
    def link_switch(req: LinkSwitchRequest) -> Dict[str, Any]:
        mode = req.mode.strip().lower()
        res = service.switch_link_mode(mode)
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": "；".join(res.get("reasons", []))})
        return {"ok": True, "mode": mode}

    @app.get("/api/v1/prometheus/scripts")
    def prom_scripts() -> Dict[str, Any]:
        if service.link_mode != "prometheus":
            raise HTTPException(409, detail={"code": "WRONG_LINK_MODE",
                                             "message": "仅 Prometheus 协议模式可用"})
        return {"ok": True, "scripts": service.prom_scripts}

    @app.get("/api/v1/prometheus/params")
    def prom_params() -> Dict[str, Any]:
        snap = service.snapshot()
        return {"ok": True, **(snap.get("prometheus") or {})}

    @app.post("/api/v1/prometheus/location-source")
    def prom_location_source(req: LocationSourceRequest) -> Dict[str, Any]:
        if not req.confirm:
            raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED", "message": "需要 confirm=true"})
        res = service.switch_location_source(req.source)
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": res.get("reason", "")})
        return res

    @app.post("/api/v1/prometheus/param")
    def prom_set_param(req: ParamRequest) -> Dict[str, Any]:
        if not req.confirm:
            raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED", "message": "需要 confirm=true"})
        if service.link_mode != "prometheus":
            raise HTTPException(409, detail={"code": "WRONG_LINK_MODE", "message": "仅 Prometheus 协议模式可用"})
        service.link.set_ros_param(req.name, req.value, req.value_type)
        return {"ok": True}

    @app.post("/api/v1/prometheus/script")
    def prom_run_script(req: ScriptRequest) -> Dict[str, Any]:
        if not req.confirm:
            raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED",
                                             "message": "执行机载脚本需要 confirm=true"})
        res = service.send_script(req.cmd)
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": res.get("reason", "")})
        return res

    @app.websocket("/api/v1/stream")
    async def stream(ws: WebSocket) -> None:
        await ws.accept()
        q = await service.hub.register()
        try:
            await ws.send_json(service.snapshot())
            while True:
                payload = await q.get()
                await ws.send_json(payload)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.debug("WS 连接异常关闭", exc_info=True)
        finally:
            service.hub.unregister(q)

    return app
