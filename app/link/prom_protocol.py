"""Prometheus 私有协议编解码（P3）。

来源：`amov-lab/Prometheus` main 分支 `Modules/communication` + 本机官方地面站
`libcommunication_x86_64.dll` 符号交叉验证；独立实现见 `tools/prom_protocol.py`。

帧格式（全小端）:
    'a' 'm' | uint32 payload_len | uint8 msg_id | int8 sender_id | UTF-8 JSON | uint16 CRC16/ARC
    总长 = 10 + payload_len
"""
from __future__ import annotations

import json
import struct
from typing import Any, Dict, Tuple

MAGIC = b"am"
HEADER_LEN = 8      # magic(2) + len(4) + msg_id(1) + sender_id(1)
TAIL_LEN = 2        # crc16
BUF_LEN = 1024 * 1024
MAX_PAYLOAD = BUF_LEN - 10


class MsgId:
    UAVSTATE = 1
    TEXTINFO = 3
    GIMBALSTATE = 4
    VISIONDIFF = 5
    HEARTBEAT = 6
    UGVSTATE = 7
    MULTIDETECTIONINFO = 8
    UAVCONTROLSTATE = 9
    POSESTAMPED = 10
    SWARMCOMMAND = 101
    GIMBALCONTROL = 102
    GIMBALSERVICE = 103
    WINDOWPOSITION = 104
    UGVCOMMAND = 105
    GIMBALPARAMSET = 106
    IMAGEDATA = 107
    UAVCOMMAND = 108
    UAVSETUP = 109
    PARAMSETTINGS = 110
    BSPLINE = 111
    MULTIBSPLINES = 112
    CUSTOMDATASEGMENT_1 = 113
    CONNECTSTATE = 201
    MODESELECTION = 202
    GOAL = 255


# ---------------------------------------------------------------- CRC16/ARC
_CRC16_ARC_TAB = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0xA001 if _c & 1 else _c >> 1
    _CRC16_ARC_TAB.append(_c)


def crc16_arc(data: bytes) -> int:
    """CRC-16/ARC：poly 0x8005（反射 0xA001），init 0x0000，xorout 0x0000。

    校验值：crc16_arc(b"123456789") == 0xBB3D
    """
    crc = 0
    for b in data:
        crc = (crc >> 8) ^ _CRC16_ARC_TAB[(crc ^ b) & 0xFF]
    return crc


class ProtocolError(Exception):
    pass


# ---------------------------------------------------------------- 编解码
def encode(msg_id: int, payload: Dict[str, Any], robot_id: int = 1) -> bytes:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(body)}")
    frame = MAGIC + struct.pack("<IBb", len(body), msg_id & 0xFF, _to_int8(robot_id)) + body
    return frame + struct.pack("<H", crc16_arc(frame))


def decode(frame: bytes) -> Tuple[int, int, Dict[str, Any]]:
    """返回 (msg_id, sender_id, payload)；校验失败抛 ProtocolError。"""
    if len(frame) < HEADER_LEN + TAIL_LEN:
        raise ProtocolError(f"frame too short: {len(frame)}")
    if frame[0:2] != MAGIC:
        raise ProtocolError(f"bad magic: {frame[0:2]!r}")
    plen, msg_id, sid = struct.unpack("<IBb", frame[2:8])
    need = HEADER_LEN + plen + TAIL_LEN
    if len(frame) < need:
        raise ProtocolError(f"truncated: need {need} got {len(frame)}")
    body = frame[HEADER_LEN:HEADER_LEN + plen]
    (crc,) = struct.unpack("<H", frame[HEADER_LEN + plen:HEADER_LEN + plen + TAIL_LEN])
    calc = crc16_arc(frame[:HEADER_LEN + plen])
    if crc != calc:
        raise ProtocolError(f"crc mismatch: 0x{crc:04X} != 0x{calc:04X}")
    try:
        payload = json.loads(body.decode("utf-8")) if plen else {}
    except Exception:  # noqa: BLE001 - 某些消息载荷非 JSON（图片等）
        payload = {"_raw": body}
    return msg_id, sid, payload


