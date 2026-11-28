# SU17U 无人机地面站（自研）

面向阿木实验室 **SU17-GPS 科研版**（SU17U-V2 系列）的自研地面站（GCS）。目标能力：

- **视频流回传**：机载云台 RTSP → Windows 实时显示（1080p25）+ 截图 + 零转码录制 mp4
- **GPS 设点飞行**：地图点选 / 输入经纬度 → 上传 PX4 航点 → 飞机飞抵目标点并悬停
- **服务化**：本机 FastAPI 暴露 REST / WebSocket，供其他项目调用
- **P3**：复刻 Prometheus 私有协议（TCP 55555），对齐官方地面站的状态/指令/脚本能力

## 当前状态

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| PRD v1.0 | ✅ 定稿 | 需求、约束、里程碑、验收用例、风险表 |
| **P1 视频 + 遥测** | ✅ 代码完成，演示模式自测通过 | 待真机验证 AC-1~AC-4 |
| **P2 GPS 设点飞行** | ✅ 完成（代码 + 演示模式端到端验证） | 校验/上传/到达/清单/告警/API/瓦片地图全部可用 |
| **P2.1 瓦片地图** | ✅ 完成 | WGS84 瓦片（OSM/Esri/天地图）+ 磁盘缓存 + 离线降级 |
| P3 Prometheus 协议 | ⬜ 未开始 | 协议已逆向完成，见 [docs/PROTOCOL.md](docs/PROTOCOL.md) |

## 快捷启动（桌面）

首次使用执行一次（会在桌面创建 4 个带图标的快捷方式；移动项目目录后重跑即可）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_shortcuts.ps1
```

主快捷方式**直接指向 `pythonw.exe`，双击就是 Qt 窗口，没有黑色控制台窗口**：

| 桌面快捷方式 | 行为 |
| --- | --- |
| **SU17U 地面站** | 直接打开 Qt 界面（真实模式：拉吊舱 RTSP + 监听 MAVLink UDP 1120） |
| **SU17U 地面站（演示）** | 直接打开 Qt 界面（演示模式：合成遥测 + 本地视频 + 自动下发目标点） |
| **SU17U 地面站（调试窗口）** | 带控制台日志启动，排查问题时用（能看到退出码/报错） |
| **SU17U 链路自检** | 检查图传链路 / 机载电脑 / 吊舱 RTSP / 飞控 MAVLink，并给出结论 |

无控制台模式下若启动失败，会弹出「SU17U-GCS 启动失败」系统对话框（不会"双击没反应"），完整日志始终在 `logs/gcs.log`。

命令行等价用法：

```powershell
.\launch.ps1                 # 真实模式
.\launch.ps1 -Demo -DemoMission   # 演示模式 + 自动下发目标
.\tools\check_link.ps1 -Scan -Wait   # 链路自检
.\run.bat --demo             # 老入口（直接跑 python，不经过启动器）
```

启动器行为：`.venv` 不存在时自动创建并安装依赖；程序异常退出时保留窗口并提示。

图标重新生成：`powershell -File tools\make_icon.ps1`（输出 `assets/icon.ico` / `assets/icon-256.png`）。

## 快速开始

```powershell
# 首次：创建虚拟环境（复用已装的 PyQt5）
py -m venv .venv --system-site-packages
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 演示模式（无飞机、无 RTSP 也能看界面）
.\run.bat --demo

# 演示"设点飞行"全流程（自动下发 72m 目标并模拟飞到点）
.\run.bat --demo --demo-mission

# 真实模式（RTSP + MAVLink UDP 1120）
.\run.bat

# 单测 / 无界面自测（P1+P2 全链路）
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m app.main --demo --selftest 20 --port 8765
```

界面预览：[P1 视频+遥测](docs/images/p1-demo-ui.png) ｜ [P2 设点飞行](docs/images/p2-demo-mission.png) ｜ [P2 瓦片地图](docs/images/p2-map.png)

## 地图（WGS84）

- 默认 **OpenStreetMap**；`config.json` 里 `map_provider` 可切 `osm` / `esri` / `tianditu`（天地图需填 `map_key`）。
- 瓦片缓存 `cache/tiles/<z>/<x>/<y>.png`，已浏览区域断网仍可显示；无瓦片时降级为网格视图仍可点击选点。
- **禁止 GCJ-02 底图**（高德/腾讯/百度）：会与 GPS 产生 50~500m 系统性偏移（PRD 约束 C6）。

## HTTP API（供其他项目调用）

```bash
GET  /api/v1/state                  # 全量状态快照（遥测/视频/任务/清单）
WS   /api/v1/stream                 # 遥测推送（≥5Hz）
POST /api/v1/checklist              # {"ok": true}
POST /api/v1/mission                # {"lat":..,"lon":..,"alt_rel":5,"speed":3,"confirm":true}
POST /api/v1/mission/cancel         # 清除航点（不改变飞行模式）
POST /api/v1/video/record           # {"action":"start"|"stop"}
POST /api/v1/snapshot               # 截图
```

## 明确不做（见 PRD §2.2 / §5）

- ❌ 起飞、降落、模式切换、紧急接管 —— 永远由**遥控器**完成
- ❌ 自动避障 —— 本机无 MID360 / Orin，硬件不具备（v2 再评估）
- ❌ 室内 VIO / MID360 飞行、多机、公网部署
- ❌ 地面站并发（飞行时只允许一个地面软件连飞机）

## 文档

| 文档 | 说明 |
| --- | --- |
| [docs/PRD.md](docs/PRD.md) | **产品需求文档（定稿）**：目标、约束、FR、里程碑 P1/P2/P3、验收用例、风险 |
| [docs/TECH-DESIGN.md](docs/TECH-DESIGN.md) | 技术设计：架构、线程模型、视频管线、MAVLink 任务上传、地图、API、P1 任务拆分与踩坑记录 |
| [docs/RESEARCH-NOTES.md](docs/RESEARCH-NOTES.md) | 调研事实备忘：硬件规格、IP/端口/RTSP、官方流程、协议符号表、待验证清单 |
| [docs/PROTOCOL.md](docs/PROTOCOL.md) | Prometheus 私有协议说明书（P3 依据，含 55556 心跳红线） |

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
