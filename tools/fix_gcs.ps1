# 修复/重启官方 PrometheusGroundStation（解决"总是显示错误"）
#
# 现象与原因：
#   官方地面站是单实例程序（占用 TCP 55556）。若上一次实例卡死/未正常退出，
#   再次双击会新起一个进程并弹出「错误：该程序已经运行」，看起来就是"总是报错"。
#   另外它与 SU17-GCS 抢 55556，两个不能同时开。
#
# 本脚本做四件事：
#   1) 结束所有官方地面站进程（含卡死的）
#   2) 可选：结束 SU17-GCS / ffmpeg，释放 55556、8889、1120
#   3) 等待端口释放
#   4) 启动唯一一个官方地面站，并检查窗口是否正常响应
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\fix_gcs.ps1
#   powershell ... -File tools\fix_gcs.ps1 -KeepOurApp      # 不动 SU17-GCS
#   powershell ... -File tools\fix_gcs.ps1 -NoLaunch        # 只清理不启动
param(
    [string]$GcsExe = 'C:\PromeTools\PrometheusGroundStation-Pro\PrometheusGroundStation.exe',
    [switch]$KeepOurApp,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Continue'
Write-Host '=== 官方 Prometheus 地面站 修复/重启 ===' -ForegroundColor Cyan

if (-not (Test-Path $GcsExe)) {
    Write-Host "[错误] 找不到官方地面站: $GcsExe" -ForegroundColor Red
    Write-Host '       可用 -GcsExe 指定路径' -ForegroundColor Yellow
    exit 1
}

# 1) 结束所有官方地面站进程
$gcs = Get-Process PrometheusGroundStation -ErrorAction SilentlyContinue
if ($gcs) {
    foreach ($p in $gcs) {
        $state = if ($p.Responding) { '正常' } else { '未响应/卡死' }
        Write-Host ("  结束官方地面站 PID={0} ({1})" -f $p.Id, $state) -ForegroundColor Yellow
        Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host '  当前没有官方地面站进程' -ForegroundColor DarkGray
}

# 2) 结束可能的冲突进程
if (-not $KeepOurApp) {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*app.main*' } | ForEach-Object {
            Write-Host ("  结束 SU17-GCS PID={0}" -f $_.ProcessId) -ForegroundColor Yellow
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    Get-CimInstance Win32_Process -Filter "Name='ffmpeg.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

# 3) 等端口释放
Write-Host '  等待端口释放 (55556 / 8889)...' -ForegroundColor DarkGray
$ports = @(55556, 8889)
$deadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $deadline) {
    $busy = $false
    foreach ($port in $ports) {
        if (netstat -ano | Select-String ":$port\s") { $busy = $true }
    }
    if (-not $busy) { break }
    Start-Sleep -Milliseconds 500
}
foreach ($port in $ports) {
    if (netstat -ano | Select-String ":$port\s") {
        Write-Host ("  [警告] 端口 {0} 仍被占用，启动官方地面站可能失败" -f $port) -ForegroundColor Yellow
    } else {
        Write-Host ("  端口 {0} 已空闲" -f $port) -ForegroundColor DarkGray
    }
}

if ($NoLaunch) {
    Write-Host '完成（未启动，-NoLaunch）。' -ForegroundColor Green
    exit 0
}

# 4) 启动唯一实例
Write-Host '  启动官方地面站...' -ForegroundColor DarkGray
Start-Process -FilePath $GcsExe -WorkingDirectory (Split-Path $GcsExe)
Start-Sleep -Seconds 15

$started = Get-Process PrometheusGroundStation -ErrorAction SilentlyContinue
if (-not $started) {
    Write-Host '[失败] 地面站没有启动起来' -ForegroundColor Red
    exit 1
}
foreach ($p in $started) {
    $title = $p.MainWindowTitle
    $respond = $p.Responding
    if ($title -eq '错误') {
        Write-Host ("[失败] PID={0} 仍弹出「错误」对话框（通常是残留实例/端口冲突）" -f $p.Id) -ForegroundColor Red
    } elseif ($respond) {
        Write-Host ("[成功] PID={0} 窗口='{1}' 响应正常" -f $p.Id, $title) -ForegroundColor Green
    } else {
        Write-Host ("[警告] PID={0} 窗口='{1}' 未响应（可能仍在初始化）" -f $p.Id, $title) -ForegroundColor Yellow
    }
}
Write-Host ''
Write-Host '提示：官方地面站与 SU17-GCS 都会监听 55556，二者只能开一个。' -ForegroundColor Cyan
Write-Host '      使用 SU17-GCS 前请关闭官方地面站；反过来同理。' -ForegroundColor Cyan
