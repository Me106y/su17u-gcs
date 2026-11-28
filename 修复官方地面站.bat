@echo off
REM 双击运行：修复并重启官方 Prometheus 地面站（解决"总是显示错误"）
REM 原理：官方地面站是单实例程序；残留/卡死的实例会占用 TCP 55556，
REM       再次启动就会弹「错误：该程序已经运行」。本脚本先清理再只启动一个。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\fix_gcs.ps1" %*
echo.
pause
endlocal
