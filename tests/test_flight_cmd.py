"""悬停/降落安全校验（纯函数）。"""
from app.core.flight_cmd import check_flight_command, control_state_name


def test_reject_when_not_prometheus():
    assert "官方协议" in check_flight_command("hover", "mavlink", True, True, "COMMAND_CONTROL")


def test_reject_when_disconnected():
    assert "未连接" in check_flight_command("land", "prometheus", False, True, "COMMAND_CONTROL")


def test_reject_when_not_armed():
    reason = check_flight_command("hover", "prometheus", True, False, "COMMAND_CONTROL")
    assert "未解锁" in reason and "SWA" in reason


def test_reject_when_not_command_control():
    reason = check_flight_command("hover", "prometheus", True, True, "RC_POS_CONTROL")
    assert "SWB" in reason and "COMMAND_CONTROL" in reason


def test_land_hint_swd_when_rc_control():
    reason = check_flight_command("land", "prometheus", True, True, 1)
    assert "SWD" in reason


def test_allow_hover_and_land():
    assert check_flight_command("hover", "prometheus", True, True, "COMMAND_CONTROL") is None
    assert check_flight_command("land", "prometheus", True, True, 2) is None


def test_control_state_name():
    assert control_state_name(0) == "INIT"
    assert control_state_name(2) == "COMMAND_CONTROL"
    assert control_state_name("COMMAND_CONTROL") == "COMMAND_CONTROL"


def test_takeoff_requires_valid_position_gps():
    reason = check_flight_command("takeoff", "prometheus", True, False, "INIT",
                                  battery_pct=80, location_source="GPS",
                                  fix_type=0, satellites=0)
    assert "定位未就绪" in reason


def test_takeoff_rejected_when_armed():
    reason = check_flight_command("takeoff", "prometheus", True, True, "COMMAND_CONTROL",
                                  battery_pct=80, location_source="GPS",
                                  fix_type=3, satellites=10)
    assert "已解锁" in reason


def test_takeoff_rejected_low_battery():
    reason = check_flight_command("takeoff", "prometheus", True, False, "INIT",
                                  battery_pct=20, location_source="GPS",
                                  fix_type=3, satellites=10)
    assert "电量" in reason


def test_takeoff_allowed_with_gps_fix():
    assert check_flight_command("takeoff", "prometheus", True, False, "INIT",
                                battery_pct=80, location_source="GPS",
                                fix_type=3, satellites=10) is None


def test_takeoff_allowed_with_odom_valid():
    assert check_flight_command("takeoff", "prometheus", True, False, "INIT",
                                battery_pct=80, location_source="MID360",
                                odom_valid=True) is None


def test_takeoff_rejected_when_odom_invalid_vision():
    reason = check_flight_command("takeoff", "prometheus", True, False, "INIT",
                                  battery_pct=80, location_source="MID360",
                                  odom_valid=False)
    assert "定位未就绪" in reason


def test_takeoff_rejected_in_land_control():
    reason = check_flight_command("takeoff", "prometheus", True, False, "LAND_CONTROL",
                                  battery_pct=80, location_source="GPS",
                                  fix_type=3, satellites=10)
    assert "降落" in reason


def test_position_ready_rules():
    from app.core.flight_cmd import position_ready
    assert position_ready("GPS", 3, 6, None) is True
    assert position_ready("GPS", 2, 20, None) is False
    assert position_ready("GPS", 3, 5, None) is False
    assert position_ready("MID360", 0, 0, True) is True
    assert position_ready("MID360", 0, 0, False) is False
