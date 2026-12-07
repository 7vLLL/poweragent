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
"%PYEXE%" demo.py --wait --auto 10 --open %*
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
