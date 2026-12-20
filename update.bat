@echo off
cd /d "%~dp0"
echo ============================================
echo   Riz Edit Studio update
echo ============================================
set STUDIO_FROM_BAT=1
python -m shortform.update --desktop
if not errorlevel 1 goto done
python -c "import shortform" >nul 2>nul
if not errorlevel 1 goto failed
echo Python updater not available. Trying PowerShell...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; $url='https://github.com/a01079301411-lab/blog-auto/archive/refs/heads/claude/ecstatic-lamport-5i53ft.zip'; $root=(Get-Location).Path; $zip=Join-Path $env:TEMP 'shortform_update.zip'; $tmp=Join-Path $env:TEMP 'shortform_update'; Write-Host 'Downloading latest version...'; $tf=Join-Path $root 'github_token.txt'; if (-not (Test-Path $tf)) { Write-Host 'GitHub key (token) needed once. A browser opens: make a token with blog-auto Contents Read-only, then paste it here.'; Start-Process 'https://github.com/settings/personal-access-tokens/new'; $t=Read-Host 'Paste token'; if ($t) { Set-Content -Path $tf -Value $t.Trim() -Encoding ASCII } }; if (Test-Path $tf) { $tok=(Get-Content $tf -Raw).Trim(); Invoke-WebRequest -Uri 'https://api.github.com/repos/a01079301411-lab/blog-auto/zipball/claude/ecstatic-lamport-5i53ft' -Headers @{Authorization=('Bearer '+$tok); Accept='application/vnd.github+json'; 'User-Agent'='studio-updater'} -OutFile $zip -UseBasicParsing } else { Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing }; if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }; Expand-Archive -Path $zip -DestinationPath $tmp -Force; $src=(Get-ChildItem -Path $tmp -Directory)[0].FullName; $n=0; Get-ChildItem -Path $src -Recurse -File | ForEach-Object { $rel=$_.FullName.Substring($src.Length+1); $dest=Join-Path $root $rel; if ($rel -eq 'github_token.txt') { return }; if ($rel -eq 'update.bat') { $dest=$dest+'.new' }; if ($rel -eq 'settings.ini' -and (Test-Path $dest)) { return }; New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null; Copy-Item -Path $_.FullName -Destination $dest -Force; $n++ }; Remove-Item $tmp -Recurse -Force; Remove-Item $zip -Force; Write-Host ('Updated ' + $n + ' files.')"
if errorlevel 1 goto failed
echo Checking Python packages...
python -m pip install -q -r requirements.txt

:done
echo.
echo ============================================
echo  Update complete!
echo ============================================
pause
if exist update.bat.new (move /y update.bat.new update.bat >nul & exit /b 0)
exit /b 0

:failed
echo.
echo [FAILED] Update failed. Please send a screenshot of this window.
pause
if exist update.bat.new (move /y update.bat.new update.bat >nul & exit /b 1)
exit /b 1
