# 技术设计（P1/P2）

> 对齐 `docs/PRD.md`。本文只描述**怎么做**，需求以 PRD 为准。

## 1. 总体架构

单进程应用，内部按线程/子进程隔离三条链路，**任何网络 IO 都不在 Qt 主线程**。

```
                    ┌──────────────────────────── SU17U-GCS (Windows) ───────────────────────────┐
                    │                                                                          │
  RTSP 192.168.1.99 │  ┌──────────────┐   QImage    ┌────────────────┐   信号/槽   ┌─────────┐  │
  ────────────────► │  │ VideoWorker  │────────────►│                │◄────────────│         │  │
                    │  │ (QThread +   │             │   MainWindow   │             │  Qt UI  │  │
                    │  │  ffmpeg 子进程)│             │  (PyQt5)       │             │  Widgets│  │
                    │  └──────┬───────┘             │                │             └─────────┘  │
                    │         │ remux mp4           └───────┬────────┘                          │
                    │         ▼                             │ 只读快照/信号                       │
                    │  flights/*/video.mp4                  ▼                                   │
                    │                              ┌──────────────────┐                          │
  MAVLink UDP 1120  │  ┌──────────────┐            │  FlightService   │  ◄── REST/WS  ── 其他项目 │
  ◄───────────────► │  │ MavlinkWorker│───────────►│  (状态机 + 校验)  │       127.0.0.1:8000    │
                    │  │ (QThread)    │  遥测 dict  │  单例状态源       │                         │
                    │  └──────────────┘            └──────────────────┘                          │
                    └──────────────────────────────────────────────────────────────────────────┘
```

**单一事实源**：`FlightService` 持有最新遥测、连接状态、任务状态；Qt UI 通过信号订阅，FastAPI 通过快照读取。二者都不直接碰 socket。

## 2. 模块划分与目录

```
su17u-gcs/
├── docs/                     # PRD、研究备忘、设计
├── app/
│   ├── main.py               # 入口：起 UI + 起服务线程
│   ├── config.py             # 配置（IP/端口/RTSP/参数默认值），支持 config.json 覆盖
│   ├── core/
│   │   ├── state.py          # FlightState 数据类 + 线程安全快照
│   │   ├── events.py         # 进程内事件总线（告警/状态变更）
│   │   └── geo.py            # WGS84 距离/方位/ENU 换算（纯函数，必测）
│   ├── link/
│   │   ├── mavlink_client.py # pymavlink 封装：连接/心跳/遥测/任务上传
│   │   └── mission.py        # 航点构造、校验、上传、到达判定
│   ├── video/
│   │   ├── pipeline.py       # ffmpeg 子进程：解码到 stdout + 同时 mp4 remux
│   │   ├── recorder.py       # 录制控制、文件命名、磁盘检查
│   │   └── snapshot.py       # 截图
│   ├── ui/
│   │   ├── main_window.py    # 三区布局
│   │   ├── video_view.py     # 视频显示 + OSD 叠加
│   │   ├── map_view.py       # QML Map（WGS84 瓦片）+ 目标点交互
│   │   └── panels.py         # 状态面板、告警区、任务条、检查清单对话框
│   ├── service/
│   │   ├── api.py            # FastAPI 路由
│   │   └── ws.py             # WebSocket 遥测推送
│   └── logging_setup.py
├── tests/
│   ├── test_geo.py
│   ├── test_mission_validate.py
│   └── test_protocol_codec.py   # P3：与 DLL 对拍
├── tools/
│   ├── probe_rtsp.py         # ffprobe 元信息
│   └── sniff_55555.md        # 抓包操作步骤
├── flights/                  # 飞行数据（gitignore）
├── config.json
├── pyproject.toml / requirements.txt
└── README.md
```

## 3. 视频管线（P1 关键）

**单一 RTSP 连接，双输出**，避免吊舱多客户端限制（待验证 V4）：

```bash
ffmpeg -hide_banner -loglevel warning \
  -rtsp_transport tcp -i "rtsp://192.168.1.99:1234/test.sdp" \
  -map 0:v -c:v copy -movflags +faststart "flights/<ts>/video.mp4"  \   # 零转码录制
  -map 0:v -vf scale=1280:720 -f rawvideo -pix_fmt bgra -            # 解码给界面
```

