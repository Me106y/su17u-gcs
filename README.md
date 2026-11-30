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
| **P1 视频 + 遥测** | ✅ 代码完成 | 真实链路待联调（当前飞机侧主机未上线） |
| **P2 GPS 设点飞行** | ✅ 代码完成 | 校验/上传/到达/清单/告警/API/瓦片地图；真实飞行待联调 |
| **P2.1 瓦片地图** | ✅ 完成 | WGS84 瓦片（OSM/Esri/天地图）+ 磁盘缓存 + 离线降级 |
| **P3 Prometheus 协议** | ✅ **已真机联调** | 遥测/控制状态/心跳/定位源/参数读写；视频与遥测均实测通过 |

## 快捷启动（桌面）

首次使用执行一次（会在桌面创建 3 个带图标的快捷方式；移动项目目录后重跑即可）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_shortcuts.ps1
```

主快捷方式**直接指向 `pythonw.exe`，双击就是 Qt 窗口，没有黑色控制台窗口**：

| 桌面快捷方式 | 行为 |
| --- | --- |
| **SU17U 地面站** | 直接打开 Qt 界面（真实链路：拉吊舱 RTSP + 监听 MAVLink UDP 1120） |
| **SU17U 地面站（调试窗口）** | 带控制台日志启动，排查问题时用（能看到退出码/报错） |
| **SU17U 链路自检** | 检查图传链路 / 机载电脑 / 吊舱 RTSP / 飞控 MAVLink，并给出结论 |

无控制台模式下若启动失败，会弹出「SU17U-GCS 启动失败」系统对话框（不会"双击没反应"），完整日志始终在 `logs/gcs.log`。

命令行等价用法：

```powershell
.\launch.ps1                         # 真实模式（带控制台日志）
.\launch.ps1 -Selftest 10            # 只读自检（不下发任何指令）
.\tools\check_link.ps1 -Scan -Wait   # 链路自检
.\run.bat                            # 直接跑 python
```

启动器行为：`.venv` 不存在时自动创建并安装依赖；程序异常退出时保留窗口并提示。

图标重新生成：`powershell -File tools\make_icon.ps1`（输出 `assets/icon.ico` / `assets/icon-256.png`）。

## 快速开始

```powershell
# 首次：创建虚拟环境（复用已装的 PyQt5）
py -m venv .venv --system-site-packages
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 启动（需要飞机链路在线：RTSP + MAVLink）
.\run.bat

