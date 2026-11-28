# Prometheus 协议说明书（P3 依据）

> 完整研究见本文件。来源：`amov-lab/Prometheus` main 分支源码 + 预编译库反汇编 + Git 历史 +
> 本机官方地面站 `libcommunication_x86_64.dll` 导出符号交叉验证。
> 整理日期：2026-11-28。可信度标记：【实】=代码/反汇编直接读出；【推】=推断；【待验】=需抓包/上机。

## 0. TL;DR

| 问题 | 结论 |
| --- | --- |
| 传输层 | **TCP 55555（地→机，机载 listen）+ TCP 55556（机→地，地面必须 listen）+ UDP 8889（机→地遥测 10Hz）**；旧版 UDP 8890 点云已被删除【实】 |
| 连接模型 | **一条 TCP 连接只承载一条消息**：connect → write(1 帧) → close；一个连接塞多帧只有第一帧生效【实】 |
| 帧格式 | `'a''m'` + `uint32 len` + `uint8 msg_id` + `int8 sender_id` + **JSON 文本**(UTF-8 紧凑) + `uint16 CRC16/ARC`，全小端；总长 = 10 + len，上限 1 MiB−10【实】 |
| 载荷 | 不是 C 结构体，是 nlohmann::json 紧凑文本（`dump(-1,' ',false)`）【实】 |
| 鉴权 | **无**。任何能连 55555 的主机都能控机；第一个连上的客户端独占控制权【实】 |
| 心跳 | 机载每 1Hz 连地面 **55556**，载荷 `{count, message:"CPUUsage:…,rosnode:…"}`；**地面连不上累计 5 次（约 5 秒）→ 机载发 `Agent_CMD=Land` 自动降落**【实】 |
| 握手 | 地面先发 `MODESELECTION(202){mode:1, selectId:[1]}`；此前 `uav_` 为空，108/109/255 全部丢弃【实】 |
| 功能脚本 | `MODESELECTION(202){mode:8(CUSTOMMODE), cmd:"<shell>"}` → 发布 `StartScript` 到 `/uav<id>/prometheus/load_cmd` → 机载 `switch_location_source` 节点 `system(cmd)` 执行；**无返回值**，只能从 TEXTINFO 看 `LoadStartScript: <cmd>`【实】 |
| 2D Nav Goal | 协议里有 `GOAL=255`（等价 `geometry_msgs/PoseStamped`），但**当前 main 分支 `recvData(Goal)` 为空**（commit `470d9d8`，2024-09-03 删除 `goalPub`），新固件收到 255 静默丢弃；新版走机载 `rosbridge_websocket:9090`【实+推】 |
| 点云上地面 | 不走 55555：旧版 UDP 8890；现版 `rviz_reduce_the_frequency` 降频压缩 + rosbridge 9090【推】 |

## 1. 关键消息 ID

| ID | 名称 | 方向 | 说明 |
| --- | --- | --- | --- |
| 1 | UAVSTATE | 机→地 UDP 8889 | 遥测主消息（10Hz） |
| 3 | TEXTINFO | 机→地 | 纯字符串反馈，**无错误码** |
| 6 | HEARTBEAT | 机→地 TCP 55556 | 1Hz，地面必须监听 |
| 9 | UAVCONTROLSTATE | 机→地 | 控制状态（线上真实枚举 `COMMAND_CONTROL=2`，`Struct.hpp` 里的 3 是旧值） |
| 108 | UAVCOMMAND | 地→机 | 控制核心：`Agent_CMD` 1/2/3/4/5 + `Move_mode` 0..8 + pos/vel/acc/yaw_ref |
| 109 | UAVSETUP | 地→机 | ARMING / SET_PX4_MODE / REBOOT_PX4 / SET_CONTROL_MODE |
| 110 | PARAMSETTINGS | 地→机 | 参数；数组被压平成 `params[0].param_name` 形式的字符串 key |
| 113 | CUSTOMDATASEGMENT_1 | 双向 | 自定义数据 |
| 202 | MODESELECTION | 地→机 | 握手 / 触发脚本 / 重启 |
| 255 | GOAL | 地→机 | 2D Nav Goal（新固件无效，见上） |

## 2. 帧格式

```
offset 0   : 0x61 0x6D              ('a','m')
offset 2   : uint32 payload_len     (小端)
offset 6   : uint8  msg_id
offset 7   : int8   sender_id
offset 8   : payload[payload_len]   UTF-8 JSON 紧凑文本
offset 8+n : uint16 crc16_arc       覆盖 magic..payload
```

