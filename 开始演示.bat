@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set "PROJ=D:\poweragent"
if not exist "%PROJ%\demo.py" goto nofile
cd /d "%PROJ%"
set "PYEXE="
if not defined PYEXE for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~D\python.exe" set "PYEXE=%%~D\python.exe"
if not defined PYEXE for /d %%D in ("D:\workbuddy\.workbuddy\binaries\python\versions\*") do if exist "%%~D\python.exe" set "PYEXE=%%~D\python.exe"
if not defined PYEXE for %%P in (python.exe) do if not "%%~$PATH:P"=="" set "PYEXE=%%~$PATH:P"
if not defined PYEXE goto nopython
if not exist "%PYEXE%" goto nopython
mode con: cols=112 lines=46 >nul 2>&1
title poweragent demo
rem 录屏前清理残留客户端：多个实例会让第一次 gen 失败并触发改名重试
taskkill /IM lceda-pro.exe /F >nul 2>&1
timeout /t 2 /nobreak >nul
echo   [已清理残留的 lceda-pro 进程，保证从干净状态开始]
"%PYEXE%" demo.py --wait --open %*
if errorlevel 1 pause
goto end
:nopython
echo.
echo   Python 3.10+ not found.
echo   Install Python, or run demo.py from an environment that has it.
echo.
pause
goto end
:nofile
echo.
echo   Cannot find D:\poweragent\demo.py
echo   Check that the project folder still exists.
echo.
pause
:end
