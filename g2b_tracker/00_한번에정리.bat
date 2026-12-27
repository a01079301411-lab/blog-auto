@echo off
chcp 65001 >nul
title 한번에 정리 - 한 번만 실행하면 됩니다
set APP=C:\나라장터\g2b_tracker
if not exist "%APP%\.env" set APP=%~dp0
cd /d "%APP%"
echo ============================================================
echo   한번에 정리: 이 창이 끝날 때까지 기다리기만 하세요.
echo   프로그램 폴더: %CD%
echo ============================================================
echo.
echo [1/5] 지워진 복사본을 가리키던 예약작업 정리
powershell -NoProfile -Command "Get-ScheduledTask | Where-Object { ($_.Actions | ForEach-Object { [string]$_.Execute + ' ' + [string]$_.Arguments }) -match 'blog-auto-claude' } | ForEach-Object { Unregister-ScheduledTask -TaskName $_.TaskName -TaskPath $_.TaskPath -Confirm:$false; '  지움: ' + $_.TaskName }"
if exist "C:\나라장터\blog-auto-claude-magical-darwin-l927px\g2b_tracker\.env" (echo   복사본에 키가 있어 지우지 않았어요) else (if exist "C:\나라장터\blog-auto-claude-magical-darwin-l927px" rmdir /s /q "C:\나라장터\blog-auto-claude-magical-darwin-l927px")
echo.
echo [2/5] 매일 자동 실행을 이 폴더로 다시 등록 (추적 07:40, 메일 08:30~)
schtasks /Create /SC DAILY /TN "G2B_Tracker" /TR "\"%CD%\auto_run.bat\"" /ST 07:40 /F
schtasks /Create /SC DAILY /TN "G2B_Mail" /TR "\"%CD%\auto_mail.bat\"" /ST 08:30 /RI 30 /DU 10:00 /F
powershell -NoProfile -Command "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew; Set-ScheduledTask -TaskName G2B_Tracker -Settings $s | Out-Null"
powershell -NoProfile -Command "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew; Set-ScheduledTask -TaskName G2B_Mail -Settings $s | Out-Null"
echo.
echo [3/5] 최신 버전으로 업데이트 (자동 백업 포함)
python src\update.py
echo.
echo [4/5] 지난 36개월 이사 계약에서 관공서 담당자 다시 모으기 (몇 분 걸려요)
python src\main.py --history 36 --quiet
echo.
echo [5/5] 오늘 공고 추적
python src\main.py
echo.
echo ============================================================
echo   끝! 앞으로는 아무것도 안 하셔도 매일 아침 자동입니다.
echo   업데이트가 필요하면 이 폴더의 업데이트.bat 만 누르세요.
echo ============================================================
pause
