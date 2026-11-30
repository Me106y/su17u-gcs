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
