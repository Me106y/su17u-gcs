import csv
import json
from pathlib import Path

from app.core.flight_log import FlightLog


def test_csv_and_json_written(tmp_path: Path):
    log = FlightLog(tmp_path)
    base = {"connected": True, "lat": 30.5, "lon": 104.0, "alt_rel": 5.0, "mode": "AUTO.MISSION"}
    for i in range(5):
        log.write({**base, "ts": 1000.0 + i})
    log.event("record_start", path="x.mp4")
    log.close({"extra": 1})

    rows = list(csv.DictReader((tmp_path / "telemetry.csv").open(encoding="utf-8")))
    assert len(rows) == 5
    assert rows[0]["lat"] == "30.5"
    assert rows[0]["connected"] == "True"

    meta = json.loads((tmp_path / "flight.json").read_text(encoding="utf-8"))
    assert meta["extra"] == 1
    assert meta["events"][0]["kind"] == "record_start"
    assert "ended" in meta


def test_write_throttle(tmp_path: Path):
    log = FlightLog(tmp_path)
    for i in range(10):
        log.write({"ts": 2000.0 + i * 0.001})   # 同一时刻内 10 条，应只写 1 条
    log.close()
    rows = list(csv.DictReader((tmp_path / "telemetry.csv").open(encoding="utf-8")))
    assert len(rows) == 1
