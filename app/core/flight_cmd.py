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


def check_flight_command(action: str, link_mode: str, connected: bool, armed: bool,
                         control_state: Optional[object]) -> Optional[str]:
    """返回 None 表示允许执行；否则返回拒绝原因。"""
    if action not in ("hover", "land"):
        return f"未知指令: {action}"
    if link_mode != "prometheus":
        return "仅 Prometheus 官方协议模式支持悬停/降落"
    if not connected:
        return "链路未连接，无法发送指令"
    if not armed:
        return "无人机未解锁：请先用遥控器把 SWA 拨到最下方保持 2 秒解锁"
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
    return {"hover": "当前点悬停", "land": "自动降落"}.get(action, action)


def summary(action: str) -> Dict[str, object]:
    return {"action": action, "name": describe(action), "rc_guide": RC_GUIDE}
