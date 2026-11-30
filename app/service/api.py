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
from app.core.video_url import (DEFAULT_DRONE, DEFAULT_PORT, DEFAULT_SUFFIX,
                                VideoUrlError, build_rtsp_url, describe_presets)

log = logging.getLogger(__name__)


class RecordRequest(BaseModel):
    action: str  # start | stop


class VideoSourceRequest(BaseModel):
    url: str = Field(..., examples=["rtsp://192.168.1.99:1234/test.sdp"],
                     description="完整 RTSP 地址（二选一接口）")


class VideoStreamRequest(BaseModel):
    """按「无人机 + 视频流后缀」拼 RTSP 地址并切换。"""
    drone: str = Field(DEFAULT_DRONE, description="无人机：IPv4 或别名（gimbal/aircraft/lq）",
                       examples=["gimbal", "192.168.1.99", "aircraft"])
    suffix: str = Field(DEFAULT_SUFFIX, description="视频流后缀，带不带前导斜杠均可",
                        examples=["/test.sdp", "test.sdp", "/stream1.sdp"])
    port: int = Field(DEFAULT_PORT, ge=1, le=65535, description="RTSP 端口", examples=[1234])
    apply: bool = Field(True, description="true=立即切换视频源；false=只拼地址返回预览")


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
            "**常用测试**：\n"
            "- `GET /api/v1/state`：遥测/视频/任务快照\n"
            "- `POST /api/v1/video/stream`：指定**无人机**和**视频流后缀**，自动拼 "
            "`rtsp://<drone>:<port><suffix>` 并切换视频源\n"
            "- `GET /api/v1/video/url`：只拼地址、不切换（先预览）\n"
            "- `GET /api/v1/video/presets`：可用无人机别名与默认值\n"
            "- `POST /api/v1/mission`：设点飞行（需先检查清单 + confirm）\n\n"
            "交互式文档：本页（Swagger UI）；备用文档 `/redoc`；OpenAPI JSON `/openapi.json`。"
        ),
        openapi_tags=[
            {"name": "视频", "description": "视频源、地址拼装、录制、截图"},
            {"name": "状态", "description": "遥测与链路快照"},
            {"name": "任务", "description": "设点飞行与检查清单"},
            {"name": "官方协议", "description": "Prometheus 协议参数/定位源/脚本"},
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

    @app.get("/api/v1/video/presets", tags=["视频"], summary="无人机别名与视频源默认值")
    def video_presets() -> Dict[str, Any]:
        return {"ok": True, **describe_presets()}

    @app.get("/api/v1/video/url", tags=["视频"], summary="按无人机+后缀拼 RTSP 地址（不切换）")
    def video_url(
        drone: str = Query(DEFAULT_DRONE, description="无人机 IPv4 或别名（gimbal/aircraft/lq）"),
        suffix: str = Query(DEFAULT_SUFFIX, description="视频流后缀，如 /test.sdp"),
        port: int = Query(DEFAULT_PORT, ge=1, le=65535, description="RTSP 端口"),
    ) -> Dict[str, Any]:
        try:
            url = build_rtsp_url(drone, suffix, port)
        except VideoUrlError as exc:
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": str(exc)})
        return {"ok": True, "drone": drone, "suffix": suffix, "port": port, "url": url}

    @app.get("/api/v1/video/rtsp/{drone}/{suffix:path}", tags=["视频"],
             summary="直接返回 RTSP 地址（纯文本，无 query 编码）",
             response_class=PlainTextResponse,
             responses={200: {"content": {"text/plain": {
                 "example": "rtsp://192.168.1.99:1234/test.sdp"}}}})
    def video_rtsp_text(drone: str,
                        suffix: str,
                        port: int = Query(DEFAULT_PORT, ge=1, le=65535)) -> PlainTextResponse:
        """示例：`GET /api/v1/video/rtsp/gimbal/test.sdp` → 纯文本 `rtsp://192.168.1.99:1234/test.sdp`"""
        try:
            url = build_rtsp_url(drone, suffix, port)
        except VideoUrlError as exc:
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": str(exc)})
        return PlainTextResponse(url)

    @app.post("/api/v1/video/rtsp/{drone}/{suffix:path}", tags=["视频"],
              summary="按路径参数拼 RTSP 并切换（纯文本返回最终地址）",
              response_class=PlainTextResponse)
    def video_rtsp_apply(drone: str,
                         suffix: str,
                         port: int = Query(DEFAULT_PORT, ge=1, le=65535),
                         apply: bool = Query(True, description="true=立即切换视频源")) -> PlainTextResponse:
        """示例：`POST /api/v1/video/rtsp/gimbal/test.sdp` → 切换并返回 `rtsp://192.168.1.99:1234/test.sdp`"""
        try:
            url = build_rtsp_url(drone, suffix, port)
        except VideoUrlError as exc:
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": str(exc)})
        if apply:
            res = service.set_rtsp_url(url)
            if not res.get("ok"):
                raise HTTPException(400, detail={"code": "BAD_REQUEST",
                                                 "message": res.get("reason", "")})
        return PlainTextResponse(url)

    @app.post("/api/v1/video/stream", tags=["视频"],
              summary="指定无人机+视频流后缀并切换视频源")
    def video_stream(req: VideoStreamRequest) -> Dict[str, Any]:
        try:
            url = build_rtsp_url(req.drone, req.suffix, req.port)
        except VideoUrlError as exc:
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": str(exc)})
        result: Dict[str, Any] = {"ok": True, "url": url, "applied": False}
        if req.apply:
            res = service.set_rtsp_url(url)
            if not res.get("ok"):
                raise HTTPException(400, detail={"code": "BAD_REQUEST",
                                                 "message": res.get("reason", "")})
            result["applied"] = True
            result["unchanged"] = bool(res.get("unchanged"))
        result["video"] = service.video_info()
        return result

    @app.get("/api/v1/video/source", tags=["视频"], summary="当前视频源与状态")
    def video_source() -> Dict[str, Any]:
        return {"ok": True, **service.video_info()}

    @app.post("/api/v1/video/source", tags=["视频"], summary="直接设置完整 RTSP 地址")
    def set_video_source(req: VideoSourceRequest) -> Dict[str, Any]:
        res = service.set_rtsp_url(req.url)
        if not res.get("ok"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": res.get("reason", "")})
        return res

    @app.get("/api/v1/video/status", tags=["视频"], summary="视频管线状态")
    def video_status() -> Dict[str, Any]:
        return service.state.video.to_dict()

    @app.post("/api/v1/video/record", tags=["视频"], summary="开始/停止录制")
    def record(req: RecordRequest) -> Dict[str, Any]:
        action = req.action.lower().strip()
        if action not in ("start", "stop"):
            raise HTTPException(400, detail={"code": "BAD_REQUEST", "message": "action 必须是 start 或 stop"})
        if service.state.video.state != "playing" and action == "start":
            # 允许在无画面时启动录制（录制独立进程），但给出提示标记
            log.warning("视频未处于播放状态，仍尝试启动录制")
        return service.set_recording(action == "start")

    @app.post("/api/v1/snapshot", tags=["视频"], summary="保存当前帧截图")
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
