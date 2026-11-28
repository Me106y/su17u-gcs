import json
from pathlib import Path

from app.config import Config, load_config


def test_defaults():
    cfg = Config()
    assert cfg.mavlink_udp_port == 1120
    assert cfg.api_host == "127.0.0.1"
    assert cfg.max_distance_m == 300.0
    assert cfg.rtsp_url.startswith("rtsp://")


def test_load_with_file_and_override(tmp_path: Path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"api_port": 9000, "unknown_field": 1, "map_zoom": 18}), encoding="utf-8")
    cfg = load_config(p, {"api_port": 9100})
    assert cfg.api_port == 9100          # 显式覆盖优先
    assert cfg.map_zoom == 18
    assert not hasattr(cfg, "unknown_field")


def test_none_override_ignored():
    cfg = load_config(None, {"api_port": None, "rtsp_url": None})
    assert cfg.api_port == 8000
    assert cfg.rtsp_url == "rtsp://192.168.1.99:1234/test.sdp"


def test_flights_path_is_absolute_when_relative():
    cfg = Config(flights_dir="flights")
    assert cfg.flights_path.is_absolute()


def test_ensure_dirs(tmp_path: Path):
    cfg = Config(flights_dir=str(tmp_path / "f"), map_cache_dir=str(tmp_path / "c"))
    cfg.ensure_dirs()
    assert (tmp_path / "f").is_dir()
    assert (tmp_path / "c").is_dir()