def _to_int8(v: int) -> int:
    v &= 0xFF
    return v - 256 if v >= 128 else v


# ---------------------------------------------------------------- 载荷构造
def p_uav_command(agent_cmd: int = 2, move_mode: int = 0, pos=(0.0, 0.0, 0.0),
                  vel=(0.0, 0.0, 0.0), acc=(0.0, 0.0, 0.0), yaw: float = 0.0,
                  yaw_rate_mode: bool = False, yaw_rate: float = 0.0,
                  control_level: int = 0, command_id: int = 1) -> Dict[str, Any]:
    """MSG 108 UAVCommand。

    agent_cmd: 1 Init_Pos_Hover / 2 Current_Pos_Hover / 3 Land / 4 Move / 5 User_Mode
    move_mode: 0 XYZ_POS / 1 XY_VEL_Z_POS / 2 XYZ_VEL / 3 XYZ_POS_BODY /
               4 XYZ_VEL_BODY / 5 XY_VEL_Z_POS_BODY / 6 TRAJECTORY / 7 XYZ_ATT / 8 LAT_LON_ALT
    control_level: 0 DEFAULT / 1 ABSOLUTE / 2 EXIT_ABSOLUTE
    """
    return {
        "Agent_CMD": agent_cmd,
        "Control_Level": control_level,
        "Move_mode": move_mode,
        "position_ref": list(pos) + [0.0] * (3 - len(pos)),
        "velocity_ref": list(vel),
        "acceleration_ref": list(acc),
        "yaw_ref": yaw,
        "Yaw_Rate_Mode": bool(yaw_rate_mode),
        "yaw_rate_ref": yaw_rate,
        "latitude": 0.0,
        "longitude": 0.0,
        "altitude": 0.0,
        "Command_ID": command_id,
    }


def p_lat_lon_alt(lat: float, lon: float, alt_rel: float, command_id: int = 1) -> Dict[str, Any]:
    """把目标点封装成 LAT_LON_ALT(8) 模式的 Move 指令。

    注意：`altitude` 的参考基准（相对/绝对）官方未文档化，P3 真机联调时必须先小高度验证。
    """
    p = p_uav_command(agent_cmd=4, move_mode=8, pos=(0.0, 0.0, alt_rel), command_id=command_id)
    p["latitude"] = float(lat)
    p["longitude"] = float(lon)
    p["altitude"] = float(alt_rel)
    return p


def p_uav_setup(cmd: int = 0, arming: bool = False, px4_mode: str = "",
               control_state: str = "") -> Dict[str, Any]:
    """MSG 109 UAVSetup：模拟遥控器动作。

    cmd: 0 ARMING / 1 SET_PX4_MODE / 2 REBOOT_PX4 / 3 SET_CONTROL_MODE
    control_state: INIT / RC_POS_CONTROL / COMMAND_CONTROL / LAND_CONTROL
    """
    return {"cmd": cmd, "arming": bool(arming), "px4_mode": str(px4_mode or ""),
            "control_state": str(control_state or "")}


def p_arming(on: bool = True) -> Dict[str, Any]:
    """MSG 109 解锁/上锁（由机载 uav_control 调用 mavros/cmd/arming）。"""
    return p_uav_setup(cmd=0, arming=bool(on))


def p_control_mode(state: str) -> Dict[str, Any]:
    """MSG 109 切换机载控制状态（如 COMMAND_CONTROL）。"""
    return p_uav_setup(cmd=3, control_state=str(state))


def p_init_pos_hover(command_id: int = 1) -> Dict[str, Any]:
    """初始点起飞悬停（Agent_CMD=1，飞到起飞点上方 Takeoff_height 并悬停）。"""
    return p_uav_command(agent_cmd=1, move_mode=0, command_id=command_id)


