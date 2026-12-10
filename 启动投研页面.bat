@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   A股投研终端 · 本地服务（启动即抓最新数据）
echo   自选池见 watchlist.json，抓完自动重算
echo ============================================
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" astock_agents\server.py --port 8848
) else (
  python astock_agents\server.py --port 8848
)
echo.
echo 服务已退出。
pause