- 读 stdout 的原始帧（720p BGRA ≈ 3.7 MB/帧 → 92 MB/s，需要 `bufsize` 与读线程满速消费；1080p 直接读会更吃力，故显示降采样到 720p，**录制仍是 1080p 原样**）。
- 主线程只做 `QImage` 转换与 `setPixmap`；帧读取在 `QThread` 里阻塞 `read()`。
- 断流检测：ffmpeg 进程退出 或 5 s 无帧 → 指数退避重启（1/2/4/8 s 上限）。
- 备选实现：`PyAV`（若 pip 可用且愿意加依赖，可直接拿 `VideoFrame` 并 `remux`）。
- 截图：保存**当前显示帧**（720p）；如需 1080p 原图，用 ffmpeg 独立拉一帧（会多一条连接，视 V4 结果）。

## 4. MAVLink 链路（P1/P2）

- 连接：`mavutil.mavlink_connection('udpin:0.0.0.0:1120', source_system=255)`；飞机侧主动发到该端口（与 QGC 配置一致）。
- 请求数据流：`REQUEST_DATA_STREAM` 或 `SET_MESSAGE_INTERVAL`（PX4 用后者），至少开启 `ATTITUDE / GLOBAL_POSITION_INT / SYS_STATUS / BATTERY_STATUS / GPS_RAW_INT / HEARTBEAT / VFR_HUD / MISSION_CURRENT`。
- 遥测解析为 `FlightState`（WGS84 + 相对高度），10 Hz 写 CSV，5 Hz 推 UI/WS。
- **任务上传**（P2）：
  1. `MISSION_COUNT`(1) → 收 `MISSION_REQUEST_INT` → `MISSION_ITEM_INT`(lat/lon 为 int32 deg*1e7, alt 相对高度, `MAV_FRAME_GLOBAL_RELATIVE_ALT_INT`, `MAV_CMD_NAV_WAYPOINT`) → `MISSION_ACK`；
  2. 回读校验（`MISSION_REQUEST_LIST` 对拍）；
  3. 等待飞手拨杆切模式（**不调用 `set_mode`**，见 PRD C1）。
- 到达判定：本地用 `/api` 上报的 `GLOBAL_POSITION_INT` 与目标点算水平距离，≤3 m 且高度差 ≤1 m 持续 3 s。
- 中止：`MISSION_CLEAR_ALL`（清除航点）+ 本地停止监测；不 touch 模式。

## 5. 地图（P2）

- **QML `Map` + `Plugin(name="osm")` + 自定义 `osm.mapping.custom.host`**（QGC 同款思路），瓦片模板 `https://<host>/{z}/{x}/{y}.png`。
- 底图必须 **WGS84**：
  - 首选**天地图**（CGCS2000≈WGS84，无偏移，需申请 key，注意其瓦片为 TMS 行号，需 `{-y}` 处理）；
  - 兜底 **OSM/Esri**（境外源，可能慢，但坐标正确）；
  - **禁止**高德/腾讯/百度瓦片（GCJ-02/BD-09 偏移）。
- 缓存：`QNetworkDiskCache` 目录 `cache/tiles`，容量上限 2 GB；已缓存区域断网可用。
- 交互：单击落点 → 显示与起飞点连线 + 距离/方位 → 写入任务条；支持拖拽微调。

## 6. 服务接口（FastAPI）

- uvicorn 在独立线程运行，`127.0.0.1:8000`；CORS 仅本机。
- 契约见 PRD FR-6。错误码：

| code | 含义 |
| --- | --- |
| `NOT_CONNECTED` | 飞机未连接 |
| `CHECKLIST_INCOMPLETE` | 飞行前检查清单未完成 |
| `VALIDATION_FAILED` | 距离/高度/电量/GPS 校验失败（附原因） |
| `BUSY` | 已有任务在执行 |
| `VIDEO_UNAVAILABLE` | 视频流异常 |

- 指令接口幂等：`mission` 带 `client_request_id`，重复请求返回同一任务。

