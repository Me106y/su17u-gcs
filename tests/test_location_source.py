"""定位源预设（与官方 GCS 一致）。"""
import pytest

from app.core import location_source as loc


def test_presets_have_required_px4_keys():
    for name, preset_ in loc.PRESETS.items():
        assert preset_["id"] >= 0
        for key in ("EKF2_AID_MASK", "EKF2_HGT_MODE", "COM_ARM_WO_GPS", "GPS_1_CONFIG"):
            assert key in preset_["px4"], (name, key)


def test_lookup_by_name_and_id():
    assert loc.preset("gps")[0] == "GPS"
    assert loc.preset("MID360")[0] == "MID360"
    assert loc.preset(10)[0] == "MID360"
    assert loc.preset(4)[0] == "GPS"
    assert loc.preset("nope") == (None, None)


def test_ros_param_writes_include_px4_and_enable_flag():
    writes = loc.ros_param_writes("GPS")
    names = [w[0] for w in writes]
    assert "/uav_control_main_1/control/location_source" in names
    assert "/uav_control_main_1/px4_params/GPS_1_CONFIG" in names
    assert "/uav_control_main_1/px4_params/EKF2_AID_MASK" in names
    assert names[-1] == "/uav_control_main_1/enable_px4_params_load"
    assert writes[-1][1] == "true"


def test_gps_preset_matches_verified_px4_values():
    p = loc.PRESETS["GPS"]["px4"]
    assert p["EKF2_AID_MASK"] == 1
    assert p["EKF2_HGT_MODE"] == 1
    assert p["GPS_1_CONFIG"] == 201


def test_mid360_preset_matches_verified_px4_values():
    p = loc.PRESETS["MID360"]["px4"]
    assert p["EKF2_AID_MASK"] == 24
    assert p["EKF2_HGT_MODE"] == 3
    assert p["GPS_1_CONFIG"] == 0


def test_unknown_source_raises():
    with pytest.raises(ValueError):
        loc.ros_param_writes("UFO")
