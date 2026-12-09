@echo off
chcp 65001 >nul
title EasyEDA Bridge - poweragent
cd /d "%~dp0easyeda-api"
if not exist node_modules\ws (
  echo 正在安装依赖 ws ...
  call npm install --silent --no-audit --no-fund
)
if not exist node_modules\ws (
  echo 依赖安装失败，请检查网络或手动执行 npm install
  pause
  exit /b 1
)
echo.
echo 端口: 49620-49629    关闭本窗口即断开
echo 连上后浏览器打开 http://127.0.0.1:49620/health 应看到 edaConnected: true
echo.
node scripts/bridge-server.mjs
pause