## 7. 线程/并发规则

| 组件 | 线程 | 规则 |
| --- | --- | --- |
| Qt UI | 主线程 | 只做渲染；不阻塞 |
| MavlinkWorker | QThread | 独占 socket；解析后发信号 |
| VideoWorker | QThread | 独占 ffmpeg 子进程与 stdout |
| uvicorn | 线程 | 只读写 `FlightState` 快照与事件队列，不直接操作 socket |
| 录制写盘 | VideoWorker 内 | 由 ffmpeg 自己做，Python 不碰视频字节 |

## 8. 依赖与安装

```
# 用 py（不要用 python，商店占位符）
py -m venv .venv
.venv\Scripts\activate
pip install PyQt5==5.15.11 pymavlink fastapi "uvicorn[standard]" pyserial numpy pytest
# ffmpeg 已在 PATH：C:\Windows\system32\ffmpeg.exe
```

`requirements.txt` 固定版本；不引入 OpenCV（用 ffmpeg 子进程即可，省 60 MB）。

## 9. 测试策略

- `test_geo.py`：已知坐标对（北京/成都）距离、方位、ENU 换算误差 <0.5 m。
- `test_mission_validate.py`：301 m 拒绝、高度越界拒绝、电量不足拒绝、清单未完成拒绝。
- `test_protocol_codec.py`（P3）：同一结构体分别用 Python 与 `libcommunication_x86_64.dll` 编码，逐字节比对；用 ctypes 调 DLL 的 `encodeMsg`/`checksum` 做真值（DLL 在 `C:\PromeTools\...`，测试机上存在才跑，标记为 skip）。
- 无飞机时：录制 5 min 样例视频 + 造 CSV 回放桩，跑通 UI 与校验逻辑。

## 10. P1 任务拆分（2 周，可按天对账）

| 天 | 任务 | 产出 |
| --- | --- | --- |
| D1 | 环境：venv、依赖、项目骨架、日志；跑通 V1/V3/V4 验证 | `requirements.txt`、验证记录 |
| D2–D3 | VideoWorker：ffmpeg 双输出、断流重连、Qt 显示 | 能播放，能同时录制 |
| D4 | 截图、录制控制、磁盘告警、视频状态栏 | FR-2 完成 |
| D5–D6 | MavlinkWorker：连接、心跳、遥测解析、断链检测 | 遥测面板可用 |
| D7 | OSD 叠加、CSV 日志、飞行目录 | FR-3/FR-5 部分完成 |
| D8 | FastAPI：`/state`、`/stream`（WS） | 其他项目可读 |
| D9 | 联调：真机对照 QGC 字段（AC-4） | 对照记录 |
| D10 | 缺陷修复、打包脚本、AC-1~AC-4 验收 | P1 交付 |

## 11. 已知技术风险（技术层）

| 风险 | 缓解 |
| --- | --- |
| 720p 原始帧通过管道吞吐瓶颈 | 先测 `ffmpeg -f rawvideo` 吞吐；不行改用 PyAV/`-vf fps=15` 降帧 |
| PyQt5 QtLocation 的 osm 自定义 host 在 5.15 上是否可用 | D1 用最小 QML 验证；不行改用 `QWebEngineView + Leaflet`（已装 PyQtWebEngine） |
| 吊舱 RTSP 只允许单客户端 | 用单连接 tee 方案（已设计） |
| Windows 防火墙拦截 UDP 1120 | 首次连接引导用户放行，检查清单里体现 |
| PX4 参数 `SYS_HITL`/数据流频率不足导致遥测稀疏 | 用 `SET_MESSAGE_INTERVAL` 强制 |

## 12. P1 实现状态与实测记录（2026-11-28）

### 12.1 已实现模块