# 单测 / 只读自检
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m app.main --selftest 10 --port 8765
```

**数据真实性原则：本软件只接真实链路，没有任何 mock/演示数据源。**
没有数据时界面显示 `--` 或"无视频信号 / 等待 GPS 定位"，绝不显示伪造数值。

界面预览（当前无飞机链路时的真实状态）：[真实模式空状态](docs/images/real-mode-idle.png)

## 链路模式（标准 / 官方）

工具栏「链路」下拉可切换，运行时会断开当前链路并重建（切换前会二次确认）：

| 模式 | 用途 | 关键点 |
| --- | --- | --- |
| **MAVLink（标准）** | 遥测 + 航点上传 + PX4 原生任务 | UDP 1120；与 QGC 同款；不依赖机载软件 |
| **Prometheus（官方协议）** | 官方地面站等价能力：状态/控制状态/定位源/功能脚本 | TCP 55555 发送（一连接一帧）、**必须监听 TCP 55556 心跳**、UDP 8889 遥测；与官方 GCS-Pro 互斥 |

> ⚠️ 官方模式下**必须**保持 55556 心跳监听：机载连不上会累计 5 次（约 5 秒）判定地面失联并**自动降落**。
> ⚠️ 官方 GCS-Pro 与我们的软件都监听 55556，**不能同时运行**（先关官方 GCS 再切官方模式）。
> 默认配置已设为 `prometheus`：本机 SU17 实测 MAVLink UDP 1120 无数据，官方协议才是可用路径。

### 定位源（GPS / MID360 / VIO）

工具栏「定位源」下拉 + 「切换定位源」写入机载 ROS 参数
`/uav_control_main_1/control/location_source`（GPS=4 / MID360=10 / BSA_SLAM=11 …），操作前会二次确认。

> 当前实测：机载定位源为 **MID360**，室内 **GPS 0 星 / fix=0** 属正常（无星）。
> **重要**：定位源为 MID360/VIO 时，界面经纬度 = 机载固定全局原点 + 局部里程计，**不是实时 GPS**，
> 可能出现"人在杭州、坐标显示成都"的情况（原点在成都）。界面会标红并提示"（非GPS推算）"。
> 室外切到 GPS 后，界面 GPS 行会显示星数与经纬度。PX4 的 `EKF2_AID_MASK` / `EKF2_HGT_MODE` /
> `GPS_1_CONFIG` 等飞控参数**不在私有协议范围内**，仍需官方 GCS 或 MAVLink 配置。

## 官方 PrometheusGroundStation 报“错误”怎么办

**现象**：双击官方地面站只弹一个「错误」小窗，或主界面卡到「未响应」。

**原因**：官方地面站是**单实例**程序，会占用 **TCP 55556**。如果上一次实例没有正常退出
（卡死、飞机断电后连接超时、或被强行关闭），再次双击就会新起一个进程，并弹
「错误：该程序已经运行」；那个残留实例可能已经在后台卡死，于是"每次都报错"。
另外它与 SU17-GCS 抢 55556，两个不能同时开。

**修复**：双击项目根目录的 **`修复官方地面站.bat`**（等价于运行
`tools\fix_gcs.ps1`）。它会：
1. 结束所有官方地面站进程（含卡死的）；
2. 结束 SU17-GCS / ffmpeg，释放 55556 / 8889 / 1120（`-KeepOurApp` 可保留）；
3. 等端口释放；
4. 只启动一个官方地面站，并检查窗口是否正常响应。

**使用顺序**：要开官方 GCS → 先关 SU17-GCS；要开 SU17-GCS → 先关官方 GCS。
官方 GCS 的 UAV1 连接配置为 `192.168.1.88:55555`，视频流地址
`rtsp://192.168.1.99:1234/test.sdp`（本次已修复并保存）。

## 真机联调记录（2026-11-28）

| 项目 | 结果 |
| --- | --- |
| 机载电脑 192.168.1.88 | ICMP 不通（防火墙），**TCP 55555 可连** |
| 吊舱 192.168.1.99 | ping 通，**RTSP 1234 可连**：h264 1920×1080 25fps |
| 链路 | Prometheus 协议：心跳 1Hz、UAVSTATE 10Hz、控制状态、参数表全部收到 |
| 视频 | SU17-GCS 显示 24.6~26 fps、录制/截图正常（源 1080p → 显示 720p） |
| 遥测 | 经纬度/模式/解锁/电量/GPS/定位源/距起飞点 全部真实显示 |
| 官方 GCS-Pro | UAV1 = 192.168.1.88:55555 配置正确；**视频流地址原为空**，已设为 `rtsp://192.168.1.99:1234/test.sdp` 并保存 |
| 已知限制 | 官方 GCS 与 SU17-GCS 抢 55556；实测电量 12% 需充电 |

## 悬停 / 降落（软件命令，不负责解锁）

界面底部「设点飞行」一行的 **「悬停」「降落」「云台锁定」** 按钮（与「清除航点」「检查清单」同一行）；API：`POST /api/v1/flight/command {"action": "hover"|"land", "confirm": true}`；
命令行：`tools/flight_cmd.py --hover --confirm` / `--land --confirm`（先运行 `--status` 查看条件是否满足）。

### 右侧状态面板：遥控器拨杆 + 解锁提示

