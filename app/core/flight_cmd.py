"""飞行指令：悬停 / 降落（官方 Prometheus Agent_CMD）。

安全约束：
- 本软件**不负责解锁/起飞**，解锁与安全兜底仍在遥控器（SWA 解锁、SWB 切控制模式、SWC 紧急停桨）；
- 仅当「已解锁 + COMMAND_CONTROL」时才允许发送悬停/降落；
- 所有指令都会写入飞行日志。
"""
from __future__ import annotations

from typing import Dict, Optional

#: uav_control 控制状态（对应遥控器 SWB 档位）
CONTROL_STATE_NAMES = {
    0: "INIT",             # SWB 最上：初始化
    1: "RC_POS_CONTROL",   # SWB 中间：遥控器位置控制
    2: "COMMAND_CONTROL",  # SWB 最下：Prometheus 命令控制（OFFBOARD）
    3: "LAND_CONTROL",     # COMMAND_CONTROL 下 SWD 最下：降落模式
}

RC_GUIDE = (
    "先用遥控器解锁并进入命令控制：\n"
    "· 解锁：SWA 拨到最下方保持 2 秒（电机解锁）\n"
    "· 命令控制：SWB 拨到最下方（COMMAND_CONTROL / OFFBOARD）\n"
    "· 起飞：缓慢推油门杆（美国手左摇杆）\n"
    "· 异常立即把 SWB 拨回最上方改遥控器控制，必要时 SWC 下拨紧急停桨"
)


def control_state_name(value) -> str:
    """把 control_state 数值/字符串统一成名字。"""
    try:
        return CONTROL_STATE_NAMES.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value)


def position_ready(location_source: Optional[str], fix_type: int, satellites: int,
                   odom_valid: Optional[bool]) -> bool:
    """定位是否可用于位置控制（悬停/自动起飞）。"""
    if odom_valid is True:
        return True
    if str(location_source or "").upper() in ("GPS", "RTK"):
        try:
            return int(fix_type) >= 3 and int(satellites) >= 6
        except (TypeError, ValueError):
            return False
    return False


def check_flight_command(action: str, link_mode: str, connected: bool, armed: bool,
                         control_state: Optional[object], *,
                         battery_pct: Optional[int] = None,
                         location_source: Optional[str] = None,
                         fix_type: int = 0, satellites: int = 0,
                         odom_valid: Optional[bool] = None) -> Optional[str]:
    """返回 None 表示允许执行；否则返回拒绝原因。

    action: takeoff / hover / land
    """
    if action not in ("takeoff", "hover", "land"):
        return f"未知指令: {action}"
    if link_mode != "prometheus":
        return "仅 Prometheus 官方协议模式支持悬停/降落"
    if not connected:
        return "链路未连接，无法发送指令"
    if action == "takeoff":
        if armed:
            return "无人机已解锁，无需自动起飞（可直接推油门或点「悬停」）"
        if battery_pct is not None and 0 <= int(battery_pct) < 40:
            return f"电量过低（{battery_pct}% < 40%），禁止自动起飞"
        if not position_ready(location_source, fix_type, satellites, odom_valid):
            src = str(location_source or "未知")
            if src.upper() in ("GPS", "RTK"):
                return (f"定位未就绪：{src} 当前 {satellites} 星 / fix={fix_type}，"
                        "自动起飞需要 fix≥3 且卫星≥6（GPS 需在室外空旷处）")
            return (f"定位未就绪：定位源 {src} 无有效位置估计（odom invalid），"
                    "请先启动 MID360/视觉定位并确认位置有效")
        name = control_state_name(control_state)
        if name == "LAND_CONTROL":
            return "当前处于降落模式（LAND_CONTROL），无法自动起飞"
        return None
    if not armed:
        return "无人机未解锁：请先用遥控器把 SWA 拨到最下方保持 2 秒解锁，或点「起飞」自动解锁"
    name = control_state_name(control_state)
    if name != "COMMAND_CONTROL":
        if action == "land":
            return (f"当前控制状态是 {name}，无法用命令降落；"
                    "请把 SWB 拨到最下方（COMMAND_CONTROL）后重试，"
                    "或直接把 SWD 拨到最下方使用遥控器降落模式")
        return (f"当前控制状态是 {name}，无法发送悬停；"
                "请把 SWB 拨到最下方（COMMAND_CONTROL）后重试")
    return None


def describe(action: str) -> str:
    return {"takeoff": "自动起飞（到 1m 悬停）", "hover": "当前点悬停", "land": "自动降落"}.get(action, action)


def summary(action: str) -> Dict[str, object]:
    return {"action": action, "name": describe(action), "rc_guide": RC_GUIDE}
