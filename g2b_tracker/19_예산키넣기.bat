@echo off
chcp 65001 >nul
cd /d "%~dp0"
python src\key_lofin.py
pause
