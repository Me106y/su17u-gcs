"""遥控器档位解析（纯函数）。"""
from app.link.rc_monitor import (DEFAULT_CHANNELS, build_rc_snapshot,
                                 decode_int_param, switch_position)


def test_switch_position_thresholds():
    assert switch_position(1000) == "最上"
    assert switch_position(1100) == "最上"
    assert switch_position(1500) == "中间"
    assert switch_position(1900) == "最下"
    assert switch_position(2000) == "最下"
    assert switch_position(None) == "--"
    assert switch_position(0) == "--"


def test_decode_int_param_both_forms():
    import struct
    bits = struct.unpack("<f", struct.pack("<i", 6))[0]
    assert decode_int_param(bits) == 6
    assert decode_int_param(6.0) == 6
    assert decode_int_param(0) == 0
    assert decode_int_param(None) is None


def test_build_rc_snapshot_positions():
    channels = [1500] * 4 + [1000, 1500, 2000, 1000] + [1500] * 8
    snap = build_rc_snapshot(channels, DEFAULT_CHANNELS)
    sw = snap["switches"]
    assert sw["SWA"]["position"] == "最上"
    assert sw["SWB"]["position"] == "中间"
    assert sw["SWC"]["position"] == "最下"
    assert sw["SWD"]["position"] == "最上"
    assert sw["SWC"]["meaning"] == "紧急停桨！"
    assert len(snap["channels"]) == 16


def test_build_rc_snapshot_custom_mapping():
    channels = [1500] * 9
    channels[5] = 2000
    snap = build_rc_snapshot(channels, {"SWA": 6, "SWB": 6, "SWC": 6, "SWD": 6})
    assert all(sw["position"] == "最下" for sw in snap["switches"].values())


def test_build_rc_snapshot_disconnected_channel_missing():
    snap = build_rc_snapshot([1000, 1500], DEFAULT_CHANNELS)
    assert snap["switches"]["SWA"]["pwm"] is None
    assert snap["switches"]["SWA"]["position"] == "--"
