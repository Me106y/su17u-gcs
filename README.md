# SU17U 无人机地面站（自研）

面向阿木实验室 **SU17-GPS 科研版**（SU17U-V2 系列）的自研地面站（GCS）。目标能力：

- **视频流回传**：机载云台 RTSP → Windows 实时显示（1080p25）+ 截图 + 零转码录制 mp4
- **GPS 设点飞行**：地图点选 / 输入经纬度 → 上传 PX4 航点 → 飞机飞抵目标点并悬停
- **服务化**：本机 FastAPI 暴露 REST / WebSocket，供其他项目调用
- **P3**：复刻 Prometheus 私有协议（TCP 55555），对齐官方地面站的状态/指令/脚本能力

## 当前状态

PRD 已定稿（v1.0），**尚未开始写代码**；下一步是 P1（视频 + 遥测，2 周）。

## 明确不做（见 PRD §2.2 / §5）

- ❌ 起飞、降落、模式切换、紧急接管 —— 永远由**遥控器**完成
- ❌ 自动避障 —— 本机无 MID360 / Orin，硬件不具备（v2 再评估）
- ❌ 室内 VIO / MID360 飞行、多机、公网部署
- ❌ 地面站并发（飞行时只允许一个地面软件连飞机）

## 文档

| 文档 | 说明 |
| --- | --- |
| [docs/PRD.md](docs/PRD.md) | **产品需求文档（定稿）**：目标、约束、FR、里程碑 P1/P2/P3、验收用例、风险 |
| [docs/TECH-DESIGN.md](docs/TECH-DESIGN.md) | 技术设计：架构、线程模型、视频管线、MAVLink 任务上传、地图、API、P1 任务拆分 |
| [docs/RESEARCH-NOTES.md](docs/RESEARCH-NOTES.md) | 调研事实备忘：硬件规格、IP/端口/RTSP、官方流程、协议符号表、待验证清单 |

## 关键技术约束（不可协商）

1. **遥控器是唯一安全兜底**——软件不发任何模式切换/解锁/起降指令。
2. **不碰机载**——不修改、不安装任何机载代码；仅通过官方协议触发机载已有脚本。
3. **WGS84 唯一坐标系**——禁止 GCJ-02 底图（会偏 50–500 m）。
4. **单程 ≤300 m、视距内**——受图传 600 m 上限与 16 min 续航限制。

## 硬件与链路

| 对象 | 地址 |
| --- | --- |
| 地面笔记本 | `192.168.1.123/24`，网关 `192.168.1.1` |
| 机载电脑 | `192.168.1.88`（官方 GCS：TCP `55555`） |
| 云台/吊舱 | `192.168.1.99`（RTSP `rtsp://192.168.1.99:1234/test.sdp`） |
| PX4 MAVLink | 地面端 UDP `1120`（与 QGC 同款） |

## 参考项目

- [Prometheus](https://github.com/amov-lab/Prometheus) —— 阿木官方飞控软件栈（含 `Modules/communication` 协议实现）
- [Prometheus 地面站-Pro 手册](https://docs.amovlab.com/su17u-v2-wiki/) —— 目标机型的官方文档
- [QGroundControl](https://github.com/mavlink/qgroundcontrol) —— MAVLink 参考实现