| 模块 | 文件 | 状态 |
| --- | --- | --- |
| 配置 | `app/config.py` | ✅ 默认值 + `config.json` + 命令行覆盖 |
| 地理工具 | `app/core/geo.py` | ✅ WGS84 距离/方位/ENU 换算（19 个单测） |
| 状态源 | `app/core/state.py` | ✅ 遥测/视频/告警快照，线程安全 |
| 视频管线 | `app/video/pipeline.py` | ✅ ffmpeg 解码 → QImage，断流指数退避重连 |
| 录制 | `app/video/recorder.py` | ✅ `-c copy` 零转码 mp4，可优雅停止 |
| MAVLink | `app/link/mavlink_client.py` | ✅ UDP 1120 连接/心跳/超时/遥测解析/航点上传（仅真实链路） |
| 日志 | `app/core/flight_log.py` | ✅ `telemetry.csv` + `flight.json`，每次运行独立目录 |
| 服务 | `app/core/service.py`、`app/service/api.py`、`app/service/hub.py` | ✅ REST + WebSocket，录制/截图控制 |
| UI | `app/ui/*.py` | ✅ 三区布局 + OSD + 状态面板 + 告警 |
| 自测 | `app/main.py --selftest` | ✅ 7 项检查全通过，退出码 0 |

### 12.2 踩坑记录（重要，改动前先看）

1. **Windows 匿名管道读大块会整体挂起**：`stream.read(frame_size)` 会一直阻塞到凑满请求字节。
   必须按 64KB 分块循环读（见 `pipeline.py::_read_exact`）。
2. **ffmpeg 的 `-fflags nobuffer -flags low_delay` 与 `-stream_loop` 组合会把输出攒到文件 EOF**
   （首帧延迟约 10 秒）；去掉这两个参数后首帧 0.8 秒。已在 `_cmd()` 注释中标注，勿回退。
3. **`Popen(bufsize=frame_size)` 会创建超大管道缓冲**，改为 `bufsize=0` + 手动分块读。
4. **offscreen 平台 Qt 找不到字体目录**：设置 `QT_QPA_FONTDIR=C:\Windows\Fonts`；
   仅提示不影响功能（真实窗口模式无此问题）。
5. **`python` 是 Microsoft Store 占位符**：一律用 `py` 或 `.venv\Scripts\python.exe`。

### 12.3 自测与验收（AC-1 ~ AC-4）

```powershell
# 单元测试（纯函数，不含任何模拟数据）
.venv\Scripts\python.exe -m pytest

# 只读自检（不发送任何控制/任务指令）
.venv\Scripts\python.exe -m app.main --selftest 10 --port 8765

# 界面截图留档
.venv\Scripts\python.exe -m app.main --no-api --shot docs/images/real-mode-idle.png --shot-delay 6
```

自检项：`api_ready / telemetry_connected / telemetry_has_fix / video_playing / video_frames_gt_0 / record_started / snapshot_saved`。
检查项全部通过才返回 0；飞机链路未上线时如实返回 1（不会伪造通过）。

当前实测（2026-11-28，飞机侧主机不在线）：API ✅、视频 ❌（RTSP 不可达）、遥测 ❌（MAVLink 无数据）、
界面正确显示"无视频信号 / 等待 GPS 定位 / 状态 --"。留档：`docs/images/real-mode-idle.png`。

> 真机 AC-1~AC-4 需按 `docs/RESEARCH-NOTES.md §7` 的 V1~V6 验证清单实测。

## 13. P2 实现状态（2026-11-28）

### 13.1 已实现

| 功能 | 文件 | 说明 |
| --- | --- | --- |
| 目标校验 | `app/core/mission.py` | 距离≤300m、高度 1~30m、速度 1~5m/s、电量≥40%、GPS fix≥3 且卫星≥10、检查清单、距起飞点；单测覆盖全部拒绝分支 |
| 航点构造 | `app/core/mission.py` | `MISSION_ITEM_INT` + `MAV_FRAME_GLOBAL_RELATIVE_ALT_INT` + `NAV_WAYPOINT`，lat/lon ×1e7 编码 |
| 航点上传 | `app/link/mavlink_client.py` | MISSION_COUNT → MISSION_REQUEST_INT 循环 → MISSION_ITEM_INT → MISSION_ACK（15s 超时），清除走 MISSION_CLEAR_ALL |
| 任务状态机 | `app/core/service.py` | idle → uploading → uploaded → flying → arrived / failed / cleared；1Hz 更新距目标距离并判定到达（3m） |
| 检查清单 | `app/ui/mission_ui.py` | 7 项硬门禁，未全选则上传按钮禁用 |
| 相对视图 | `app/ui/mission_ui.py::MiniMap` | HOME 原点、北向上、飞机航向、目标连线、比例尺、点击选点（WGS84 反算经纬度） |
| 任务面板 | `app/ui/mission_ui.py::MissionPanel` | 经纬度/高度/速度输入、校验、上传（二次确认）、清除、检查清单 |
| API | `app/service/api.py` | `POST /mission`（含 confirm + 错误码）、`POST /mission/cancel`、`GET/POST /checklist`、`GET /mission` |

