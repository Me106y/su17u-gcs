"""Prometheus 客户端测试（本地回环服务器，仅测试用；产品不含任何模拟数据源）。"""
import socket
import struct
import threading
import time

from app.config import Config
from app.link import prom_protocol as proto
from app.link.prom_client import PromClient


def _recv_frame(conn: socket.socket) -> bytes:
    head = b""
    while len(head) < proto.HEADER_LEN:
        chunk = conn.recv(8 - len(head))
        if not chunk:
            return b""
        head += chunk
    plen = struct.unpack("<I", head[2:6])[0]
    body = b""
    while len(body) < plen + proto.TAIL_LEN:
        chunk = conn.recv(plen + proto.TAIL_LEN - len(body))
        if not chunk:
            break
        body += chunk
    return head + body


def test_send_uses_one_connection_per_message():
    received = []
    ready = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)
    port = srv.getsockname()[1]

    def serve():
        ready.set()
        for _ in range(2):
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2.0)
                frame = _recv_frame(conn)
                if frame:
                    received.append(frame)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    ready.wait(2)

    cfg = Config(prom_host="127.0.0.1", prom_port=port)
    client = PromClient(cfg)
    try:
        assert client._send(proto.MsgId.UAVCOMMAND, proto.p_lat_lon_alt(30.5, 104.0, 5.0))
        assert client._send(proto.MsgId.MODESELECTION, proto.p_mode_selection(mode=1))
        t.join(1.5)
    finally:
        srv.close()

    assert len(received) == 2
    mid1, sid1, p1 = proto.decode(received[0])
    assert (mid1, sid1) == (proto.MsgId.UAVCOMMAND, cfg.prom_uav_id)
    assert p1["latitude"] == 30.5
    mid2, _, p2 = proto.decode(received[1])
    assert mid2 == proto.MsgId.MODESELECTION and p2["mode"] == 1


def test_send_failure_is_reported_not_raised():
    cfg = Config(prom_host="127.0.0.1", prom_port=1)  # 无服务端口
    client = PromClient(cfg)
    events = []
    client.missionEvent.connect(lambda e: events.append(e))
    assert client._send(proto.MsgId.UAVCOMMAND, proto.p_hover_current()) is False
    # 未启动事件循环，信号可能不投递；这里只断言不抛异常且返回 False
    assert events == [] or events[0]["type"] == "error"


def test_handle_frames_updates_state():
    cfg = Config()
    client = PromClient(cfg)
    frame = proto.encode(proto.MsgId.UAVSTATE, {
        "latitude": 30.5, "longitude": 104.0, "altitude": 500.0,
        "position": [0.0, 0.0, 5.0], "velocity": [1.0, 0.0, 0.0],
        "attitude": [0.0, 0.0, 0.0], "mode": "OFFBOARD", "armed": True,
        "gps_num": 12, "gps_status": 3, "battery_state": 25.0,
        "battery_percetage": 0.9, "location_source": 4,
    })
    client._handle_frame(frame)
    assert client._state["lat"] == 30.5
    assert client._state["lon"] == 104.0
    assert client._state["battery_pct"] == 90
    assert client._state["location_source"] == "GPS"
    assert client._state["armed"] is True

    hb = proto.encode(proto.MsgId.HEARTBEAT, {"count": 1, "message": "CPUUsage:10,CPUTemperature:40"})
    client._handle_frame(hb)
    assert client._linked is True
    assert client._last_hb > 0


def test_handle_bad_frame_ignored():
    client = PromClient(Config())
    client._handle_frame(b"garbage-data")
    assert client._state["lat"] is None


def test_script_close_sends_only_when_nonempty(monkeypatch):
    client = PromClient(Config(prom_host="127.0.0.1", prom_port=1))
    sent = []
    monkeypatch.setattr(client, "_send", lambda mid, payload, timeout=3.0, report_error=True: sent.append((mid, payload)) or True)
    client.send_script_close("")
    client._process_queue()
    assert sent == []
    client.send_script_close("/home/amov/x.sh --close")
    client._process_queue()
    script_frames = [(mid, p) for mid, p in sent if p.get("mode") == 8]
    assert script_frames, sent
    assert script_frames[0][1]["cmd"] == "/home/amov/x.sh --close"
