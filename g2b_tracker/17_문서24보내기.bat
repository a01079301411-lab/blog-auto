@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 문서24 공문 보내기
python src\docu24.py & pause