> **数据真实性原则**：软件没有任何模拟/演示数据源。验证只依赖 (1) 纯函数单测；(2) 真实链路；
> (3) 只读自检。没有数据时界面显示 `--` / 空状态，不显示伪造数值。

### 13.2 已知缺口（P2 剩余）

1. **真机未验证**：V1（遥控器能否切 PX4 任务模式）、V4（RTSP 多客户端）、V5（55555 抓包）仍需实测。
2. 任务执行中「距离目标」依赖遥测到位；真机上需确认 PX4 是否回传 `MISSION_CURRENT`（当前未用，仅本地计算距离）。
3. 真实飞行验收 AC-5（飞到目标点 ≤3m）尚未进行。

### 13.4 P2.1 瓦片地图（已完成）

- `app/core/tilemath.py`：WGS84 ↔ Web Mercator 纯函数（`lonlat_to_pixel` / `pixel_to_lonlat` / `tile_index` / `tile_bounds` / `meters_per_pixel`），6 个单测含柏林 z13 已知瓦片 (4400,2687)。
- `app/ui/tile_map.py`：XYZ 瓦片地图（OSM / Esri / 天地图三源，**全部 WGS84**），内存 + 磁盘缓存（`cache/tiles/<z>/<x>/<y>.png`），拖动平移、滚轮缩放、双击回中、单击选点、比例尺、归属标注；无瓦片时降级为深色网格仍可操作。
- **无定位不显示地图**：启动时没有真实定位数据，地图显示"等待 GPS 定位…"，不预置任何默认坐标。
- 视图切换：`MapView` 提供「瓦片地图 / 相对视图」两个 Tab，共用同一 `targetClicked`。
- 配置：`map_provider`（osm|esri|tianditu）、`map_zoom`、`map_key`（天地图 tk）、`map_cache_dir`。

**踩坑（重要）**：不能在 `paintEvent` 里直接发 `QNetworkAccessManager` 请求——实测会在 Qt 网络回调中重入导致 **access violation（0xC0000005 崩溃）**。正确做法：paint 只查缓存并把缺失瓦片放入 `_missing`，由 `QTimer.singleShot` 延后到 `_pump()` 统一发请求；`finished` 回调里也不直接 `update()`，改为 `QTimer.singleShot(0, self.update)`。


## 14. P3 Prometheus 官方协议（已实现，2026-11-28）

### 14.1 实现

| 能力 | 实现 |
| --- | --- |
| 帧编解码 | `app/link/prom_protocol.py`：`'am' + u32 len + u8 msg_id + i8 sender + JSON + u16 CRC16/ARC`，单测覆盖已知 CRC 值、帧布局、坏帧拒绝 |
| 客户端 | `app/link/prom_client.py`：QThread 内 3 个 socket —— 55555 发送（**一连接一帧，发完即关**）、55556 心跳监听（**必须**）、8889 UDP 遥测 |
| 握手 | 启动/未连上时每 3s 发 `MODESELECTION(202){mode:1,selectId:[uav_id]}`；失败不产生"任务失败"告警 |
| 遥测 | `UAVSTATE(1)` → 内部遥测（经纬度/位置 z/速度/姿态/电量/卫星/解锁/模式/定位源） |
| 控制状态 | `UAVCONTROLSTATE(9)` → 界面「控制状态」行（线上真实枚举 `COMMAND_CONTROL=2`） |
| 机载消息 | `TEXTINFO(3)` → 告警与日志；`HEARTBEAT(6)` → CPU/温度/节点；`PARAMSETTINGS(110)` → 功能脚本按钮表 |
| 设点飞行 | `UAVCOMMAND(108){Agent_CMD=4, Move_mode=8(LAT_LON_ALT)}`；**不发送 ARM/LAND/模式切换**（C1） |
| 清除/悬停 | `UAVCOMMAND(108){Agent_CMD=2 当前点悬停}` |
| 功能脚本 | `MODESELECTION(202){mode:8, cmd}` → 机载 `system(cmd)`（等价官方地面站按钮，C3） |
| 双链路 | `FlightService.switch_link_mode()`；UI 工具栏下拉，切换前二次确认；切换时清空旧遥测避免残留 |

