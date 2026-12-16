@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "runtime\python.exe" (
  echo 缺少 runtime\python.exe，安装包不完整，请重新解压。
  pause
  exit /b 1
)
echo 更新前请先关闭正在运行的工作台窗口。
"runtime\python.exe" updater.py %*
pause