def p_hover_current(command_id: int = 1) -> Dict[str, Any]:
    """当前点悬停（Agent_CMD=2，官方 GCS 的"停止/悬停"，不是降落）。"""
    return p_uav_command(agent_cmd=2, move_mode=0, command_id=command_id)


def p_land(command_id: int = 1) -> Dict[str, Any]:
    """自动降落（Agent_CMD=3）。"""
    return p_uav_command(agent_cmd=3, move_mode=0, command_id=command_id)


#: Prometheus uav_control 定位源枚举（/uav_control_main_1/control/location_source）
LOCATION_SOURCE_IDS = {
    "MOCAP": 0, "T265": 1, "GAZEBO": 2, "FAKE_ODOM": 3, "GPS": 4, "RTK": 5,
    "UWB": 6, "VINS": 7, "OPTICAL_FLOW": 8, "VIOBOT": 9, "MID360": 10, "BSA_SLAM": 11,
}


def p_param_set(params, module: int = 6) -> Dict[str, Any]:
    """写 ROS 参数（PARAMSETTINGS，param_module=6 SEARCHMODIFY）。

    params = [(name, value, type)]，type: 1 INT / 2 LONG / 3 FLOAT / 4 DOUBLE / 5 STRING / 6 BOOLEAN
    参数名使用「按关键字搜索结果」返回的全名，例如
    `/uav_control_main_1/control/location_source`。
    """
    d: Dict[str, Any] = {"param_module": module, "params_num": len(params)}
    for i, (name, value, value_type) in enumerate(params):
        d[f"params[{i}].type"] = value_type
        d[f"params[{i}].param_name"] = name
        d[f"params[{i}].param_value"] = str(value)
    return d


def p_param_search(keyword: str = "location_source", module: int = 5) -> Dict[str, Any]:
    """按关键字搜索 ROS 参数（PARAMSETTINGS，param_module=5 SEARCH）。结果以 110 消息回传。"""
    return {"param_module": module, "params_num": 1,
            "params[0].type": 5, "params[0].param_name": keyword, "params[0].param_value": ""}


def parse_params(payload: Dict[str, Any]) -> Dict[str, Any]:
    """把 PARAMSETTINGS 压平的 `params[i].param_name/value/type` 还原成 dict。"""
    out: Dict[str, Any] = {}
    i = 0
    while f"params[{i}].param_name" in payload:
        name = payload.get(f"params[{i}].param_name")
        value = payload.get(f"params[{i}].param_value")
        typ = payload.get(f"params[{i}].type")
        if name:
            out[str(name)] = {"value": value, "type": typ}
        i += 1
    out["_module"] = payload.get("param_module")
    return out


def parse_location_source(params: Dict[str, Any]) -> Dict[str, Any]:
    """从参数 dict 里取定位源（返回 id 与名字）。"""
    for name, item in params.items():
        if name.endswith("control/location_source"):
            try:
                sid = int(float(item["value"]))
            except (TypeError, ValueError, KeyError):
                continue
            return {"param": name, "id": sid, "name": _LOCATION_SOURCE_ID_NAME.get(sid, str(sid))}
    return {}


_LOCATION_SOURCE_ID_NAME = {v: k for k, v in LOCATION_SOURCE_IDS.items()}


def p_mode_selection(mode: int = 1, select_id=(1,), use_mode: int = 0,
                     is_simulation: bool = False, swarm_num: int = 0,
                     cmd: str = "") -> Dict[str, Any]:
    """MSG 202 ModeSelection。

    mode: 1 UAVBASIC（握手）/ 8 CUSTOMMODE（执行功能脚本）/ 9 REBOOTNX / 10 EXITNX
    use_mode: 0 创建 / 1 删除
    """
    return {"selectId": list(select_id), "mode": mode, "use_mode": use_mode,
            "is_simulation": bool(is_simulation), "swarm_num": swarm_num, "cmd": cmd}


