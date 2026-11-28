import time

from app.core.state import FlightState, Telemetry


def _telemetry(lat=30.5728, lon=104.0668, ts=None):
    return Telemetry(ts=ts or time.time(), connected=True, lat=lat, lon=lon, alt_rel=5.0,
                     battery_pct=80, battery_voltage=25.0, satellites=12, fix_type=3,
                     mode="AUTO.MISSION", armed=True)


def test_home_is_first_valid_fix():
    st = FlightState()
    st.update_telemetry(_telemetry(lat=0.0, lon=0.0))   # 无效定位
    assert st.home_lat is None
    st.update_telemetry(_telemetry(lat=30.5728, lon=104.0668))
    assert st.home_lat == 30.5728 and st.home_lon == 104.0668
    st.update_telemetry(_telemetry(lat=30.5738, lon=104.0668))
    assert st.home_lat == 30.5728  # home 不随移动改变


def test_distance_from_home():
    st = FlightState()
    st.update_telemetry(_telemetry(lat=0.0, lon=0.0))
    # 手动设置起飞点（模拟首次有效定位后移动）
    st.home_lat, st.home_lon = 30.5728, 104.0668
    st.update_telemetry(_telemetry(lat=30.5738, lon=104.0668))
    snap = st.snapshot()
    assert snap["distance_from_home_m"] is not None
    assert 100 < snap["distance_from_home_m"] < 120


def test_alerts_trimmed():
    st = FlightState()
    for i in range(60):
        st.add_alert("warn", f"a{i}")
    assert len(st.alerts) == 50
    assert st.alerts[-1]["message"] == "a59"


def test_link_lost():
    st = FlightState()
    st.update_telemetry(_telemetry())
    assert st.snapshot()["telemetry"]["connected"] is True
    st.link_lost()
    assert st.snapshot()["telemetry"]["connected"] is False


def test_video_status_update():
    st = FlightState()
    st.update_video(state="playing", fps=25.0, frames=10)
    st.mark_frame()
    v = st.snapshot()["video"]
    assert v["state"] == "playing"
    assert v["frames"] == 11
    assert v["last_frame_ts"] > 0
