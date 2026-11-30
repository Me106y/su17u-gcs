import json
import struct

import pytest

from app.link import prom_protocol as proto


def test_crc16_arc_known_value():
    assert proto.crc16_arc(b"123456789") == 0xBB3D


def test_roundtrip_all_message_types():
    payloads = {
        proto.MsgId.UAVCOMMAND: proto.p_lat_lon_alt(30.5728, 104.0668, 5.0),
        proto.MsgId.MODESELECTION: proto.p_mode_selection(mode=8, cmd="/home/amov/x.sh"),
        proto.MsgId.UAVSETUP: {"cmd": 1, "arming": False, "px4_mode": "OFFBOARD", "control_state": ""},
        proto.MsgId.TEXTINFO: {"sec": 1, "MessageType": 2, "Message": "hello"},
    }
    for mid, payload in payloads.items():
        frame = proto.encode(mid, payload, robot_id=1)
        got_mid, got_sid, got_payload = proto.decode(frame)
        assert got_mid == mid
        assert got_sid == 1
        assert got_payload == payload


def test_frame_layout():
    frame = proto.encode(proto.MsgId.UAVSTATE, {"a": 1}, robot_id=1)
    assert frame[0:2] == b"am"
    plen = struct.unpack("<I", frame[2:6])[0]
    assert plen == len(b'{"a":1}')
    assert frame[6] == proto.MsgId.UAVSTATE
    assert len(frame) == 10 + plen
    assert struct.unpack("<H", frame[-2:])[0] == proto.crc16_arc(frame[:-2])


def test_decode_rejects_bad_magic():
    frame = bytearray(proto.encode(proto.MsgId.UAVSTATE, {"a": 1}))
    frame[0] = 0x00
    with pytest.raises(proto.ProtocolError):
        proto.decode(bytes(frame))


def test_decode_rejects_bad_crc():
    frame = bytearray(proto.encode(proto.MsgId.UAVSTATE, {"a": 1}))
    frame[-1] ^= 0xFF
    with pytest.raises(proto.ProtocolError):
        proto.decode(bytes(frame))


def test_decode_rejects_truncated():
    frame = proto.encode(proto.MsgId.UAVSTATE, {"a": 1})
    with pytest.raises(proto.ProtocolError):
        proto.decode(frame[:8])


def test_parse_uav_state():
    payload = {
        "secs": 1, "nsecs": 0, "uav_id": 1, "location_source": 4,
        "mode": "OFFBOARD", "connected": True, "armed": True, "odom_valid": True,
        "gps_status": 3, "gps_num": 12, "latitude": 30.5, "longitude": 104.0, "altitude": 505.0,
        "position": [1.0, 2.0, 5.0], "velocity": [3.0, 4.0, 0.0],
        "attitude": [0.0, 0.0, 1.5707963],
        "battery_state": 25.2, "battery_percetage": 0.8,
    }
    st = proto.parse_uav_state(payload)
    assert st["lat"] == 30.5 and st["lon"] == 104.0
    assert st["alt_rel"] == 5.0 and st["alt_msl"] == 505.0
    assert abs(st["groundspeed"] - 5.0) < 1e-6      # hypot(3,4)
    assert abs(st["yaw"] - 90.0) < 1e-3
    assert st["battery_pct"] == 80
    assert st["satellites"] == 12 and st["fix_type"] == 3
    assert st["location_source"] == "GPS"


def test_parse_uav_state_missing_fields_are_none():
    st = proto.parse_uav_state({})
    assert st["lat"] is None and st["lon"] is None
    assert st["battery_pct"] is None
    assert st["groundspeed"] is None


def test_parse_control_state_real_enum():
    cs = proto.parse_control_state({"uav_id": 1, "control_state": 2, "pos_controller": 1, "failsafe": False})
    assert cs["control_state"] == 2
    assert cs["control_state_name"] == "COMMAND_CONTROL"


def test_parse_text_info_and_heartbeat():
    ti = proto.parse_text_info({"MessageType": 2, "Message": "boom"})
    assert ti == {"level": 2, "message": "boom"}
    hb = proto.parse_heartbeat({"count": 7, "message": "CPUUsage:23.5,CPUTemperature:48.2,rosnode:/a,rosnode:/b"})
    assert hb["cpu"] == 23.5 and hb["temp"] == 48.2
    assert hb["nodes"] == ["/a", "/b"]


