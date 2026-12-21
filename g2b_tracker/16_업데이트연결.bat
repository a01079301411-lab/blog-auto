@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 업데이트 연결 - 한 번만 하면 됩니다
python src\update_key.py
pause
