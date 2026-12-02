"""遥控器通道监视（只读）：把 RC_CHANNELS 解析成 SWA/SWB/SWC/SWD 档位。

通过 PX4 MAVLink（默认 192.168.1.88:14555）读取：
- RC_CHANNELS（各通道 PWM，约 5Hz）
- 参数 RC_MAP_ARM_SW / RC_MAP_MODE_SW / RC_MAP_KILL_SW / RC_MAP_OFFB_SW（通道映射）

只读，不发送任何控制指令；飞机未上电时静默重试。
"""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

from PyQt5.QtCore import QThread, pyqtSignal

from app.config import Config

log = logging.getLogger(__name__)

#: PX4 参数名：0=Disabled，1..18=通道号
RC_MAP_PARAMS = {
    "SWA": "RC_MAP_ARM_SW",
    "SWB": "RC_MAP_MODE_SW",
    "SWC": "RC_MAP_KILL_SW",
    "SWD": "RC_MAP_OFFB_SW",
}
#: 参数读不到时的默认通道（SU17 通常用 5~8 通道）
DEFAULT_CHANNELS = {"SWA": 5, "SWB": 6, "SWC": 7, "SWD": 8}
#: 档位含义（用于界面提示）
SWITCH_MEANINGS = {
    "SWA": {"最上": "上锁档", "最下": "解锁档", "中间": "--"},
    "SWB": {"最上": "INIT", "中间": "遥控器位置控制", "最下": "命令控制 COMMAND_CONTROL"},
    "SWC": {"最上": "正常", "最下": "紧急停桨！", "中间": "--"},
    "SWD": {"最上": "正常", "最下": "降落模式 LAND_CONTROL", "中间": "--"},
}


def switch_position(pwm: Optional[int]) -> str:
    """按 PWM 判断三档开关位置。"""
    if pwm is None:
        return "--"
    try:
        v = int(pwm)
    except (TypeError, ValueError):
        return "--"
    if v <= 0:
        return "--"
    if v < 1300:
        return "最上"
    if v > 1700:
        return "最下"
    return "中间"


def decode_int_param(raw) -> Optional[int]:
    """PX4 整型参数兼容数值/float 位模式两种形态。"""
    if raw is None:
        return None
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return None
    if f == 0:
        return 0
    if 0 < abs(f) < 1e-30:
        import struct
        return struct.unpack("<i", struct.pack("<f", f))[0]
    return int(round(f))


def build_rc_snapshot(channels: List[int], mapping: Dict[str, int],
                      connected: bool = True, ts: Optional[float] = None) -> Dict:
    """把 RC_CHANNELS + 通道映射整理成界面/API 用的结构。"""

    def _pwm(ch_index: int) -> Optional[int]:
        if ch_index <= 0 or ch_index > len(channels):
            return None
        try:
            v = int(channels[ch_index - 1])
        except (TypeError, ValueError):
            return None
        return v if v > 0 else None

    switches = {}
    for name in ("SWA", "SWB", "SWC", "SWD"):
        ch = int(mapping.get(name) or DEFAULT_CHANNELS[name])
        pwm = _pwm(ch)
        switches[name] = {
            "channel": ch,
            "pwm": pwm,
            "position": switch_position(pwm),
            "meaning": SWITCH_MEANINGS[name].get(switch_position(pwm), "--"),
        }
    return {
        "connected": bool(connected),
        "ts": float(ts if ts is not None else time.time()),
        "channels": [int(x) for x in channels],
        "switches": switches,
    }


class RcMonitor(QThread):
    """后台线程：持续读取 RC_CHANNELS 并发出 rcUpdated(dict)。"""

    rcUpdated = pyqtSignal(dict)

    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    # ------------------------------------------------------------------
    def _connect(self):
        from pymavlink import mavutil

        return mavutil.mavlink_connection(
            f"udpout:{self.cfg.px4_host}:{self.cfg.px4_port}",
            source_system=255, source_component=190, timeout=0.5)

    def _wait_heartbeat(self, conn) -> bool:
        from pymavlink import mavutil

        deadline = time.time() + 6
        while time.time() < deadline and not self._stop:
            conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                    mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
            hb = conn.recv_match(type="HEARTBEAT", blocking=True, timeout=0.8)
            if hb is not None:
                return True
        return False

    def _read_mapping(self, conn) -> Dict[str, int]:
        """读取 RC_MAP_* 参数；失败时用默认通道。"""
        mapping: Dict[str, int] = {}
        for name in RC_MAP_PARAMS.values():
            conn.mav.param_request_read_send(conn.target_system, conn.target_component,
                                             name.encode(), -1)
        deadline = time.time() + 5
        while time.time() < deadline and len(mapping) < len(RC_MAP_PARAMS):
            msg = conn.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.8)
            if msg is None:
                continue
            pid = msg.param_id.rstrip("\x00")
            for sw, param in RC_MAP_PARAMS.items():
                if pid == param:
                    mapping[sw] = decode_int_param(msg.param_value) or 0
        out = {}
        for sw in RC_MAP_PARAMS:
            ch = mapping.get(sw) or 0
            out[sw] = ch if 1 <= ch <= 18 else DEFAULT_CHANNELS[sw]
        log.info("遥控器通道映射: %s", out)
        return out

    def run(self) -> None:  # noqa: C901
        from pymavlink import mavutil

        while not self._stop:
            conn = None
            try:
                conn = self._connect()
                if not self._wait_heartbeat(conn):
                    log.debug("RC 监视：未收到飞控心跳，稍后重试")
                    continue
                mapping = self._read_mapping(conn)
                # 请求 RC_CHANNELS 5Hz（MAV_CMD_SET_MESSAGE_INTERVAL=511, msg id 65）
                conn.mav.command_long_send(conn.target_system, conn.target_component,
                                           511, 0, 65.0, 200000.0, 0, 0, 0, 0, 0)
                last_emit = 0.0
                while not self._stop:
                    conn.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,
                                            mavutil.mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0)
                    msg = conn.recv_match(type=["RC_CHANNELS", "HEARTBEAT"], blocking=True, timeout=1.0)
                    if msg is None:
                        # 3 秒无数据视为链路断开，重连
                        if time.time() - last_emit > 3.0:
                            break
                        continue
                    if msg.get_type() != "RC_CHANNELS":
                        continue
                    last_emit = time.time()
                    # MAVLink RC_CHANNELS 是 chan1_raw..chan18_raw，不是 chan_raw
                    channels = [getattr(msg, f"chan{i}_raw", 0) for i in range(1, 19)]
                    snap = build_rc_snapshot(channels[:int(msg.chancount or 18)], mapping, True)
                    self.rcUpdated.emit(snap)
            except Exception:  # noqa: BLE001
                log.debug("RC 监视异常", exc_info=True)
                time.sleep(1.0)
            finally:
                try:
                    if conn is not None:
                        conn.close()
                except Exception:  # noqa: BLE001
                    pass
