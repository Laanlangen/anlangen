@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "runtime\python.exe" (
  echo 缺少 runtime\python.exe，安装包不完整，请重新解压。
  pause
  exit /b 1
)
"runtime\python.exe" launch.py %*
pause