- CRC：CRC16/ARC（poly 0x8005，init 0x0000，refin/refout true，xorout 0x0000）【实】
- `sender_id` 通常为 1（地面站），机载根据 `uav_id` 区分。
- 不含版本号/序号/重传/加密——**协议无鉴权**。

## 3. 控制指令语义（UAVCOMMAND / 108）

- `Agent_CMD`：1=解锁(ARM) 2=上锁(DISARM) 3=起飞(TAKEOFF) 4=降落(LAND) 5=返航(RTL)【实，枚举名以源码为准】
- `Move_mode`：0=XYZ_POS、1=XY_POS_Z_VEL、2=XY_VEL_Z_POS、3=XYZ_VEL、4=…、5=TRAJECTORY（与官方地面站下拉一致）
- 进入 `COMMAND_CONTROL` 的前提：**已 armed + PX4 处于 OFFBOARD**（与 PRD C1 一致：模式切换仍由遥控器完成）。
- `position_ref` 等数组长度必须严格 3；四元数严格 4。

## 4. 对 P3 的硬性要求（安全相关）

1. **必须监听 55556**，并保持 1Hz 心跳可达。否则机载约 5 秒内判定失联并自动降落——这是复刻客户端最大的坑。
2. 发完一帧立即关闭连接，不要复用连接（否则机载 recv 阻塞 5 秒，指令延迟）。
3. 先发 `MODESELECTION(202){mode:1}` 握手，再发其余消息。
4. 与官方地面站互斥（C2）：55555 的控制权归第一个连接的客户端。
5. 触发脚本前必须确认脚本路径存在于机载（`/home/amov/su17_experiment/...`），且只在 P3、真机联调窗口内使用。

## 5. 上线前必做

```bash
# 在机载电脑上确认真实固件版本与 Goal 通路是否还在
cd ~/Prometheus && git log -1 --date=short
grep -rn goalPub Modules/communication/src/
```

## 6. 抓包方案（协议对拍的真值来源）

Windows 端 Wireshark 过滤：`tcp.port==55555 || tcp.port==55556 || tcp.port==9090 || udp.port==8889`，
Follow TCP Stream 可直接看到明文 JSON 载荷；配合官方地面站连接一次即可采到握手/遥测/心跳样本。

## 7. 本仓库实现（P3 代码）

| 文件 | 内容 |
| --- | --- |
| `app/link/prom_protocol.py` | 帧编解码、CRC16/ARC、载荷构造、UAVSTATE/控制状态/TEXTINFO/心跳/参数脚本解析 |
| `app/link/prom_client.py` | QThread 客户端：55555 一连接一帧发送、55556 心跳监听、8889 遥测接收、脚本触发、链路状态 |
| `app/core/service.py` | 链路模式切换（`switch_link_mode`）、官方状态注入、功能脚本入口 |
| `tests/test_prom_protocol.py` / `tests/test_prom_client.py` | 编解码/解析单测 + 本地回环测试（仅测试用） |

## 8. 参考实现

- 完整研究材料与可运行 Python 参考实现（帧编解码 + CRC + asyncio 客户端）在本会话工作区
  `research/prom-protocol/`（`PROTOCOL.md` 750 行、`tools/prom_protocol.py`、`tools/prom_client.py`）。
- P3 开工时将其中的编解码器移植进 `app/link/prom_protocol.py`，并补 `tests/test_protocol_codec.py` 与 DLL 对拍。

## 9. 真机实测补充（2026-11-28）

- 机载参数（PARAMSETTINGS 110）示例：`/communication_bridge/ground_station_ip=192.168.1.123`、
  `/uav_control_main_1/control/location_source=10`（MID360）、`ROBOT_ID=1`。
- **参数读写**：`PARAMSETTINGS(110)`，`param_module=6`（SEARCHMODIFY）写、`=5`（SEARCH）查；
  压平 key 形如 `params[0].param_name/value/type`。
- **定位源**：`/uav_control_main_1/control/location_source`
  （MOCAP=0 / T265=1 / GAZEBO=2 / FAKE_ODOM=3 / GPS=4 / RTK=5 / UWB=6 / VINS=7 / OPTICAL_FLOW=8 / VIOBOT=9 / MID360=10 / BSA_SLAM=11）。
  注意：该参数只影响机载 `uav_control` 使用哪路里程计；PX4 的 EKF2/GPS 参数需另经 MAVLink 配置。
- 握手后机载会主动推送 110（module=1/2），但**必须持续收到 UAVSTATE 才算状态正常**；实测需要周期重发 MODESELECTION。
