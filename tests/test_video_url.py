"""视频流地址拼装（纯函数）。"""
import pytest

from app.core.video_url import (DRONE_ALIASES, VideoUrlError, build_rtsp_url,
                                normalize_suffix, resolve_drone)


def test_default_url():
    assert build_rtsp_url() == "rtsp://192.168.1.99:1234/test.sdp"


def test_alias_resolution():
    assert resolve_drone("gimbal") == "192.168.1.99"
    assert resolve_drone("aircraft") == "192.168.1.88"
    assert resolve_drone("192.168.1.88") == "192.168.1.88"
    assert resolve_drone("GIMBAL") == "192.168.1.99"


def test_suffix_normalization():
    assert normalize_suffix("test.sdp") == "/test.sdp"
    assert normalize_suffix("/stream1.sdp") == "/stream1.sdp"
    assert normalize_suffix("") == "/test.sdp"


def test_build_with_drone_and_suffix():
    assert build_rtsp_url("aircraft", "stream1.sdp", 8554) == "rtsp://192.168.1.88:8554/stream1.sdp"
    assert build_rtsp_url("192.168.1.99", "/test.sdp") == "rtsp://192.168.1.99:1234/test.sdp"


def test_invalid_inputs():
    with pytest.raises(VideoUrlError):
        resolve_drone("not-a-drone")
    with pytest.raises(VideoUrlError):
        normalize_suffix("bad suffix with space")
    with pytest.raises(VideoUrlError):
        build_rtsp_url("gimbal", "/test.sdp", 70000)


def test_aliases_are_ipv4():
    import ipaddress
    for ip in DRONE_ALIASES.values():
        ipaddress.IPv4Address(ip)



def test_suffix_with_subdir():
    # 路径参数形式：/gimbal/live/stream1.sdp
    assert build_rtsp_url("gimbal", "/live/stream1.sdp") == "rtsp://192.168.1.99:1234/live/stream1.sdp"



def test_suffix_auto_add_sdp():
    # 只写名字时自动补 .sdp，避免出现 /test 这种奇怪路径
    assert normalize_suffix("test") == "/test.sdp"
    assert normalize_suffix("live/stream1") == "/live/stream1.sdp"
    assert normalize_suffix("test.sdp") == "/test.sdp"
