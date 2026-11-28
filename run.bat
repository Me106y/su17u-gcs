@echo off
REM SU17U-GCS 启动入口（Windows 双击/命令行均可用）
REM 用法：run.bat            真实模式
REM       run.bat --demo     演示模式（无飞机可看界面）
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [首次运行] 创建虚拟环境...
  py -m venv .venv --system-site-packages
  if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] 虚拟环境创建失败，请确认已安装 Python 3.12：py -V
    pause
    exit /b 1
  )
  echo [首次运行] 安装依赖（需要联网）...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
)

".venv\Scripts\python.exe" -m app.main %*
set CODE=%ERRORLEVEL%
if not "%CODE%"=="0" (
  echo.
  echo 程序退出码: %CODE%
  echo 可运行 tools\check_link.ps1 做链路自检。
  pause
)
endlocal
