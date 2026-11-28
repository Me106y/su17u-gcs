# 研究与事实备忘（RESEARCH NOTES）

> 本文档记录 PRD 定稿过程中核实过的全部事实，供后续开发直接引用，避免重复调研。
> 采集时间：2026-11-28。官方文档会更新，如与本文冲突以官方为准并更新本文。

## 1. 官方文档获取方式（重要）

SU17U-V2 的官方 wiki 是 **docsify 单页应用**，页面内容不在 HTML 里，直接抓网页只能拿到 `阿木实验室` 几个字。**原始 Markdown 可按路径直接下载**：

```
https://docs.amovlab.com/su17u-v2-wiki/README.md          # 首页
https://docs.amovlab.com/su17u-v2-wiki/src/sidebar.md     # 全站目录
https://docs.amovlab.com/su17u-v2-wiki/src/<目录>/<页面>.md  # 任意页面
```

已下载副本（本会话工作区，未纳入版本库）：`research/su17/`。

关键页面：
- 产品简介 / 技术规格：`src/技术规格/SU17-GPS-MID360科研版.md`
- 通信链路：`src/快速入门指南/准备通信链路.md`
- 官方地面站连接：`src/快速入门指南/Prometheus地面站-Pro的启动与连接.md`
- 定位源切换：`src/快速入门指南/定位源切换.md`
- 控制应用（含功能脚本）：`src/进阶飞行/无人机控制应用.md`
- 视频操作：`src/Prometheus地面站进阶功能/图像视频操作.md`
- EGO 避障（需 MID360）：`src/进阶飞行/MID360雷达定位/雷达EGO路径规划.md`
- 地面站控制逻辑（含机载开机自启说明）：`src/二次开发/控制二次开发/Prometheus地面站控制逻辑.md`

另可参考开源 wiki 仓库：<https://github.com/amov-lab/prometheus_wiki>（p230/p450 老机型文档里有完整的"室外指点飞行"终端流程）。

## 2. 硬件事实（SU17-GPS-MID360科研版 技术规格）

| 项 | 值 |
| --- | --- |
| 轴距 / 重量 | 320 mm / 2339.7 g（含保护罩+电池） |
| 最大载重 | 200 g |
| 续航 | 16 min（2204.4 g 起飞重量实测，电池 26.49V→21.88V，预留 0%） |
| 悬停精度 | 雷达 ±0.08 m；视觉 ±0.05 m；**GPS ±1.5 m 垂直 / ±2.0 m 水平** |
| 抗风 | 4 级；工作温度 −10~40 ℃ |
| 机载电脑 | i7-1165G7 / 16GB LPDDR3 / 256GB NVMe；2×百兆网口(PTP)、2×TTL 串口、2×Type-C、HDMI |
| 飞控 | ICF6，STM32H743，PX4/FMT 兼容 |
| 云台相机 | 1080p、25 fps、单轴 −90°~30°、RTSP H.264、120° DFOV |
| 四目深度相机 | 1296×816，全局快门，Myriad X VPU，BMI270 IMU |
| GNSS | 1.5 m CEP，GPS+GLONASS+BDS+GALILEO+SBAS+QZSS |
| 图传 | 2.4 GHz / 18 dBm / 40 Mbps / **约 600 m** / 延迟 110–150 ms |
| 电池 | SU17-L 6000 mAh，26.4 V 满 / 21 V 空，680 g |
| 选配 | MID360 三维雷达（265 g，40 m@10% 反射率，360°×(−7~52°)）、SU17-Orin（Jetson Orin NX 70TOPS） |

**结论**：本机为 GPS + 四目 + 云台配置，**无 MID360 / Orin** → 不具备官方 EGO 避障的硬件前提。

## 3. 链路事实

### 3.1 网络（LQ 图数传 = 以太网）

| 对象 | 地址 |
| --- | --- |
| 地面笔记本 | `192.168.1.123 / 255.255.255.0`，网关 `192.168.1.1`，DNS `8.8.8.8` |
| 机载电脑 | `192.168.1.88` |
| 云台/吊舱 | `192.168.1.99` |

注意事项（官方原文）：关闭防火墙、关闭 VPN、关闭其他 WiFi/网络；改完固定 IP 后重新插拔网线；链路测试 `ping 192.168.1.88`、`ping 192.168.1.99`。

### 3.2 端口与流

| 用途 | 地址 |
| --- | --- |
| QGC 连飞控（MAVLink） | **UDP 1120**（地面端监听/添加连接，端口 1120） |
| 官方 GCS-Pro 连机载 | **TCP `192.168.1.88:55555`** |
| 云台视频 | **`rtsp://192.168.1.99:1234/test.sdp`** |

### 3.3 安全相关官方规则

