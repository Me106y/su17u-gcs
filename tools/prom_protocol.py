#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prometheus 地面站 <-> 机载端 协议参考实现（Python 3.8+）
依据：amov-lab/Prometheus main 分支
      Modules/communication/shard/include/{communication.hpp,Struct.hpp}
      + libcommunication_x86_64.so 反汇编（encodeMsg/decodeMsg/checksum/connectToDrone）

帧格式（全部小端）:
  off 0  : 'a' 'm'                     magic  0x61 0x6D
  off 2  : uint32 payload_len          JSON 载荷字节数 (不含头部/crc)
  off 6  : uint8  msg_id               见 MsgId
  off 7  : int8   sender_id            ROBOT_ID；UGV 为负值
  off 8  : char[payload_len] payload   UTF-8 JSON (nlohmann::json::dump(-1))
  off 8+n: uint16 crc16/ARC            覆盖 [0, 8+payload_len) 全部字节
  总长 = 10 + payload_len
"""
import json
import struct
import zlib

MAGIC = b"am"
HEADER_LEN = 8      # magic(2) + len(4) + msg_id(1) + sender_id(1)
TAIL_LEN = 2        # crc16
BUF_LEN = 1024 * 1024
MAX_PAYLOAD = BUF_LEN - 10

# ---------------------------------------------------------------- MsgId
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
    # 旧版 rviz(UDP 8890) 数据类 ID，见已删除的 ego_planner_swarm_topic.hpp
    RV_POINTCLOUD2 = 220
    RV_TF = 222
    RV_TRAJECTORY = 224
    RV_UAVMESH = 225


# ---------------------------------------------------------------- CRC
_CRC16_ARC_TAB = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0xA001 if _c & 1 else _c >> 1
    _CRC16_ARC_TAB.append(_c)


def crc16_arc(data: bytes) -> int:
    """CRC-16/ARC (poly 0x8005 reflected -> 0xA001, init 0x0000, xorout 0x0000).
    对照 libcommunication: CRC::Calculate<uint16_t,16>(buf,len,CRC::CRC_16_ARC())
    校验值: crc16_arc(b"123456789") == 0xBB3D"""
    crc = 0
    for b in data:
        crc = (crc >> 8) ^ _CRC16_ARC_TAB[(crc ^ b) & 0xFF]
    return crc


# ---------------------------------------------------------------- 编码/解码
def encode(msg_id: int, payload: dict, robot_id: int = 1) -> bytes:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_PAYLOAD:
        raise ValueError("payload too large: %d" % len(body))
    head = MAGIC + struct.pack("<IBb", len(body), msg_id & 0xFF,
                               struct.unpack("<b", struct.pack("<B", robot_id & 0xFF))[0])
    frame = head + body
    return frame + struct.pack("<H", crc16_arc(frame))


def decode(frame: bytes):
    """返回 (msg_id, sender_id, payload_dict)；校验失败抛 ProtocolError。"""
    if len(frame) < HEADER_LEN + TAIL_LEN:
        raise ProtocolError("frame too short: %d" % len(frame))
    if frame[0:2] != MAGIC:
        raise ProtocolError("bad magic: %r" % frame[0:2])
    plen, msg_id, sid = struct.unpack("<IBb", frame[2:8])
    need = HEADER_LEN + plen + TAIL_LEN
    if len(frame) < need:
        raise ProtocolError("truncated: need %d got %d" % (need, len(frame)))
    body = frame[HEADER_LEN:HEADER_LEN + plen]
    (crc,) = struct.unpack("<H", frame[HEADER_LEN + plen:HEADER_LEN + plen + TAIL_LEN])
    calc = crc16_arc(frame[:HEADER_LEN + plen])
    if crc != calc:
        raise ProtocolError("crc mismatch: 0x%04X != 0x%04X" % (crc, calc))
    try:
        payload = json.loads(body.decode("utf-8")) if plen else {}
    except Exception as e:                       # 载荷非 JSON（如图片/chunk）
        payload = {"_raw": body}
    return msg_id, sid, payload


class ProtocolError(Exception):
    pass


# ---------------------------------------------------------------- 常用载荷构造
def p_uav_command(agent_cmd=4, move_mode=0, pos=(0.0, 0.0, 1.5), vel=(0.0, 0.0, 0.0),
                  acc=(0.0, 0.0, 0.0), yaw=0.0, yaw_rate_mode=False, yaw_rate=0.0,
                  att=(0.0, 0.0, 0.0, 1.0), control_level=0, command_id=1,
                  secs=0, nsecs=0):
    """MSG 108 UAVCommand。
    agent_cmd: 1 Init_Pos_Hover / 2 Current_Pos_Hover / 3 Land / 4 Move / 5 User_Mode
    move_mode: 0 XYZ_POS / 1 XY_VEL_Z_POS / 2 XYZ_VEL / 3 XYZ_POS_BODY /
               4 XYZ_VEL_BODY / 5 XY_VEL_Z_POS_BODY / 6 TRAJECTORY /
               7 XYZ_ATT / 8 LAT_LON_ALT
    control_level: 0 DEFAULT / 1 ABSOLUTE / 2 EXIT_ABSOLUTE
    """
    return {
        "secs": secs, "nsecs": nsecs,
        "Agent_CMD": agent_cmd, "Control_Level": control_level,
        "Move_mode": move_mode,
        "position_ref": list(pos) + [0.0] * (3 - len(pos)),
        "velocity_ref": list(vel),
        "acceleration_ref": list(acc),
        "yaw_ref": yaw, "Yaw_Rate_Mode": bool(yaw_rate_mode), "yaw_rate_ref": yaw_rate,
        "att_ref": list(att),
        "latitude": 0.0, "longitude": 0.0, "altitude": 0.0,
        "Command_ID": command_id,
        "topic_name": "",
    }


def p_uav_setup(cmd, arming=False, px4_mode="", control_state=""):
    """MSG 109 UAVSetup。cmd: 0 ARMING / 1 SET_PX4_MODE / 2 REBOOT_PX4 / 3 SET_CONTROL_MODE"""
    return {"cmd": cmd, "arming": bool(arming), "px4_mode": px4_mode,
            "control_state": control_state, "topic_name": ""}


def p_mode_selection(mode=1, select_id=(1,), use_mode=0, is_simulation=False,
                     swarm_num=0, cmd=""):
    """MSG 202 ModeSelection。
    mode: 1 UAVBASIC / 2 UGVBASIC / 3 SWARMCONTROL / 4 AUTONOMOUSLANDING /
          5 OBJECTTRACKING / 6 EGOPLANNER / 7 TRAJECTOYCONTROL / 8 CUSTOMMODE /
          9 REBOOTNX / 10 EXITNX
    use_mode: 0 创建 / 1 删除
    """
    return {"selectId": list(select_id), "mode": mode, "use_mode": use_mode,
            "is_simulation": bool(is_simulation), "swarm_num": swarm_num, "cmd": cmd}


def p_goal(x, y, z, qx=0.0, qy=0.0, qz=0.0, qw=1.0, seq=0, frame_id="world"):
    """MSG 255 Goal —— 即地面站 3D 界面的 2D Nav Goal（旧版固件有效）。"""
    return {"seq": seq, "frame_id": frame_id,
            "position_x": float(x), "position_y": float(y), "position_z": float(z),
            "orientation_x": float(qx), "orientation_y": float(qy),
            "orientation_z": float(qz), "orientation_w": float(qw)}


def p_params_search(keyword, module=5):
    """MSG 110 ParamSettings，params 为空 + 指定 param_module 表示“查询/加载”。
    module: 1 UAVCONTROL / 2 UAVCOMMUNICATION / 3 SWARMCONTROL /
            4 UAVCOMMANDPUB / 5 SEARCH / 6 SEARCHMODIFY
    查询结果以同样 110 消息回传 UDP。"""
    return {"param_module": module, "params_num": 0}


def p_params_set(params, module=6):
    """MSG 110 写参数。params = [(name, value_str, type)]  type: 1 INT 2 LONG 3 FLOAT 4 DOUBLE 5 STRING 6 BOOLEAN"""
    d = {"param_module": module, "params_num": len(params)}
    for i, (name, value, typ) in enumerate(params):
        d["params[%d].type" % i] = typ
        d["params[%d].param_name" % i] = name
        d["params[%d].param_value" % i] = str(value)
    return d


def p_custom_data(datas):
    """MSG 113 CustomDataSegment_1。datas = [(name, type, value_str)]
    type: 1 INTEGER 2 BOOLEAN 3 FLOAT 4 DOUBLE 5 STRING"""
    d = {"datas_num": len(datas)}
    for i, (name, typ, value) in enumerate(datas):
        d["name[%d]" % i] = name
        d["type[%d]" % i] = typ
        d["value[%d]" % i] = str(value)
    return d


# ---------------------------------------------------------------- 自测
if __name__ == "__main__":
    assert crc16_arc(b"123456789") == 0xBB3D, hex(crc16_arc(b"123456789"))
    f = encode(MsgId.UAVCOMMAND, p_uav_command(pos=(1, 2, 3), yaw=1.57), robot_id=1)
    mid, sid, pl = decode(f)
    assert (mid, sid) == (108, 1)
    assert pl["position_ref"] == [1, 2, 3] and abs(pl["yaw_ref"] - 1.57) < 1e-9
    print("frame len=%d, head=%s" % (len(f), f[:8].hex()))
    print("json  =", json.dumps(pl, ensure_ascii=False)[:120], "...")
    print("OK: crc16/arc + 帧编解码自测通过")
