# 生成桌面快捷方式（可重复执行；移动项目目录后重新跑一次即可）
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_shortcuts.ps1
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $root 'assets\icon.ico'
if (-not (Test-Path $icon)) {
    Write-Host '未找到 assets\icon.ico，先运行 tools\make_icon.ps1' -ForegroundColor Yellow
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'make_icon.ps1')
}

$desktop = [Environment]::GetFolderPath('Desktop')
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$sh = New-Object -ComObject WScript.Shell

$defs = @(
    @{ Name = 'SU17U 地面站'; Args = "-NoProfile -ExecutionPolicy Bypass -File ""$root\launch.ps1"""; Desc = '启动 SU17U 自研地面站（真实模式：RTSP + MAVLink）' },
    @{ Name = 'SU17U 地面站（演示）'; Args = "-NoProfile -ExecutionPolicy Bypass -File ""$root\launch.ps1"" -Demo -DemoMission"; Desc = '无飞机演示模式：合成遥测 + 本地测试视频 + 自动下发目标点' },
    @{ Name = 'SU17U 链路自检'; Args = "-NoProfile -ExecutionPolicy Bypass -File ""$root\tools\check_link.ps1"" -Wait -Scan"; Desc = '检查图传链路、机载电脑、吊舱 RTSP、飞控 MAVLink' }
)

foreach ($d in $defs) {
    $lnkPath = Join-Path $desktop ($d.Name + '.lnk')
    $lnk = $sh.CreateShortcut($lnkPath)
    $lnk.TargetPath = $ps
    $lnk.Arguments = $d.Args
    $lnk.WorkingDirectory = $root
    $lnk.Description = $d.Desc
    if (Test-Path $icon) { $lnk.IconLocation = "$icon,0" }
    $lnk.Save()
    Write-Host ("已创建: " + $lnkPath) -ForegroundColor Green
}
Write-Host '完成。' -ForegroundColor Green
