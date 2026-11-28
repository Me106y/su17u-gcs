# SU17U-GCS 启动器：自动准备运行环境并启动地面站
# 用法：
#   .\launch.ps1              # 真实模式（RTSP + MAVLink）
#   .\launch.ps1 -Demo        # 演示模式（无需飞机）
#   .\launch.ps1 -Demo -DemoMission   # 演示模式并自动下发一个目标点
#   .\launch.ps1 -Selftest 20 # 无界面自测
param(
    [switch]$Demo,
    [switch]$DemoMission,
    [switch]$NoApi,
    [int]$Selftest = 0,
    [int]$ApiPort = 0,
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSCommandPath
Set-Location $root
$python = Join-Path $root '.venv\Scripts\python.exe'

function Pause-Exit([int]$code) {
    if (-not $NoPause -and -not $Selftest) {
        Write-Host ''
        Read-Host '按回车键关闭窗口'
    }
    exit $code
}

try {
    if (-not (Test-Path $python)) {
        Write-Host '[1/2] 首次运行：创建虚拟环境（复用系统已安装的 PyQt5）...' -ForegroundColor Cyan
        py -m venv .venv --system-site-packages
        if (-not (Test-Path $python)) { throw '虚拟环境创建失败，请确认已安装 Python 3.12（py -V）' }
        Write-Host '[2/2] 安装依赖（需要联网，约 1~2 分钟）...' -ForegroundColor Cyan
        & $python -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw '依赖安装失败' }
    }

    $appArgs = @('-m', 'app.main')
    if ($Demo) { $appArgs += '--demo' }
    if ($DemoMission) { $appArgs += '--demo-mission' }
    if ($NoApi) { $appArgs += '--no-api' }
    if ($Selftest -gt 0) { $appArgs += @('--selftest', "$Selftest") }
    if ($ApiPort -gt 0) { $appArgs += @('--port', "$ApiPort") }

    Write-Host ('启动: ' + $python + ' ' + ($appArgs -join ' ')) -ForegroundColor DarkGray
    & $python @appArgs
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        Write-Host "程序退出码: $code" -ForegroundColor Yellow
        Write-Host '若为视频/链路异常，可运行 tools\check_link.ps1 做链路自检。' -ForegroundColor Yellow
    }
    Pause-Exit $code
}
catch {
    Write-Host ''
    Write-Host ('启动失败: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host '排查：1) py -V 是否 3.12；2) .venv 是否完整；3) ffmpeg 是否在 PATH。' -ForegroundColor Yellow
    Pause-Exit 1
}