- 官方原文：**「使用 QGC 地面站执行飞行任务时，请勿打开 Prometheus 地面站，有炸机风险」**。
- 每一次飞行前**电池重新上电**，以重启飞控与机载电脑（避免位姿漂移）。
- 飞行中一旦定位异常：**拨杆切回遥控器模式手动降落**。

### 3.4 遥控器（官方 EGO 流程中的档位语义，用于确认 C1）

- SWA 拨到最下：**解锁**
- SWB 最上：飞控 POSITION（遥控器手动控制）；SWB 中：OFFBOARD/RC_POS_CONTROL；SWB 最下：COMMAND_CONTROL（响应机载指令）
- SWD / SW4：降落相关
- 具体档位需以随机附带「遥控器介绍」为准（**待验证 R1**）

## 4. 官方地面站工作原理（逆向自文档 + 二进制）

### 4.1 架构

地面 Qt 客户端（Windows）── TCP 55555 ──▶ 机载通信桥（ROS1，开机自启）──▶ mavros ──串口 `/dev/ttyTHS0:921600`──▶ PX4/ICF6

开机自启：`~/Prometheus/Modules/communication/launch/P600_autoload.sh` → `roslaunch prometheus_communication_bridge P600_communication.launch`，其中包含：
1. `roslaunch prometheus_uav_control P600_onboard.launch`（启动 mavros + uav_control）
2. 设置地面端 IP（用于回传 UAVState）
3. 加载 `uav_control_outdoor.yaml`、`terminal_control.yaml`
4. `h16_bridge.launch`（图数传通信）

**关键点**：地面站「连接」这一动作本身会触发机载启动 `uav_control`；「功能脚本」按钮 = 让机载执行 `/home/amov/su17_experiment/src/su17_experiment/scripts/*.sh`。

### 4.2 官方「GPS 定位」与「指点飞行」

- 定位源切换：右键 → 定位源 → GPS / BSA_SLAM / MID360。GPS 模式本质是改飞控参数：`EKF2_AID_MASK`(勾 GPS，可加 flow)、`EKF2_HGT_MODE`=GPS、`GPS_1_CONFIG`=GPS1，**然后重启飞控**。
- 指点飞行：选择控制模式 → XYZ_POS（惯性系）→ 输入 x/y/z/yaw → 上锁/切 offboard 由遥控器拨杆完成 → 飞机飞往目标点。坐标系：ENU（原点=上电点，x 指向机头方向）。
- 官方 EGO 避障（需 MID360）：切 MID360 定位 → 功能脚本 `SU17_MID360雷达避障`（`mid360_ego.sh`，内部 `ego_planner_basic_mid360.launch` + `rviz_mid360.launch`）→ 在**地面站内置的类 rviz 三维界面**里右键点目标（2D Nav Goal，输入局部 X/Y/高度，默认 1.2 m）→ 发送规划。
  → **避障目标是局部坐标，不是 GPS**；这是"GPS 设点 + 避障"无法直接组合的根本原因。

### 4.3 视频

- 官方 GCS 默认拉 SpireCV 处理流，可在「系统设置→推流设置」改为吊舱原始流 `rtsp://192.168.1.99:1234/test.sdp`。
- 支持截图（画面双击）、录制（勾选录制）、显示保存路径。

## 5. 私有协议初步结论（P3 基础）

> ⚠️ 本节为第一版从 DLL 符号推断的初步结论。**完整定论见文末 §8（已用源码 + 反汇编 + git 历史三重取证，取代本节细节）**。

从本机官方地面站 `C:\PromeTools\PrometheusGroundStation-Pro\libcommunication_x86_64.dll` 提取的导出符号（MSVC mangled）：

```
class Communication:
  init(int,int,int,int,bool)
  connectToDrone(const char* ip, int port)
  connectToUdpMulticast(const char*, int)
  waitConnectionFromGroundStation(int) / waitConnectionFromMulticast(int)
  checksum(char*, int) -> unsigned short
  encodeMsg<T>(T, int) -> int
  decodeMsg(char*, int) -> int
  sendMsgByTcp(int, std::string)
  sendMsgByUdp(int, std::string) / sendMsgByUdp(int, char*, std::string, int)
  getRecvID() / getConnectState() / getDecodeState()
  getUAVState / getUAVCommand / getUAVControlState / getUAVSetup / getHeartbeat /
  getModeSelection / getParamSettings / getTextInfo / getGoal / getBspline / getMultiBsplines /
  getGimbalState / getGimbalControl / getGimbalParamSet / getGimbalService /
  getImageData / getMultiDetectionInfo / getSwarmCommand / getCustomDataSegment_1 /
  getVisionDiff / getWindowPosition
```

