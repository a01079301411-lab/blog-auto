@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo 지난 3년 이사 계약 기관을 받아서 계약기관 편지 대상으로 넣고 보고합니다.
python src\update.py --quiet & python src\main.py --contracts 36
pause