- 右侧「状态」新增 **SWA / SWB / SWC / SWD** 四行，实时显示档位（最上/中间/最下）+ PWM + 含义：
  - SWA：上锁档 / 解锁档
  - SWB：INIT / 遥控器位置控制 / **命令控制 COMMAND_CONTROL**
  - SWC：正常 / **紧急停桨**（下拨时标红）
  - SWD：正常 / **降落模式 LAND_CONTROL**
- **「解锁」行右侧直接显示提示**：未解锁时显示「SWA 下拨 2 秒解锁」（悬停可看完整步骤：SWC 须在最上、电池 ≥40%、SWA 下拨保持 2 秒）
- 数据来源：PX4 MAVLink `RC_CHANNELS` + 参数 `RC_MAP_ARM_SW/MODE_SW/KILL_SW/OFFB_SW`（读不到时默认通道 5~8）；只读，不发任何控制指令
- 飞机未上电时显示「--（未收到遥控器数据）」

**安全设计**：软件**不做解锁、不切模式、不负责起飞**，只在满足以下全部条件时才允许发送：

1. 已解锁（`armed=true`）——用遥控器解锁；
2. 控制状态 = `COMMAND_CONTROL`——遥控器 SWB 拨到最下方；
3. 链路正常（Prometheus 官方协议）。

### 遥控器解锁 / 操作流程（来自阿木 SU17 官方手册）

| 拨杆 | 功能 |
| --- | --- |
| **SWA** | 解锁/上锁：**拨到最下方保持 2 秒 = 解锁**；拨回最上方 = 上锁 |
| **SWB** | 控制模式：最上 = INIT（初始化）；中间 = RC_POS_CONTROL（遥控器位置控制）；**最下 = COMMAND_CONTROL（命令控制/OFFBOARD）** |
| **SWC** | 紧急停桨：下拨立即锁桨（紧急情况用） |
| **SWD** | 在 COMMAND_CONTROL 下拨到最下方 = LAND_CONTROL（降落模式） |

户外测试推荐流程：

1. 所有拨杆先置于最上方；开机后确认电量 ≥40%、GPS ≥10 星（如用 GPS 定位）；
2. **SWA 拨到最下方保持 2 秒** → 解锁（电机怠速）；
3. 缓慢推油门（美国手左摇杆）起飞到 1~2 m，松杆悬停；
4. **SWB 拨到最下方** → 进入 COMMAND_CONTROL（OFFBOARD，飞机会保持位置）；
5. 在地面站点「悬停」验证当前位置保持，再点「降落」验证自动降落；
6. 降落稳定后油门最低保持 3 秒自动上锁；或 SWA 拨回最上方；
7. 任何异常：**SWB 拨回最上方**改遥控器控制手动降落，必要时 **SWC 下拨**紧急停桨。

## HTTP API（Swagger UI）

地面站启动后，浏览器打开 **<http://127.0.0.1:8000/docs>** 即可测试；界面工具栏也有
**「API 文档」** 按钮。备用文档 `/redoc`，OpenAPI JSON `/openapi.json`。

### 唯一视频接口：获取视频流 URL

```http
GET /api/v1/video/url/{suffix}
```

- 返回：**纯文本** `rtsp://<无人机IP>:<端口>/<后缀>`
- 后缀（suffix）只写名字会自动补 `.sdp`：`/test` → `/test.sdp`
- `port` 留 **0**（默认）表示自动；手填端口会用 RTSP OPTIONS 握手校验，
  不是真正的 RTSP 服务（比如吊舱上的 8888 是别的服务）会返回 503 而不是假地址
- 自动发现同样做 **RTSP 握手**校验，不会把"只是端口开着"的服务误认成视频流
- 无人机 IP **自动配置**：自动扫描本机**以太网**网段中开启 RTSP 端口（1234/554）的主机，
  不写死 IP，换一个现场部署也能用（自动跳过 Tailscale/VMware/Docker 等虚拟网卡）
- 可覆盖：
  - 请求参数 `?drone=192.168.1.99` 临时指定 IP
  - `config.json` 里 `"drone_ip": "192.168.1.99"` 固定（现场长期部署推荐）
  - `"rtsp_port": 1234` 指定默认端口