消息 T 类型清单：
`UAVState, UAVCommand, UAVControlState, UAVSetup, Heartbeat, ModeSelection, ParamSettings, TextInfo, Goal, Bspline, MultiBsplines, CustomDataSegment_1, GimbalState, GimbalControl, GimbalParamSet, GimbalService, SwarmCommand, MultiDetectionInfo, VisionDiff, WindowPosition, ImageData, UGVState, UGVCommand`

字符串常量线索：`MSG_ID: `、`udp bind failed`、`uav_id`、`topic_name`、`feedbackMode`、`ctlMode`、`control_state`、`pos_controller`、`pxm_mode`/`px4_mode`、`use_mode`、`rpyMode`、`focusMode`、`zoomMode`、`udp_msg`、`Agent_CMD`、`Control_Level`、`Move_mode`、`Yaw_Rate_Mode`、`Swarm_CMD`。

**协议实现与开源 `<https://github.com/amov-lab/Prometheus/tree/main/Modules/communication>` 同源**：`communication_bridge.cpp`（66KB）、`include/custom_data_segment_msg.hpp`、`include/message_convert.hpp`、`include/custom_data_segment.hpp`。P3 应直接移植开源实现，并用 DLL 对拍验证。

全量字符串已提取到：`research/prom-protocol/dll-ascii-strings.txt`（4192 条）。

## 6. 本机环境事实

| 项 | 值 |
| --- | --- |
| 项目目录 | `C:\Users\16782\Desktop\su17u-gcs` |
| 官方地面站 | `C:\PromeTools\PrometheusGroundStation-Pro\PrometheusGroundStation.exe`（Qt5 + VTK + PCL + FFmpeg） |
| 协议库 | `...\libcommunication_x86_64.dll`（325,632 B） |
| 授权 | `C:\PromeTools\Common\CommonScript\LoadRC.bat` / `UnloadRC.bat`（配合 CheckOut.dll，疑似加密狗） |
| 仿真器 | `C:\PromeTools\PrometheusSim\PrometheusSim.exe`（UE4 Windows 原生）+ WSL（`WinWSL.lnk` / WslGUI + VcXsrv） |
| QGC | `C:\PromeTools\QGroundControl\QGroundControl.exe` |
| 快捷方式目录 | `C:\Users\16782\Desktop\PrometheusTools\` |
| Python | `py` → 3.12.10（`C:\Users\16782\AppData\Local\Programs\Python\Python312`）；`python` 是 Microsoft Store 占位符，**不要用** |
| 已装 Python 包 | pip 25.0.1、PyQt5 5.15.11、PyQt5-Qt5 5.15.2、PyQtWebEngine 5.15.7 |
| FFmpeg | `C:\Windows\system32\ffmpeg.exe`，gyan.dev full build 2025-05-26 |
| Node / pnpm | v20.18.0 / 12.11.2（本项目暂不使用） |
| git | 2.47.0 |

## 7. 待验证清单（进入 P1 第一周完成）

| # | 待验证 | 方法 | 影响 |
| --- | --- | --- | --- |
| V1 | 遥控器能否切到 PX4 任务模式（AUTO.MISSION） | 不装桨，地面拨杆 + QGC 观察模式 | FR-4 是否可行（R1） |
| V2 | PrometheusSim 能否正常启动并连官方 GCS | 启动 sim + WSL + GCS | P3 联调环境（R5） |
| V3 | 官方 GCS 与 QGC 各自连接时的端口占用情况 | `netstat -ano` / Wireshark | 自研软件连接策略 |
| V4 | 吊舱 RTSP 是否支持多客户端同时拉流 | 两路 ffplay 同时拉 | 播放+录制能否用两条连接 |
| V5 | 地面站 55555 的 TCP 抓包（用官方 GCS 连一次） | Wireshark 过滤 `tcp.port==55555` | 协议对拍的真值来源 |
| V6 | 吊舱 RTSP 实际码率/关键帧间隔 | `ffprobe` | 录制/延迟参数 |

## 8. 协议定论（2026-11-28 二次研究，取代 §5 的推断）

完整版见 `docs/PROTOCOL.md`（含消息表、帧格式、控制语义、安全要求、抓包方案）。
参考实现已复制到 `tools/prom_protocol.py`、`tools/prom_client.py`（P3 移植进 `app/link/`）。

要点：
- 帧 = `'a''m' | uint32 len | uint8 msg_id | int8 sender_id | JSON 文本 | uint16 CRC16/ARC`（全小端，无鉴权）。
- 端口 = TCP 55555（地→机）+ **TCP 55556（机→地，地面必须 listen）** + UDP 8889（遥测 10Hz）；8890 点云已删除。
- **一条 TCP 连接只承载一条消息**，发完立即 close；先发 MODESELECTION(202){mode:1} 握手。
- **不监听 55556 → 机载约 5 秒后判定失联自动降落**（P3 最高优先级风险）。
- 2D Nav Goal(255) 在新固件里已被删除，新版走机载 rosbridge 9090。
