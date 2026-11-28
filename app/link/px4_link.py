"""PX4 参数读写与 GPS 启用（通过 MAVLink）。

背景（2026-11-28 实测）：
- SU17 的 MAVLink 端点：`192.168.1.88:14555`（PX4 heartbeat 可见）；
- 出问题时读到的参数：`GPS_1_CONFIG=0`（GPS 驱动未启用）、`EKF2_AID_MASK=24`（仅视觉）、
  `EKF2_HGT_MODE=3`（视觉）→ 因此完全没有 GPS 数据，经纬度只能是雷达/视觉定位 + 固定原点推算。

本模块提供：
- `read_params()` / `write_param()`：参数读、写（PX4 整型参数按 float 位模式传输，自动转换）
- `GpsModePlan`：GPS 模式 / 视觉模式的参数变更计划（可测试，不直接操作硬件）
- `GpsEnabler`：QThread，执行「读参数 → 写参数 → 重启飞控 → 等待 GPS」并回报进度
"""
from __future__ import annotations

import logging
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QThread, pyqtSignal

from app.config import Config

log = logging.getLogger(__name__)

# ---- GPS 参数（依据 PX4 v1.13 参数参考，2026-11-28 修正）----
# GPS_1_CONFIG 不是"启用开关"，而是「Main GPS 接在哪个串口」：
#   0 Disabled / 6 UART6 / 101 TELEM1 / 102 TELEM2 / 103 TELEM3 / 104 TELEM4
#   201 GPS1 / 202 GPS2 / 203 GPS3 / 300 RC / 301 Wifi / 401 Payload Bus
GPS_1_CONFIG_ON = 201      # 201 = "GPS 1" 端口（官方 wiki 里的"勾选 GPS1"）
GPS_2_CONFIG_OFF = 0
GPS_1_GNSS_ALL = 7         # GPS + SBAS + Galileo（可按需调整）

EKF2_AID_MASK_GPS = 1      # bit0: GPS
EKF2_AID_MASK_GPS_FLOW = 3  # bit0 GPS + bit1 光流（官方建议 GPS+光流更稳）
EKF2_AID_MASK_VISION = 24  # bit3 vision position(8) + bit4 vision yaw(16)（SU17 MID360 现状）

# 注意：EKF2_HGT_MODE 的 2 是 Range sensor，GPS 是 1（容易填错！）
EKF2_HGT_MODE_GPS = 1
EKF2_HGT_MODE_VISION = 3

GPS_CONFIG_LABELS = {
    0: "Disabled", 6: "UART 6", 101: "TELEM 1", 102: "TELEM 2", 103: "TELEM 3",
    104: "TELEM/SERIAL 4", 201: "GPS 1", 202: "GPS 2", 203: "GPS 3",
    300: "Radio Controller", 301: "Wifi Port", 401: "Pixhawk Payload Bus",
}
HGT_MODE_LABELS = {0: "Barometric", 1: "GPS", 2: "Range sensor", 3: "Vision"}

GPS_PARAM_NAMES = [
    "GPS_1_CONFIG", "GPS_1_GNSS", "SER_GPS1_BAUD",
    "EKF2_AID_MASK", "EKF2_HGT_MODE", "EKF2_GPS_CHECK",
]

MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN = 246


# ---------------------------------------------------------------- 位模式转换
def as_int(value: float) -> int:
    """PX4 整型参数以 float 位模式传输 → int32。"""
    return struct.unpack("<i", struct.pack("<f", float(value)))[0]


def as_float(value: int) -> float:
    """int32 → 按 float 位模式传输的值。"""
    return struct.unpack("<f", struct.pack("<i", int(value)))[0]


def decode_int_param(raw: Optional[float]) -> Optional[int]:
    """把 PX4 回读的整型参数解析成 int。

    实测：不同参数回来的格式不一致——有的是 float 位模式（极小值，如 3.36e-44 = 24），
    有的直接是数值（如 GPS_1_CONFIG 写入后回读 1.0）。规则：0 < |raw| < 1e-30 视为位模式。
    """
    if raw is None:
        return None
    raw = float(raw)
    if raw == 0:
        return 0
    if 0 < abs(raw) < 1e-30:
        return as_int(raw)
    return int(round(raw))


