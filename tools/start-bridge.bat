@echo off
chcp 65001 >nul
title EasyEDA Bridge - poweragent
cd /d "%~dp0easyeda-api"

where node >nul 2>&1
if errorlevel 1 (
  echo.
  echo   未找到 node：请安装 Node.js 18 以上，或把 node 加入 PATH
  echo.
  pause
  exit /b 1
)

if not exist node_modules\ws (
  echo 正在安装依赖 ws ...
  call npm install --silent --no-audit --no-fund
)
if not exist node_modules\ws (
  echo.
  echo   依赖安装失败，请检查网络后重试，或手动执行 npm install
  echo.
  pause
  exit /b 1
)

echo.
echo   端口 49620-49629，保持本窗口打开；关闭窗口即断开
echo   连上后浏览器打开 http://127.0.0.1:49620/health 应看到 edaConnected: true
echo.
node scripts/bridge-server.mjs
echo.
echo   桥接已退出。若上面写着 EADDRINUSE，说明已有一个桥接在跑，
echo   先结束多余的 node 进程再双击。
echo.
pause
