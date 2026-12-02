# 飞行测试记录

## 2026-12-02 首次手动起飞/降落跑通（室内走廊）

**结论：RC 手动解锁 → 油门起飞 → SWD 降落 全流程验证成功。**

### 关键修复：SWA 不解锁的原因

飞控参数 `RC_MAP_ARM_SW` 原值为 **0（未映射任何通道）**，所以遥控器 SWA 下拨完全没有反应。
已改为 **5（通道 5 = SWA，下拨=解锁，上拨=上锁）**，SWA 下拨 2 秒即可解锁。

其他确认过的参数：

| 参数 | 值 | 含义 |
|---|---|---|
| RC_MAP_ARM_SW | 5 | SWA 解锁开关（本次修复） |
| RC_MAP_KILL_SW | 7 | SWC 紧急停桨（下拨=停桨） |
| COM_ARM_WO_GPS | 1 | 允许无 GPS 解锁（ALTCTL 手动模式可用） |

### 手动飞行操作流程（已验证）

1. 上电前所有开关最上；SWC 必须最上（紧急停桨复位）；
2. **SWA 拨到最下保持 2 秒** → 解锁，电机怠速；
3. 缓慢上推油门（Mode 2 左摇杆）→ 起飞，ALTCTL 自动保持高度；
4. **SWD 拨到最下** → 进入降落，自动下降；
5. 接地后油门保持最低 3 秒 → 自动上锁；
6. 紧急情况 **SWC 拨最下** = 立即停桨。

### 当前限制与后续

- **无水平位置估计**：`ESTIMATOR_STATUS flags=229`（水平位置 bit3/bit4 无效），只有气压高度。
  所以目前只能 ALTCTL 手动飞，软件「悬停/降落」定点指令会被飞控拒绝。
- **MID360 雷达不在线**：机载配置雷达 IP `192.168.1.100`，从机载电脑和笔记本都 ping 不通
  → 需检查雷达是否选装/供电/网线。定位 launch 本身可正常启动（见下）。
- **GPS_1_CONFIG = 0（关闭）**：GPS 未启用，且室内无卫星，暂时不管。
- 机载 MID360 启动：`python tools/start_mid360.py`（SSH 启动机载已有 launch，不改机载代码）；
  启动后节点 `/livox_lidar_publisher2 /laserMapping /fliter_points /tf_MID360` 能起来，
  但雷达无数据，所以 FAST-LIO 没有 `/Odometry`、EKF 拿不到位姿。
- 官方 GCS「功能脚本」为空的原因：机载 `/communication_utils`（LoadStartScript 节点）未运行，
  且 `load_functional_script` 参数为空，所以功能脚本按钮无法执行。

### 下一步（待定）

1. 检查/修复 MID360 雷达（发现是否选装、雷达供电、网线与机载电脑的连接），恢复后即可定点悬停；
2. 或到户外启用 GPS（GPS_1_CONFIG 改为对应串口），用 GPS 定点飞行；
3. 定位恢复后，再把定向悬停/自动起飞降落接入 SU17-GCS。

## 2026-12-02 定位源与 GPS 配置（续）

### MID360 雷达排查结论

- 机载配置的雷达 IP `192.168.1.100` 从机载电脑与笔记本均 ping 不通；
- 机载网段扫描（192.168.1.0/24）只发现 `.88`（机载）、`.99`（吊舱/图传）、`.123`（笔记本）、`.200`（图传管理口），**没有雷达**；
- 用 `tools/start_mid360.py` 启动机载已有 launch 后，节点 `/livox_lidar_publisher2 /laserMapping /fliter_points /tf_MID360` 能起来，但 `/livox/lidar` 无数据、`/Odometry` 无输出，EKF 仍无水平位置；
- 结论：**MID360 雷达未上电/未接入/未选装**。按发货清单，MID360 属于「SU17-GPS-MID360科研版」选配包。需检查：顶部是否安装雷达、雷达网线与供电、雷达指示灯。

### GPS 定位源已切换到飞控生效

通过官方协议 ParamSettings（等同官方 GCS「定位源切换」）写入并通过 uav_control 应用到飞控：

| 参数 | 值 |
|---|---|
| control/location_source | 4 (GPS) |
| EKF2_AID_MASK | 1 (GPS) |
| EKF2_HGT_MODE | 1 (GPS) |
| COM_ARM_WO_GPS | 0 |
| EKF2_RNG_AID | 1 |
| GPS_1_CONFIG | 201 |

验证结果：`SYS_STATUS GPS enabled=True`（GPS 驱动已启动），室内卫星数 0（正常，需到室外）。
注意：切到 GPS 后 `COM_ARM_WO_GPS=0`，室内无 GPS 时将**无法解锁**；室内手动飞需切回 MID360（雷达需先恢复）。

### 新增工具

- `tools/switch_location_source.py --source gps|mid360|vins|bsa_slam|rtk`
  复刻官方定位源切换（ParamSettings），同时写 control/location_source 与 px4_params；
- `tools/start_mid360.py` / `--stop` / `--status`
  通过 SSH 启停机载已有 MID360 launch（不修改机载代码）；
- SU17-GCS 界面的「切换定位源」也已同步写入 PX4 预设参数（`app/core/location_source.py`）。
