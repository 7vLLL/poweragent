@echo off
chcp 65001 >nul
title EasyEDA Bridge
set "CORE=D:\poweragent\tools\start-bridge.bat"
if not exist "%CORE%" (
  echo.
  echo   找不到 %CORE%
  echo   请确认项目在 D:\poweragent
  echo.
  pause
  exit /b 1
)
call "%CORE%"
