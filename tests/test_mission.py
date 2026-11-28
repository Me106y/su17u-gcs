import time

import pytest

from app.config import Config
from app.core.mission import (
    MissionTarget,
    build_mission_items,
    distance_to_target,
    validate_target,
)


def _snap(connected=True, fix=3, sats=12, pct=80, home=(30.5728, 104.0668),
          lat=30.5728, lon=104.0668):
    return {
        "home": {"lat": home[0], "lon": home[1]},
        "telemetry": {"connected": connected, "fix_type": fix, "satellites": sats,
                      "battery_pct": pct, "lat": lat, "lon": lon},
    }


def test_valid_target_passes():
    cfg = Config()
    tgt = MissionTarget(lat=30.5738, lon=104.0668, alt_rel=5.0, speed=3.0)
    chk = validate_target(cfg, _snap(), tgt, checklist_ok=True)
    assert chk.ok, chk.reasons


def test_reject_beyond_300m():
    cfg = Config()
    # 约 500m 北
    tgt = MissionTarget(lat=30.5728 + 0.0045, lon=104.0668)
    chk = validate_target(cfg, _snap(), tgt, checklist_ok=True)
    assert not chk.ok
    assert any("超过" in r for r in chk.reasons)


def test_reject_no_checklist():
    chk = validate_target(Config(), _snap(), MissionTarget(30.5738, 104.0668), checklist_ok=False)
    assert not chk.ok
    assert any("清单" in r for r in chk.reasons)


def test_reject_low_battery():
    chk = validate_target(Config(), _snap(pct=30), MissionTarget(30.5738, 104.0668), checklist_ok=True)
    assert not chk.ok
    assert any("电量" in r for r in chk.reasons)


def test_reject_no_gps_fix():
    chk = validate_target(Config(), _snap(fix=1, sats=4), MissionTarget(30.5738, 104.0668), checklist_ok=True)
    assert not chk.ok
    assert any("GPS" in r for r in chk.reasons)


def test_reject_not_connected_and_no_home():
    snap = _snap(connected=False, home=(None, None))
    chk = validate_target(Config(), snap, MissionTarget(30.5738, 104.0668), checklist_ok=True)
    assert not chk.ok
    assert any("未连接" in r for r in chk.reasons)
    assert any("起飞点" in r for r in chk.reasons)


def test_reject_altitude_and_speed_range():
    chk = validate_target(Config(), _snap(), MissionTarget(30.5738, 104.0668, alt_rel=0.2), checklist_ok=True)
    assert not chk.ok and any("高度" in r for r in chk.reasons)
    chk = validate_target(Config(), _snap(), MissionTarget(30.5738, 104.0668, speed=9.0), checklist_ok=True)
    assert not chk.ok and any("速度" in r for r in chk.reasons)


def test_build_mission_items_encoding():
    items = build_mission_items(MissionTarget(lat=30.5738, lon=104.0668, alt_rel=6.0, speed=2.5))
    assert len(items) == 1
    it = items[0]
    assert it["seq"] == 0
    assert it["frame"] == 6          # GLOBAL_RELATIVE_ALT_INT
    assert it["command"] == 16       # NAV_WAYPOINT
    assert it["x"] == 305738000
    assert it["y"] == 1040668000
    assert it["z"] == 6.0
    assert it["speed"] == 2.5


def test_distance_to_target():
    tgt = MissionTarget(lat=30.5738, lon=104.0668)
    d = distance_to_target(tgt, _snap())
    assert d is not None and 100 < d < 120


def test_estimate_eta():
    from app.core.mission import estimate_eta_s

    assert estimate_eta_s(100.0, 5.0) == 20.0
    assert estimate_eta_s(None, 5.0) is None
    assert estimate_eta_s(100.0, 0.0) is None

def test_video_url_validation_is_pure_logic():
    # 只测地址校验规则（不启动 Qt 服务）
    def valid(url: str) -> bool:
        return bool(url) and url.strip().lower().startswith("rtsp://")

    assert valid("rtsp://192.168.1.99:1234/test.sdp")
    assert not valid("http://x/y.mp4")
    assert not valid("")