def p_gimbal_control(rpy_mode: int = 1, roll: int = 2, pitch: int = 2, yaw: int = 2,
                     r: float = 0.0, p: float = 0.0, y: float = 0.0,
                     gimbal_id: int = 1) -> Dict[str, Any]:
    """MSG 102 GIMBALCONTROL。

    rpy_mode: 1=manual（配合 roll/pitch/yaw=2 表示角度控制） 2=home（回中）
    roll/pitch/yaw: 0=noCtl 1=velocityCtl 2=angleCtl
    r/p/y: 角度（度）或速度（度/秒），取决于 ControlMode
    """
    return {
        "Id": int(gimbal_id),
        "rpyMode": int(rpy_mode),
        "roll": int(roll),
        "pitch": int(pitch),
        "yaw": int(yaw),
        "rValue": float(r),
        "pValue": float(p),
        "yValue": float(y),
        "focusMode": 1,
        "zoomMode": 1,
    }


def p_gimbal_home(gimbal_id: int = 1) -> Dict[str, Any]:
    """回中：rpyMode=2。"""
    return p_gimbal_control(rpy_mode=2, gimbal_id=gimbal_id)


def p_gimbal_angle(pitch: float = 0.0, roll: float = 0.0, yaw: float = 0.0,
                   gimbal_id: int = 1) -> Dict[str, Any]:
    """固定角度（默认俯仰 0°，即镜头水平）。"""
    return p_gimbal_control(rpy_mode=1, roll=2, pitch=2, yaw=2,
                            r=roll, p=pitch, y=yaw, gimbal_id=gimbal_id)


def parse_gimbal_state(payload: Dict[str, Any]) -> Dict[str, Any]:
    """MSG 4 GIMBALSTATE → 常用字段。"""
    def _f(key):
        try:
            return float(payload.get(key))
        except (TypeError, ValueError):
            return None

    angles = payload.get("imuAngle") or []
    try:
        imu = [float(x) for x in angles]
    except (TypeError, ValueError):
        imu = []
    return {
        "id": payload.get("Id"),
        "mode": payload.get("mode"),
        "recording": payload.get("isRecording"),
        "zoom": _f("zoomVal"),
        "pitch": imu[1] if len(imu) > 1 else None,
        "angles": imu,
    }


def p_script(cmd: str) -> Dict[str, Any]:
    """功能脚本：等同于官方 GCS 点击"功能脚本"按钮。"""
    return p_mode_selection(mode=8, cmd=cmd)


# ---------------------------------------------------------------- 遥测解析
_LOCATION_SOURCES = {
    0: "MOCAP", 1: "T265", 2: "GAZEBO", 3: "FAKE_ODOM", 4: "GPS", 5: "RTK",
    6: "UWB", 7: "VINS", 8: "OPTICAL_FLOW", 9: "VIOBOT", 10: "MID360", 11: "BSA_SLAM",
}

# 线上真实枚举（不是 Struct.hpp 里的旧值）
CONTROL_STATE_NAMES = {0: "INIT", 1: "RC_POS_CONTROL", 2: "COMMAND_CONTROL", 3: "LAND_CONTROL"}