def test_scripts_from_params():
    params = {
        "load_functional_script/btn0/name": "SU17_视觉定位",
        "load_functional_script/btn0/cmd": "/home/amov/su17_experiment/scripts/bsa_slam_output.sh",
        "load_functional_script/btn1/name": "SU17_MID360定位",
        "load_functional_script/btn1/cmd": "/home/amov/su17_experiment/scripts/mid360_output.sh",
        "other_param": 1,
    }
    scripts = proto.scripts_from_params(params)
    assert len(scripts) == 2
    assert scripts[0]["name"] == "SU17_视觉定位"
    assert scripts[1]["cmd"].endswith("mid360_output.sh")


def test_target_command_is_lat_lon_alt_move():
    p = proto.p_lat_lon_alt(30.5, 104.0, 5.0)
    assert p["Agent_CMD"] == 4       # Move
    assert p["Move_mode"] == 8       # LAT_LON_ALT
    assert p["latitude"] == 30.5 and p["longitude"] == 104.0
    # 绝不允许出现 1(Init)/3(Land) 这类危险指令被构造出来
    assert p["Agent_CMD"] not in (1, 3)


def test_cross_check_with_reference_implementation():
    """与独立参考实现（tools/prom_protocol.py）逐字节对拍（对应 PRD AC-14 的离线部分）。"""
    from tools import prom_protocol as ref

    cases = [
        (proto.MsgId.UAVCOMMAND, proto.p_lat_lon_alt(30.5728, 104.0668, 5.0)),
        (proto.MsgId.MODESELECTION, proto.p_script("/home/amov/x.sh")),
        (proto.MsgId.HEARTBEAT, {"count": 1, "message": "CPUUsage:1"}),
    ]
    for mid, payload in cases:
        ours = proto.encode(mid, payload, robot_id=1)
        theirs = ref.encode(mid, payload, robot_id=1)
        assert ours == theirs, f"frame mismatch for msg {mid}"
        assert proto.decode(ours) == ref.decode(theirs)

def test_param_set_and_parse_roundtrip():
    payload = proto.p_param_set([("/uav_control_main_1/control/location_source", 4, 1)])
    assert payload["param_module"] == 6
    assert payload["params[0].param_name"].endswith("location_source")
    assert payload["params[0].param_value"] == "4"
    flat = proto.parse_params({"param_module": 6, "params_num": 1,
                               "params[0].param_name": "/uav_control_main_1/control/location_source",
                               "params[0].param_value": "10", "params[0].type": 1})
    loc = proto.parse_location_source(flat)
    assert loc["id"] == 10 and loc["name"] == "MID360"


def test_location_source_enum():
    assert proto.LOCATION_SOURCE_IDS["GPS"] == 4
    assert proto.LOCATION_SOURCE_IDS["MID360"] == 10
    assert proto.LOCATION_SOURCE_IDS["BSA_SLAM"] == 11


def test_gimbal_control_payload():
    home = proto.p_gimbal_home()
    assert home["rpyMode"] == 2 and home["Id"] == 1
    hold = proto.p_gimbal_angle(pitch=0)
    assert hold["rpyMode"] == 1
    assert hold["roll"] == hold["pitch"] == hold["yaw"] == 2   # angleCtl
    assert hold["pValue"] == 0.0


def test_parse_gimbal_state():
    st = proto.parse_gimbal_state({"Id": 1, "mode": 5, "isRecording": False, "zoomVal": 1.0,
                                   "imuAngle": [0.0, -12.5, 90.0]})
    assert st["mode"] == 5
    assert st["pitch"] == -12.5
    assert st["angles"] == [0.0, -12.5, 90.0]



def test_hover_and_land_payloads():
    hover = proto.p_hover_current()
    assert hover["Agent_CMD"] == 2
    land = proto.p_land()
    assert land["Agent_CMD"] == 3
    assert "Move_mode" in land and "Command_ID" in land
