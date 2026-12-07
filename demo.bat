@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
mode con: cols=112 lines=46 >nul 2>&1
title poweragent demo
python demo.py --wait %*