def parse_uav_state(payload: Dict[str, Any]) -> Dict[str, Any]:
    """UAVSTATE(1) JSON → 本软件内部遥测字段。缺失字段保持 None（不伪造）。"""
    import math

    def _get(key, cast=None):
        v = payload.get(key)
        if v is None:
            return None
        try:
            return cast(v) if cast else v
        except (TypeError, ValueError):
            return None

    pos = payload.get("position") or [None, None, None]
    vel = payload.get("velocity") or [None, None, None]
    att = payload.get("attitude") or [None, None, None]

    alt_rel = None
    if isinstance(pos, list) and len(pos) >= 3 and pos[2] is not None:
        alt_rel = float(pos[2])
    speed = None
    if isinstance(vel, list) and len(vel) >= 2 and vel[0] is not None and vel[1] is not None:
        speed = math.hypot(float(vel[0]), float(vel[1]))
    roll = pitch = yaw = None
    if isinstance(att, list) and len(att) >= 3:
        roll = math.degrees(float(att[0])) if att[0] is not None else None
        pitch = math.degrees(float(att[1])) if att[1] is not None else None
        yaw = (math.degrees(float(att[2])) % 360.0) if att[2] is not None else None

    pct = payload.get("battery_percetage")   # 注意官方字段名就是这个拼写
    return {
        "lat": _get("latitude", float),
        "lon": _get("longitude", float),
        "alt_msl": _get("altitude", float),
        "alt_rel": alt_rel,
        "groundspeed": speed,
        "roll": roll,
        "pitch": pitch,
        "yaw": yaw,
        "battery_voltage": _get("battery_state", float),
        "battery_pct": int(round(float(pct) * 100)) if pct is not None else None,
        "satellites": _get("gps_num", int),
        "fix_type": _get("gps_status", int),
        "mode": payload.get("mode"),
        "armed": payload.get("armed"),
        "location_source": _LOCATION_SOURCES.get(_to_int(payload.get("location_source")), str(payload.get("location_source"))),
        "odom_valid": payload.get("odom_valid"),
        "connected": True,
    }


def parse_control_state(payload: Dict[str, Any]) -> Dict[str, Any]:
    cs = _to_int(payload.get("control_state"))
    return {
        "control_state": cs,
        "control_state_name": CONTROL_STATE_NAMES.get(cs, f"UNKNOWN({cs})"),
        "pos_controller": payload.get("pos_controller"),
        "failsafe": payload.get("failsafe"),
    }


def parse_text_info(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "level": _to_int(payload.get("MessageType")) or 0,   # 0 INFO / 1 WARN / 2 ERROR / 3 FATAL
        "message": str(payload.get("Message") or ""),
    }


def parse_heartbeat(payload: Dict[str, Any]) -> Dict[str, Any]:
    """HEARTBEAT(6)：message 形如 "CPUUsage:23.5,CPUTemperature:48.2,rosnode:/xxx,..."."""
    raw = str(payload.get("message") or "")
    info: Dict[str, Any] = {"count": payload.get("count"), "raw": raw, "nodes": [], "cpu": None, "temp": None}
    for part in raw.split(","):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip()
        if k == "CPUUsage":
            info["cpu"] = _float_or_none(v)
        elif k == "CPUTemperature":
            info["temp"] = _float_or_none(v)
        elif k == "rosnode":
            info["nodes"].append(v.strip())
    return info


def scripts_from_params(params: Dict[str, Any]) -> list:
    """从 PARAMSETTINGS(110) 压平的参数里还原机载「功能脚本」按钮表。

    参数名形如 `load_functional_script/btn0/{name,cmd,close_cmd,mode,node_name,detection_cmd,flag}`。
    """
    buttons: Dict[str, Dict[str, Any]] = {}
    for key, value in params.items():
        if not key.startswith("load_functional_script/"):
            continue
        rest = key[len("load_functional_script/"):]
        parts = rest.split("/")
        if len(parts) != 2:
            continue
        btn, field = parts
        buttons.setdefault(btn, {})[field] = value
    out = []
    for btn in sorted(buttons, key=lambda b: (_num_suffix(b), b)):
        item = buttons[btn]
        out.append({
            "key": btn,
            "name": item.get("name") or btn,
            "cmd": item.get("cmd") or "",
            "close_cmd": item.get("close_cmd") or "",
            "mode": item.get("mode"),
            "node_name": item.get("node_name") or "",
        })
    return out


# ---------------------------------------------------------------- 小工具
def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


def _float_or_none(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _num_suffix(name: str) -> int:
    digits = "".join(c for c in name if c.isdigit())
    return int(digits) if digits else 0
