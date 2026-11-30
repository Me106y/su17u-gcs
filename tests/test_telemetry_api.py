"""遥测查询 API 的纯函数测试。"""
from app.service import telemetry_api as T


def _snap(**tel):
    base = {"ts": 0.0, "connected": False, "lat": None, "lon": None,
            "alt_rel": None, "alt_msl": None, "battery_pct": -1,
            "battery_voltage": 0.0, "satellites": 0, "fix_type": 0,
            "mode": "UNKNOWN", "armed": False, "location_source": None}
    base.update(tel)
    return {"telemetry": base}


def test_battery_disconnected():
    p = T.battery_payload(_snap())
    assert p["ok"] is True and p["connected"] is False
    assert p["battery_pct"] is None and p["battery_voltage"] is None
    assert "未上电" in p["note"]


def test_battery_values_and_low_flag():
    p = T.battery_payload(_snap(connected=True, battery_pct=31, battery_voltage=22.3, ts=1.0), 40)
    assert p["battery_pct"] == 31
    assert p["battery_voltage"] == 22.3
    assert p["low_battery"] is True
    assert T.battery_payload(_snap(connected=True, battery_pct=80), 40)["low_battery"] is False


def test_position_with_gps_fix():
    p = T.position_payload(_snap(connected=True, lat=30.785259, lon=103.861031, alt_rel=1.2,
                                 location_source="GPS", satellites=12, fix_type=3))
    assert p["lat"] == 30.785259 and p["lon"] == 103.861031
    assert p["gps"]["ready"] is True
    assert p["note"] == ""


def test_position_no_fix_warns():
    p = T.position_payload(_snap(connected=True, lat=30.785259, lon=103.861031,
                                 location_source="GPS", satellites=0, fix_type=0))
    assert p["gps"]["ready"] is False
    assert "无卫星" in p["note"]


def test_position_disconnected():
    p = T.position_payload(_snap())
    assert p["lat"] is None and "未上电" in p["note"]


def test_altitude_payload():
    p = T.altitude_payload(_snap(connected=True, alt_rel=2.5, alt_msl=501.3))
    assert p["alt_rel_m"] == 2.5 and p["alt_msl_m"] == 501.3
    assert T.altitude_payload(_snap())["alt_rel_m"] is None
