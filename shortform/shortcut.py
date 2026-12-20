"""바탕화면에 '숏폼 자동 편집기' 아이콘과 '리즈 편집 스튜디오 업데이트' 아이콘을 만든다 (Windows).

아이콘을 더블클릭하면 콘솔 창 없이 프로그램 창(pythonw -m shortform.start)이 뜨고,
영상 파일을 아이콘 위로 끌어다 놓으면 그 영상이 목록에 들어간 채로 열린다.
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "숏폼 자동 편집기.lnk"
ICON = os.path.join(ROOT, "shortform", "assets", "app_v2.ico")

# 경로는 환경 변수로 넘겨 PowerShell 따옴표 문제를 피한다
_PS = (
    "$d=[Environment]::GetFolderPath('Desktop');"
    "$name=$env:SF_NAME;"
    # 바탕화면이 원드라이브로 여러 컴퓨터에 동기화되면 아이콘 하나를 같이 쓰게 되어, 다른 컴퓨터에서는
    # 프로그램을 못 찾는다(흰 종이 아이콘). 그럴 땐 컴퓨터마다 이름이 다른 아이콘을 따로 만든다
    "if ($d -like '*OneDrive*') {"
    " $name=$env:SF_NAME.Replace('.lnk', ' (' + $env:COMPUTERNAME + ').lnk');"
    " $old=Join-Path $d $env:SF_NAME;"
    " if (Test-Path $old) { $o=(New-Object -ComObject WScript.Shell).CreateShortcut($old);"
    "  if (-not (Test-Path $o.TargetPath) -or -not (Test-Path $o.WorkingDirectory)) { Remove-Item $old -Force } } };"
    "$p=Join-Path $d $name;"
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
    # 이미 있어도 다른 컴퓨터 경로(바탕화면이 원드라이브로 동기화된 경우)나 예전 설정이면 고친다
    "if ((Test-Path $p) -and ($env:SF_FORCE -ne '1') -and ($s.TargetPath -eq $env:SF_TARGET)"
    " -and ($s.Arguments -eq [string]$env:SF_ARGS) -and ($s.WorkingDirectory -eq $env:SF_ROOT)"
    " -and ($s.IconLocation -like ($env:SF_ICON + '*'))) { exit 0 };"
    "$s.TargetPath=$env:SF_TARGET;"
    "$s.Arguments=[string]$env:SF_ARGS;"
    "$s.WorkingDirectory=$env:SF_ROOT;"
    "$s.IconLocation=$env:SF_ICON + ',' + $env:SF_ICON_IDX;"
    "$s.Description=$env:SF_DESC;"
    "$s.Save();"
    "try { ie4uinit.exe -show } catch {};"  # 바뀐 아이콘이 바로 보이게 아이콘 캐시 새로 고침
    "Write-Host 'created'"
)


def _pythonw() -> str:
    exe = sys.executable
    folder = os.path.dirname(exe)
    cand = os.path.join(folder, "pythonw.exe")
    return cand if os.path.exists(cand) else exe


UPDATE_NAME = "리즈 편집 스튜디오 업데이트.lnk"
UPDATE_ICON = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shell32.dll")


def _python_console() -> str:
    exe = sys.executable
    cand = os.path.join(os.path.dirname(exe), "python.exe")
    return cand if os.path.exists(cand) else exe


def create(force: bool = False) -> bool:
    """바탕화면 프로그램 아이콘을 만든다. 새로 만들었으면 True."""
    return _make(NAME, _pythonw(), "-m shortform.start", ICON, "롱폼 영상으로 숏폼을 자동으로 만들어요", force)


def create_update(force: bool = False) -> bool:
    """바탕화면에 '업데이트' 아이콘(update.bat 실행)을 만든다. 새로 만들었으면 True."""
    # 콘솔 창이 보이는 python.exe로 연다 (진행 상황과 열쇠 입력 칸이 보이게)
    return _make(UPDATE_NAME, _python_console(), "-m shortform.update --desktop", UPDATE_ICON + ",238",
                 "리즈 편집 스튜디오를 최신 버전으로 바꿔요", force)


def _make(name: str, target: str, args: str, icon: str, desc: str, force: bool) -> bool:
    if sys.platform != "win32":
        return False
    icon_file, _, idx = icon.partition(",")
    env = {**os.environ, "SF_NAME": name, "SF_TARGET": target, "SF_ROOT": ROOT, "SF_ARGS": args,
           "SF_DESC": desc, "SF_ICON": icon_file, "SF_ICON_IDX": idx or "0", "SF_FORCE": "1" if force else "0"}
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", _PS], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "created" in r.stdout


if __name__ == "__main__":
    force = "--force" in sys.argv
    if "--update" in sys.argv:
        if create_update(force):
            print("Desktop update icon created.")
    else:
        if create(force):
            print("바탕화면에 '숏폼 자동 편집기' 아이콘을 만들었어요.")
        create_update(force)