示例：

```bash
curl "http://127.0.0.1:8000/api/v1/video/url/test.sdp"
# -> rtsp://192.168.1.99:1234/test.sdp

curl "http://127.0.0.1:8000/api/v1/video/url/live/stream1.sdp"
# -> rtsp://192.168.1.99:1234/live/stream1.sdp
```

### 遥测只读接口（Swagger「遥测」分组）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/telemetry/battery` | 电量：`battery_pct` / `battery_voltage` / `low_battery` |
| GET | `/api/v1/telemetry/position` | 位置：`lat` / `lon` / `location_source` / `gps{satellites,fix_type,ready}` |
| GET | `/api/v1/telemetry/altitude` | 高度：`alt_rel_m`（相对起飞点）/ `alt_msl_m`（海拔） |

飞机未上电或未连接时仍返回 200，相关字段为 `null`，并带 `note` 说明（不会伪造数据）。

未发现无人机（没插网线/吊舱没上电）时返回 **HTTP 503**，并提示检查网线/图传或配置 `drone_ip`。
Swagger 里视频分组只保留这一个接口；其余视频控制（视频源设置、录制、截图）仍保留在
`/api/v1/video/source`、`/record`、`/snapshot`，但不占用 Swagger 版面。

## 视频源（在界面里直接看/改）

- **状态栏常驻显示当前视频源**：`视频源 rtsp://192.168.1.99:1234/test.sdp`
- 工具栏 **「视频源…」**：可查看、用 `ffprobe` 测试、修改后**热切换**（无需重启软件）
- API：`GET /api/v1/video/source`、`POST /api/v1/video/source {"url": "rtsp://..."}`

## GPS 启用记录（2026-11-28，已按 PX4 官方参数表修正）

> ⚠️ **重要修正**：最初把 `GPS_1_CONFIG` 当成"启用开关"填了 1、把 `EKF2_HGT_MODE` 填了 2，都是错的：
> - `GPS_1_CONFIG` 是「Main GPS 接在哪个串口」：0 Disabled / 101 TELEM1 / **201 GPS1** / 202 GPS2 …
> - `EKF2_HGT_MODE`：0 Baro / **1 GPS** / 2 Range sensor / 3 Vision（2 是测距仪，不是 GPS！）
> - `EKF2_AID_MASK` 位：0=GPS(1) 1=flow(2) 3=vision position(8) 4=vision yaw(16)

**正确目标值（写入后重启飞控）：**

| 参数 | 正确值 | 含义 |
| --- | --- | --- |
| `GPS_1_CONFIG` | **201** | Main GPS 接在「GPS 1」端口 |
| `GPS_1_GNSS` | **7** | GPS+SBAS+Galileo |
| `EKF2_AID_MASK` | **1**（或 3 = GPS+光流） | 使用 GPS 定位 |
| `EKF2_HGT_MODE` | **1** | 高度源 = GPS |
| `EKF2_GPS_CHECK` | 511 | 保持默认 |

机载 ROS 定位源：`/uav_control_main_1/control/location_source = 4`（GPS）。

**一键应用**（飞机上电、落地未解锁时）：

```powershell
.venv\Scripts\python.exe tools\enable_gps.py --read            # 先看当前值（会翻译成人话）
.venv\Scripts\python.exe tools\enable_gps.py --apply --mode gps  # 写入 + 重启飞控 + 读 GPS
# 想把光流也勾上（官方建议 GPS+光流更稳）：加 --with-flow
```

**回退到视觉/雷达（室内用）**：

```powershell
.venv\Scripts\python.exe tools\enable_gps.py --apply --mode vision
# 再把界面「定位源」切回 MID360
```

**当前状态**：飞机已关机；等上电后执行上面的 `--apply` 即可完成真正的 GPS 配置。
室内 0 星属正常（物理遮挡），到室外等星 ≥10、fix=3D 后经纬度才可用。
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
