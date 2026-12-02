"""机载定位源预设（与官方 GCS「系统设置 → 定位源设置」表格一致）。

切换定位源时，官方 GCS 除了写 ROS 参数 `/uav_control_main_1/control/location_source`，
还会把该定位源对应的 PX4 参数写进飞控（通过 uav_control 的 px4_params + enable_px4_params_load），
否则飞控的 EKF2_AID_MASK / EKF2_HGT_MODE / GPS_1_CONFIG 不会跟着变，定位数据进不了 EKF。

数值来源：机载 `uav_control_*.yaml` 与官方 GCS 定位源设置表实测读取：
    LOCATION_SOURCE  EKF2_AID_MASK  EKF2_HGT_MODE  COM_ARM_WO_GPS  EKF2_RNG_AID  GPS_1_CONFIG
    GPS              1               1              0               1             201
    RTK              1               1              0               1             201
    MID360           24              3              1               0             0
    BSA_SLAM         24              3              1               0             0
    VINS             24              3              1               0             0
"""
from __future__ import annotations

from typing import Dict, List, Tuple

UAV_CONTROL_NODE = "/uav_control_main_1"

# 定位源名称 -> (id, PX4 参数预设)
PRESETS: Dict[str, Dict] = {
    "GPS": {
        "id": 4,
        "px4": {
            "EKF2_AID_MASK": 1,
            "EKF2_HGT_MODE": 1,
            "COM_ARM_WO_GPS": 0,
            "EKF2_RNG_AID": 1,
            "GPS_1_CONFIG": 201,
        },
    },
    "RTK": {
        "id": 5,
        "px4": {
            "EKF2_AID_MASK": 1,
            "EKF2_HGT_MODE": 1,
            "COM_ARM_WO_GPS": 0,
            "EKF2_RNG_AID": 1,
            "GPS_1_CONFIG": 201,
        },
    },
    "MID360": {
        "id": 10,
        "px4": {
            "EKF2_AID_MASK": 24,
            "EKF2_HGT_MODE": 3,
            "COM_ARM_WO_GPS": 1,
            "EKF2_RNG_AID": 0,
            "GPS_1_CONFIG": 0,
        },
    },
    "BSA_SLAM": {
        "id": 11,
        "px4": {
            "EKF2_AID_MASK": 24,
            "EKF2_HGT_MODE": 3,
            "COM_ARM_WO_GPS": 1,
            "EKF2_RNG_AID": 0,
            "GPS_1_CONFIG": 0,
        },
    },
    "VINS": {
        "id": 7,
        "px4": {
            "EKF2_AID_MASK": 24,
            "EKF2_HGT_MODE": 3,
            "COM_ARM_WO_GPS": 1,
            "EKF2_RNG_AID": 0,
            "GPS_1_CONFIG": 0,
        },
    },
}


def preset(name: str):
    """按名称（大小写不敏感）或 id 取预设，返回 (规范名称, dict) 或 (None, None)。"""
    if isinstance(name, str):
        key = name.strip().upper()
        if key in PRESETS:
            return key, PRESETS[key]
        try:
            name = int(key)
        except ValueError:
            return None, None
    try:
        sid = int(name)
    except (TypeError, ValueError):
        return None, None
    for key, preset_ in PRESETS.items():
        if preset_["id"] == sid:
            return key, preset_
    return None, None


def ros_param_writes(name: str) -> List[Tuple[str, object, int]]:
    """返回切换定位源需要写入的 ROS 参数 [(name, value, type)]。

    type: 1 INT / 5 STRING；最后一条 enable_px4_params_load=true 会触发 uav_control
    把 px4_params 写入飞控（必要时自动重启飞控）。
    """
    key, preset_ = preset(name)
    if key is None:
        raise ValueError(f"未知定位源: {name}")
    writes: List[Tuple[str, object, int]] = [
        (f"{UAV_CONTROL_NODE}/control/location_source", preset_["id"], 1),
    ]
    for param, value in preset_["px4"].items():
        writes.append((f"{UAV_CONTROL_NODE}/px4_params/{param}", value, 1))
    writes.append((f"{UAV_CONTROL_NODE}/enable_px4_params_load", "true", 5))
    return writes