### 14.2 安全注意事项（务必遵守）

1. **55556 心跳**：地面不监听 → 机载约 5 秒判定失联并自动降落。客户端启动即监听，停止时随线程关闭。
2. **端口互斥**：官方 GCS-Pro 也监听 55556，实测两者同时运行会 `WinError 10013` 绑定失败 → 先关官方 GCS 再切官方模式（C2）。
3. **切换链路会断开当前链路**：飞行中禁止切换（UI 有确认，但需要飞手判断）。
4. **LAT_LON_ALT 高度基准**官方未文档化 → 真机联调必须先小高度（≤2m）验证。
5. 不发送 `Agent_CMD=1/3`（Init_Pos_Hover/Land）、不发送 `UAVSETUP(109)`（ARMING/模式切换）。

### 14.3 验证（无飞机时能做的部分）

- 51 个单测全部通过，其中 13 个覆盖协议编解码与解析、5 个覆盖客户端（含本地回环收发、坏帧忽略）
- 官方模式启动冒烟：能绑定 55556 + 8889，向 `192.168.1.88:55555` 握手失败时如实告警、不崩溃（截图 `docs/images/prometheus-mode-idle.png`）
- **真机 AC-10~AC-14 未验证**：需机载上线后按 `docs/PROTOCOL.md` 的抓包方案对拍

## 15. 真机联调记录（2026-11-28，SU17 实机在线）

### 15.1 结论

| 项 | 实测 |
| --- | --- |
| 网络 | 本机 192.168.1.123/24；`.88` ICMP 不通但 **TCP 55555 通**；`.99` ping + RTSP 1234 通 |
| 视频 | `rtsp://192.168.1.99:1234/test.sdp` → h264 1920×1080 25fps；SU17-GCS 解码 720p 显示 24.6fps |
| 协议 | 心跳（TCP 55556）1Hz；UAVSTATE（UDP 8889）10Hz；UAVCONTROLSTATE/TEXTINFO/PARAMSETTINGS 正常 |
| 关键参数 | `ground_station_ip=192.168.1.123`、`location_source=10(MID360)`、`ROBOT_ID=1`、`swarm_data_update_timeout=5` |
| 遥测示例 | lat=30.785259, lon=103.861031, mode=ALTCTL, armed=False, batt=12%, GPS 0 星/fix=0, loc=MID360 |

### 15.2 联调中修复的问题

1. **握手只有一次不够**：机载要持续收到 MODESELECTION 才会推 UAVSTATE；改为「直到收到状态前每 3s 重发」。
2. **官方模式误报"链路中断"**：原来用 UAVSTATE 时间戳判链路；官方模式应看心跳 → 仅在 mavlink 模式做该判断。
3. **录制停止卡 8s**：RTSP `-c copy` 对 `q` 响应慢 → 等待 2s 后 terminate。
4. **默认链路**：MAVLink UDP 1120 实测无数据 → 默认改为 prometheus。

### 15.3 已实现但真机未验证的部分

- 定位源切换（写 ROS 参数）：代码与接口已就绪，室内切 GPS 无意义，需室外验证。
- 设点飞行（LAT_LON_ALT）：未执行（需飞手在场、电池 ≥40%、检查清单；当前电量 12%）。
- 功能脚本：该固件未下发 `load_functional_script/btnN` 参数表，脚本列表为空（接口已就绪）。
