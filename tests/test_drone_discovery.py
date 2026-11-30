"""无人机 IP 自动发现（纯函数 + 注入探活）。"""
from app.core import drone_discovery as dd


def test_subnets_from_ips_keeps_order():
    # 顺序即优先级（以太网优先），所以不能排序
    assert dd.subnets_from_ips(["192.168.1.123", "10.0.0.5", "192.168.1.9"]) == ["192.168.1", "10.0.0"]


def test_candidate_hosts_24():
    hosts = dd.candidate_hosts(["192.168.1"])
    assert len(hosts) == 254
    assert "192.168.1.1" in hosts and "192.168.1.254" in hosts


def test_discover_finds_host_via_scan(monkeypatch):
    dd.reset_cache()
    monkeypatch.setattr(dd, "local_ipv4s", lambda: ["192.168.1.123"])
    monkeypatch.setattr(dd, "tcp_open", lambda ip, port, timeout=0.25: ip == "192.168.1.99" and port == 1234)
    monkeypatch.setattr(dd, "rtsp_probe", lambda ip, port, path="/test.sdp", timeout=1.5: ip == "192.168.1.99")
    found = dd.discover_rtsp_host(force=True)
    assert found == ("192.168.1.99", 1234)


def test_discover_explicit_ip(monkeypatch):
    monkeypatch.setattr(dd, "rtsp_probe",
                        lambda ip, port, path="/test.sdp", timeout=1.5: ip == "10.1.2.3" and port == 554)
    assert dd.discover_rtsp_host("10.1.2.3", ports=(1234, 554)) == ("10.1.2.3", 554)


def test_discover_returns_none_when_nothing(monkeypatch):
    dd.reset_cache()
    monkeypatch.setattr(dd, "local_ipv4s", lambda: ["192.168.1.123"])
    monkeypatch.setattr(dd, "tcp_open", lambda ip, port, timeout=0.25: False)
    monkeypatch.setattr(dd, "rtsp_probe", lambda ip, port, path="/test.sdp", timeout=1.5: False)
    assert dd.discover_rtsp_host(force=True) is None


def test_rtsp_probe_rejects_non_rtsp(monkeypatch):
    # 8888 端口开着但不是 RTSP：不能当成视频源
    monkeypatch.setattr(dd, "rtsp_probe", lambda ip, port, path="/test.sdp", timeout=1.5: False)
    dd.reset_cache()
    monkeypatch.setattr(dd, "local_ipv4s", lambda: ["192.168.1.123"])
    monkeypatch.setattr(dd, "tcp_open", lambda ip, port, timeout=0.25: True)
    assert dd.discover_rtsp_host(force=True) is None
