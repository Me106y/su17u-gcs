"""飞行日志：telemetry.csv + flight.json。"""
from __future__ import annotations

import csv
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger(__name__)

_FIELDS = ["ts", "lat", "lon", "alt_rel", "alt_msl", "groundspeed", "roll", "pitch", "yaw",
           "battery_voltage", "battery_pct", "satellites", "fix_type", "mode", "armed", "connected"]


class FlightLog:
    def __init__(self, session_dir: Path) -> None:
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.csv_path = session_dir / "telemetry.csv"
        self.json_path = session_dir / "flight.json"
        self._fh = self.csv_path.open("w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._fh, fieldnames=_FIELDS, extrasaction="ignore")
        self._writer.writeheader()
        self._meta: Dict[str, Any] = {"started": time.time(), "events": []}
        self._last_ts = 0.0

    def write(self, t: Dict[str, Any]) -> None:
        ts = float(t.get("ts") or time.time())
        if ts - self._last_ts < 0.05:  # 最多 20Hz 落盘
            return
        self._last_ts = ts
        row = dict(t)
        row["ts"] = f"{ts:.3f}"
        try:
            self._writer.writerow(row)
        except Exception:  # noqa: BLE001
            log.debug("写遥测日志失败", exc_info=True)

    def event(self, kind: str, **kwargs: Any) -> None:
        self._meta["events"].append({"ts": time.time(), "kind": kind, **kwargs})

    def close(self, extra: Optional[Dict[str, Any]] = None) -> None:
        try:
            self._fh.flush()
            self._fh.close()
        except Exception:  # noqa: BLE001
            pass
        self._meta.update(extra or {})
        self._meta["ended"] = time.time()
        try:
            self.json_path.write_text(json.dumps(self._meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.warning("写 flight.json 失败", exc_info=True)
