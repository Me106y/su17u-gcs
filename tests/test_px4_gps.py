"""PX4 参数位模式与 GPS 参数计划（纯函数，不接触硬件）。"""
import struct

from app.link.px4_link import (EKF2_AID_MASK_GPS, EKF2_AID_MASK_VISION, EKF2_HGT_MODE_GPS,
                               EKF2_HGT_MODE_VISION, GPS_1_CONFIG_ON, as_float, as_int,
                               build_gps_plan, decode_int_param)


def test_int_bit_pattern_roundtrip():
    for v in (0, 1, 3, 24, 25, 511, 115200, 921600, -1):
        assert as_int(as_float(v)) == v


def test_px4_style_float_matches_known_values():
    # 实测：EKF2_AID_MASK=24 的线上 float 值为 3.363116314379561e-44
    assert abs(as_float(24) - 3.363116314379561e-44) < 1e-50
    assert abs(as_float(3) - 4.203895392974451e-45) < 1e-51


def test_plan_gps_from_current_vision_config():
    # 实测现状：GPS_1_CONFIG=0, AID_MASK=24(vision), HGT_MODE=3(vision)
    current = {
        "GPS_1_CONFIG": as_float(0),
        "GPS_1_GNSS": as_float(0),
        "EKF2_AID_MASK": as_float(24),
        "EKF2_HGT_MODE": as_float(3),
    }
    plan = build_gps_plan(current, "gps")
    changes = dict(plan.changes)
    assert changes["GPS_1_CONFIG"] == 201          # "GPS 1" 串口
    assert changes["EKF2_AID_MASK"] == 1           # 仅 GPS
    assert changes["EKF2_HGT_MODE"] == 1           # 高度源 = GPS（不是 2！）


def test_hgt_mode_constants_match_px4():
    # PX4: 0 Baro / 1 GPS / 2 Range / 3 Vision
    assert EKF2_HGT_MODE_GPS == 1
    assert EKF2_HGT_MODE_VISION == 3


def test_plan_gps_with_flow():
    current = {"GPS_1_CONFIG": as_float(201), "GPS_1_GNSS": as_float(7),
               "EKF2_AID_MASK": as_float(1), "EKF2_HGT_MODE": as_float(1)}
    plan = build_gps_plan(current, "gps", with_flow=True)
    assert dict(plan.changes)["EKF2_AID_MASK"] == 3   # GPS + 光流


def test_plan_gps_noop_when_already_gps():
    current = {
        "GPS_1_CONFIG": as_float(201),
        "GPS_1_GNSS": as_float(7),
        "EKF2_AID_MASK": as_float(1),
        "EKF2_HGT_MODE": as_float(1),
    }
    plan = build_gps_plan(current, "gps")
    assert plan.changes == []


def test_plan_vision_restores_radar_config():
    current = {
        "GPS_1_CONFIG": as_float(201),
        "EKF2_AID_MASK": as_float(1),
        "EKF2_HGT_MODE": as_float(1),
    }
    plan = build_gps_plan(current, "vision")
    changes = dict(plan.changes)
    assert changes["EKF2_AID_MASK"] == EKF2_AID_MASK_VISION
    assert changes["EKF2_HGT_MODE"] == EKF2_HGT_MODE_VISION


def test_plan_driver_only_enables_gps_driver():
    current = {"GPS_1_CONFIG": as_float(0), "GPS_1_GNSS": as_float(0),
               "EKF2_AID_MASK": as_float(24), "EKF2_HGT_MODE": as_float(3)}
    plan = build_gps_plan(current, "driver")
    changes = dict(plan.changes)
    assert changes == {"GPS_1_CONFIG": 201, "GPS_1_GNSS": 7}
    assert "EKF2_AID_MASK" not in changes and "EKF2_HGT_MODE" not in changes

def test_decode_int_param_handles_both_formats():
    # float 位模式（PX4 回读整型参数的常见形式）
    assert decode_int_param(as_float(24)) == 24
    assert decode_int_param(as_float(115200)) == 115200
    # 数值形式（实测 GPS_1_CONFIG 写入后回读为 1.0）
    assert decode_int_param(1.0) == 1
    assert decode_int_param(0.0) == 0
    assert decode_int_param(None) is None