# ---------------------------------------------------------------- 参数读写（同步，短连接）
class Px4ParamClient:
    """一次性短连接：读参数 / 写参数 / 重启。调用方负责线程。"""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._conn = None

    def __enter__(self) -> "Px4ParamClient":
        from pymavlink import mavutil

        self._mavutil = mavutil
        self._conn = mavutil.mavlink_connection(
            f"udpout:{self.cfg.px4_host}:{self.cfg.px4_port}",
            source_system=255, source_component=190, timeout=1.0)
        # udpout 必须先发 GCS 心跳，对端（PX4/mavlink-router）才会把数据回给我们
        hb = None
        deadline = time.time() + 10
        while time.time() < deadline and hb is None:
            self._conn.mav.heartbeat_send(self._mavutil.mavlink.MAV_TYPE_GCS,
                                          self._mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            hb = self._conn.recv_match(type="HEARTBEAT", blocking=True, timeout=1.0)
        if hb is None:
            raise TimeoutError(f"MAVLink 未收到飞控心跳 {self.cfg.px4_host}:{self.cfg.px4_port}")
        self.target_system = self._conn.target_system
        self.target_component = self._conn.target_component
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._conn:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ---- 读 ----
    def read_params(self, names: List[str], timeout: float = 8.0) -> Dict[str, float]:
        assert self._conn is not None
        for name in names:
            self._conn.mav.param_request_read_send(self.target_system, self.target_component,
                                                   name.encode(), -1)
        got: Dict[str, float] = {}
        t_end = time.time() + timeout
        while time.time() < t_end and len(got) < len(names):
            self._conn.mav.heartbeat_send(self._mavutil.mavlink.MAV_TYPE_GCS,
                                          self._mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            msg = self._conn.recv_match(type=["PARAM_VALUE"], blocking=True, timeout=0.8)
            if msg is None:
                continue
            name = msg.param_id.rstrip("\x00")
            if name in names:
                got[name] = float(msg.param_value)
        return got

    # ---- 写 ----
    def write_param(self, name: str, value: float, is_int: bool = True,
                    timeout: float = 8.0) -> Tuple[bool, Optional[float]]:
        """写参数并主动回读校验。

        实测要点（PX4）：PARAM_SET 的 param_value 要填**数值**（如 1.0），
        而 PARAM_VALUE 回读给整型参数时是**float 位模式**（如 1.4e-45）。
        两边格式不同，容易踩坑——所以这里发数值、回读后再按 int 解析校验。
        """
        assert self._conn is not None
        send_value = float(int(value)) if is_int else float(value)
        ptype = (self._mavutil.mavlink.MAV_PARAM_TYPE_INT32 if is_int
                 else self._mavutil.mavlink.MAV_PARAM_TYPE_REAL32)
        self._conn.mav.param_set_send(self.target_system, self.target_component,
                                      name.encode(), send_value, ptype)
        # 清掉积压消息，等待写入生效
        time.sleep(0.8)
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._conn.mav.heartbeat_send(self._mavutil.mavlink.MAV_TYPE_GCS,
                                          self._mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            self._conn.recv_match(blocking=True, timeout=0.3)
        # 主动回读
        try:
            back = self.read_params([name], timeout=5.0).get(name)
        except Exception:  # noqa: BLE001
            back = None
        if back is None:
            return False, None
        ok = (decode_int_param(back) == int(value)) if is_int else (abs(back - send_value) < 1e-6)
        return ok, back

    def write_params(self, plan: List[Tuple[str, int]]) -> List[Dict[str, Any]]:
        out = []
        for name, value in plan:
            ok, back = self.write_param(name, value, is_int=True)
            out.append({"name": name, "set": value, "ok": ok,
                        "read_back": as_int(back) if back is not None else None})
        return out

    # ---- 重启飞控 ----
    def reboot(self) -> None:
        assert self._conn is not None
        self._conn.mav.command_long_send(
            self.target_system, self.target_component,
            MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, 0, 1, 0, 0, 0, 0, 0, 0)
        log.info("已发送飞控重启命令")


# ---------------------------------------------------------------- 参数计划（纯函数，可测试）
@dataclass
class GpsModePlan:
    """根据当前参数计算需要写入的变更。target: gps | vision。"""
    target: str
    changes: List[Tuple[str, int]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"target": self.target, "changes": self.changes, "notes": self.notes}


def describe_params(current: Dict[str, float]) -> Dict[str, str]:
    """把关键参数翻译成人类可读值（用于 CLI/日志）。"""
    cur = {k: decode_int_param(v) for k, v in current.items() if v is not None}
    out = {}
    if "GPS_1_CONFIG" in cur:
        out["GPS_1_CONFIG"] = GPS_CONFIG_LABELS.get(cur["GPS_1_CONFIG"], str(cur["GPS_1_CONFIG"]))
    if "EKF2_HGT_MODE" in cur:
        out["EKF2_HGT_MODE"] = HGT_MODE_LABELS.get(cur["EKF2_HGT_MODE"], str(cur["EKF2_HGT_MODE"]))
    if "EKF2_AID_MASK" in cur:
        bits = []
        mask = cur["EKF2_AID_MASK"]
        if mask & 1:
            bits.append("GPS")
        if mask & 2:
            bits.append("OpticalFlow")
        if mask & 8:
            bits.append("VisionPosition")
        if mask & 16:
            bits.append("VisionYaw")
        out["EKF2_AID_MASK"] = f"{mask} ({'+'.join(bits) or 'none'})"
    return out


def build_gps_plan(current: Dict[str, float], target: str = "gps",
                   with_flow: bool = False) -> GpsModePlan:
    """生成参数变更计划。只列出需要改的项；当前值用 int 重解释后比较。"""
    plan = GpsModePlan(target=target)
    cur = {k: decode_int_param(v) for k, v in current.items() if v is not None}

    if target == "driver":
        # 仅启用 GPS 驱动（不改 EKF 定位源）：可在保持视觉/雷达定位的同时拿到卫星数/fix
        if cur.get("GPS_1_CONFIG") != GPS_1_CONFIG_ON:
            plan.changes.append(("GPS_1_CONFIG", GPS_1_CONFIG_ON))
        if cur.get("GPS_1_GNSS") in (None, 0):
            plan.changes.append(("GPS_1_GNSS", GPS_1_GNSS_ALL))
        plan.notes.append("仅启用 GPS 驱动；EKF 仍使用当前定位源，改完需重启飞控")
    elif target == "gps":
        if cur.get("GPS_1_CONFIG") != GPS_1_CONFIG_ON:
            plan.changes.append(("GPS_1_CONFIG", GPS_1_CONFIG_ON))
        if cur.get("GPS_1_GNSS") not in (GPS_1_GNSS_ALL, 3, 0):
            plan.changes.append(("GPS_1_GNSS", GPS_1_GNSS_ALL))
        aid = EKF2_AID_MASK_GPS_FLOW if with_flow else EKF2_AID_MASK_GPS
        if cur.get("EKF2_AID_MASK") != aid:
            plan.changes.append(("EKF2_AID_MASK", aid))
        if cur.get("EKF2_HGT_MODE") != EKF2_HGT_MODE_GPS:
            plan.changes.append(("EKF2_HGT_MODE", EKF2_HGT_MODE_GPS))
        plan.notes.append("写入后需重启飞控；室外等星数 ≥10 再切定位源到 GPS" + (
            "（已勾选光流）" if with_flow else ""))
    elif target == "vision":
        if cur.get("EKF2_AID_MASK") != EKF2_AID_MASK_VISION:
            plan.changes.append(("EKF2_AID_MASK", EKF2_AID_MASK_VISION))
        if cur.get("EKF2_HGT_MODE") != EKF2_HGT_MODE_VISION:
            plan.changes.append(("EKF2_HGT_MODE", EKF2_HGT_MODE_VISION))
        plan.notes.append("恢复视觉/雷达定位（MID360）；改完需重启飞控")
    else:
        raise ValueError(f"未知目标模式: {target}")
    return plan


# ---------------------------------------------------------------- QThread：GPS 启用流程
class GpsEnabler(QThread):
    progress = pyqtSignal(str, str)      # level, message
    finishedWith = pyqtSignal(dict)      # {ok, plan, results, gps, error}

    def __init__(self, cfg: Config, target: str = "gps", with_flow: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.target = target
        self.with_flow = with_flow

    def _emit(self, level: str, msg: str) -> None:
        log.info("[GPS] %s %s", level, msg)
        self.progress.emit(level, msg)

    def run(self) -> None:  # noqa: C901
        result: Dict[str, Any] = {"ok": False, "target": self.target, "plan": None,
                                  "results": [], "gps": {}, "error": ""}
        try:
            self._emit("info", "连接飞控 MAVLink…")
            with Px4ParamClient(self.cfg) as client:
                self._emit("info", "读取当前参数…")
                current = client.read_params(GPS_PARAM_NAMES)
                cur_int = {k: as_int(v) for k, v in current.items()}
                self._emit("info", f"当前参数: {cur_int}")
                self._emit("info", "参数含义: " + str(describe_params(current)))
                plan = build_gps_plan(current, self.target, self.with_flow)
                result["plan"] = plan.to_dict()
                if not plan.changes:
                    self._emit("info", "参数已是目标状态，无需修改")
                else:
                    self._emit("warn", f"将写入 {len(plan.changes)} 个参数: {plan.changes}")
                    for item in plan.changes:
                        self._emit("info", f"写入 {item[0]} = {item[1]}")
                    res = client.write_params(plan.changes)
                    result["results"] = res
                    if not all(r["ok"] for r in res):
                        self._emit("critical", f"部分参数写入失败: {res}")
                        result["error"] = "parameter write failed"
                        self.finishedWith.emit(result)
                        return
                    self._emit("info", "参数写入成功，重启飞控…")
                    client.reboot()
                # 等待飞控重启
                time.sleep(12)
                self._emit("info", "等待飞控恢复…")
                gps = self._wait_gps(client)
                result["gps"] = gps
                self._emit("info", f"GPS 状态: {gps}")
                result["ok"] = True
        except Exception as exc:  # noqa: BLE001
            log.exception("GPS 启用失败")
            result["error"] = str(exc)
            self._emit("critical", f"GPS 启用失败: {exc}")
        self.finishedWith.emit(result)

    def _wait_gps(self, client: Px4ParamClient, timeout: float = 25.0) -> Dict[str, Any]:
        """重启后重新连接并尝试读 GPS_RAW_INT。"""
        try:
            conn = client._conn
            assert conn is not None
            conn.mav.request_data_stream_send(conn.target_system, conn.target_component, 1, 4, 1)
        except Exception:  # noqa: BLE001
            pass
        best: Dict[str, Any] = {}
        # 重启后原连接可能失效，重新建链
        try:
            with Px4ParamClient(self.cfg) as c2:
                c2._conn.mav.request_data_stream_send(
                    c2.target_system, c2.target_component, 1, 4, 1)
                t_end = time.time() + timeout
                while time.time() < t_end:
                    msg = c2._conn.recv_match(type=["GPS_RAW_INT"], blocking=True, timeout=1)
                    if msg is None:
                        continue
                    best = {"fix_type": msg.fix_type, "satellites": msg.satellites_visible,
                            "lat": msg.lat / 1e7, "lon": msg.lon / 1e7,
                            "eph": None if msg.eph == 65535 else msg.eph / 100}
                    if best["satellites"] and best["satellites"] > 0:
                        break
        except Exception as exc:  # noqa: BLE001
            log.warning("重启后读取 GPS 失败: %s", exc)
        if not best:
            best = {"note": "未收到 GPS_RAW_INT（可能仍在启动，或 GPS 未接线；请在室外再确认）"}
        return best
