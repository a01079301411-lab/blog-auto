@echo off
chcp 65001 >nul
cd /d "%~dp0"
python src\fix_update.py
pause
