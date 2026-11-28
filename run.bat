@echo off
REM SU17U-GCS 启动脚本（Windows）
REM 用法：run.bat            真实模式
REM       run.bat --demo     演示模式（无飞机可看界面）
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] 未找到 .venv，请先执行: py -m venv .venv --system-site-packages
  exit /b 1
)
".venv\Scripts\python.exe" -m app.main %*
endlocal
