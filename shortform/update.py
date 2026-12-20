"""GitHub에서 최신 코드를 받아 바뀐 파일만 덮어쓰는 자동 업데이트.

run.bat이 매번 실행 전에 부른다. 인터넷이 안 되거나 실패해도 지금 버전으로
계속 실행되도록 오류는 경고만 하고 넘어간다.
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

REPO = "a01079301411-lab/blog-auto"
BRANCH = "claude/ecstatic-lamport-5i53ft"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}"
# 저장소가 비공개면 깃허브 열쇠(토큰)가 있어야 받을 수 있다. 프로그램 폴더의 github_token.txt에 넣는다
API_ZIP_URL = f"https://api.github.com/repos/{REPO}/zipball/{BRANCH}"
TOKEN_FILE = "github_token.txt"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 사용자가 고쳐 쓰는 파일은 이미 있으면 덮어쓰지 않는다 (settings.ini는 아래에서 병합)
KEEP = {"settings.ini"}

# 없앤 설정: 사용자 파일에 남아 있어도 지운다 (v11 리모델링으로 예전 숏폼·롱폼 설정은 모두 정리)
REMOVED = {"zoom", "accounts", "auto_color", "bgm_source", "bgm_volume", "burned_subs", "capcut", "count", "cover_intro", "direction", "fillers", "fix_subtitles", "focus", "font", "guide", "inserts", "karaoke", "long_auto_color", "long_bgm_source", "long_bgm_volume", "long_capcut", "long_chapter_titles", "long_commerce", "long_context", "long_fillers", "long_fix_subtitles", "long_font", "long_frames", "long_inserts", "long_jumpcut", "long_minutes", "long_model", "long_resolution", "long_review", "long_subtitles", "long_thumbnail", "long_voice_enhance", "max_len", "merge", "min_len", "pd_review", "per_account", "research", "retention", "review", "review_wait", "speaker", "style", "sub_pop", "subtitles", "thumbnail", "upload", "voice_enhance", "watch", "watch_base"}

# 마지막으로 받은 기본 settings.ini. 사용자가 바꾼 값과 기본값을 구분하는 데 쓴다
SETTINGS_BASE = ".settings_base.ini"

# 병합 기능이 생기기 전에 배포한 settings.ini 값 (기준 파일이 없을 때 사용)
FIRST_BASE = {
    "style": "green", "count": "7", "min_len": "20", "max_len": "60",
    "context": "꼴통사장 권기준 대표의 사업 강의. 창업, 매출, 사장 마인드, 크리에이터로 돈 버는 법",
    "speaker": "권기준 / 꼴통사장 대표", "focus": "0.5", "model": "small", "font": "",
}

_LINE = re.compile(r"^(\s*)([A-Za-z_]+)(\s*=\s*)(.*?)\s*$")


def _values(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = _LINE.match(line)
        if m and not line.lstrip().startswith(("#", ";")):
            out[m.group(2)] = m.group(4)
    return out


def _render(template: str, values: dict[str, str], extra: dict[str, str]) -> str:
    """배포된 settings.ini 모양(주석·순서) 그대로, 값만 사용자 값으로 채운다."""
    lines = []
    for line in template.splitlines():
        m = _LINE.match(line)
        if m and not line.lstrip().startswith(("#", ";")) and m.group(2) in values:
            line = f"{m.group(1)}{m.group(2)}{m.group(3)}{values[m.group(2)]}".rstrip()
        lines.append(line)
    if extra:  # 사용자가 직접 추가한 항목은 끝에 그대로 둔다
        lines += [""] + [f"{k} = {v}" for k, v in extra.items()]
    return "\n".join(lines).rstrip() + "\n"


def _write_if_changed(path: str, old_text: str, new_text: str) -> bool:
    norm = lambda t: t.replace("\r\n", "\n").rstrip()
    if norm(old_text) == norm(new_text):
        return False
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(new_text)
    return True


def merge_settings(root: str, shipped: str) -> list[str]:
    """새로 배포된 기본값을 사용자 settings.ini에 반영한다.

    사용자가 직접 고친 값(이전 기본값과 다른 값)은 그대로 두고, 기본값 그대로인
    항목만 새 기본값으로 바꾼다. 새로 생긴 항목은 설명과 함께 들어가고, 파일 모양은
    배포된 settings.ini와 같게 다시 정리한다.
    """
    path = os.path.join(root, "settings.ini")
    base_path = os.path.join(root, SETTINGS_BASE)
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    try:
        with open(base_path, encoding="utf-8") as f:
            base = _values(f.read())
    except FileNotFoundError:
        base = FIRST_BASE
    new = _values(shipped)
    mine = _values(text)

    changed, values = [], {}
    for key, default in new.items():
        if key not in mine:
            values[key] = default
            changed.append(f"{key} = {default} (새 설정)")
        elif mine[key] == base.get(key) and mine[key] != default:
            values[key] = default
            changed.append(f"{key}: {mine[key]} → {default}")
        else:
            values[key] = mine[key]
    extra = {k: v for k, v in mine.items() if k not in new and k not in REMOVED}
    _write_if_changed(path, text, _render(shipped, values, extra))
    with open(base_path, "w", encoding="utf-8") as f:
        f.write(shipped)
    return changed


def tidy_settings(root: str = ROOT) -> None:
    """settings.ini를 마지막으로 받은 기본 파일 모양대로 정리한다 (값은 그대로).

    예전 업데이트 코드가 새 설정을 주석 없이 끝에 붙여 둔 경우를 바로잡는다.
    """
    path = os.path.join(root, "settings.ini")
    try:
        with open(os.path.join(root, SETTINGS_BASE), encoding="utf-8") as f:
            template = f.read()
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except FileNotFoundError:
        return
    mine, shipped = _values(text), _values(template)
    values = {k: mine.get(k, v) for k, v in shipped.items()}
    extra = {k: v for k, v in mine.items() if k not in shipped and k not in REMOVED}
    _write_if_changed(path, text, _render(template, values, extra))


def _token(root: str) -> str:
    tok = os.environ.get("SHORTFORM_GITHUB_TOKEN", "").strip()
    if not tok:
        try:
            with open(os.path.join(root, TOKEN_FILE), encoding="utf-8-sig") as f:
                tok = f.read().strip()
        except OSError:
            tok = ""
    return tok


def _download(root: str, url: str) -> bytes:
    tok = _token(root)
    if tok:
        req = urllib.request.Request(API_ZIP_URL, headers={
            "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
            "User-Agent": "studio-updater"})
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "studio-updater"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            hint = ("github_token.txt의 열쇠가 틀렸거나 기간이 끝났어요" if tok else
                    "저장소가 비공개라 프로그램 폴더에 github_token.txt(깃허브 열쇠)가 필요해요")
            raise RuntimeError(f"{hint} (HTTP {e.code})") from e
        raise


def update(root: str = ROOT, url: str = ZIP_URL) -> list[str]:
    """바뀐 파일을 덮어쓰고, 바뀐 파일 경로 목록을 돌려준다."""
    if os.environ.get("SHORTFORM_NO_UPDATE") or os.path.isdir(os.path.join(root, ".git")):
        return []  # 개발용 폴더(git)에서는 덮어쓰지 않는다
    data = _download(root, url)

    changed = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            # 압축 안 경로는 "blog-auto-<브랜치>/shortform/cli.py" 형태
            rel = info.filename.split("/", 1)[1] if "/" in info.filename else ""
            if not rel or rel.startswith(".") or ".." in rel.split("/"):
                continue
            dest = os.path.join(root, *rel.split("/"))
            if rel in KEEP and os.path.exists(dest):
                if rel == "settings.ini":
                    shipped = zf.read(info).decode("utf-8-sig").replace("\r\n", "\n")
                    changed += [f"settings.ini ({c})" for c in merge_settings(root, shipped)]
                continue
            new = zf.read(info)
            try:
                with open(dest, "rb") as f:
                    if f.read() == new:
                        continue  # 같은 내용은 건드리지 않는다 (실행 중인 run.bat 보호)
            except FileNotFoundError:
                pass
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if rel == "update.bat" and os.environ.get("STUDIO_FROM_BAT"):
                # 지금 실행 중인 update.bat을 바로 덮으면 깨진다 → .new로 두고 bat 마지막 줄이 바꾼다
                with open(dest + ".new", "wb") as f:
                    f.write(new)
                changed.append(rel)
                continue
            tmp = dest + ".new"
            with open(tmp, "wb") as f:
                f.write(new)
            os.replace(tmp, dest)
            changed.append(rel)
    return changed


def main() -> None:
    print("[업데이트 확인]", end=" ", flush=True)
    try:
        changed = update()
    except Exception as e:  # 인터넷 문제 등: 지금 버전으로 계속
        print(f"건너뜀 ({type(e).__name__}: {e})")
        return
    if not changed:
        from . import __version__
        print(f"최신 버전이에요. (v{__version__})")
        return
    print(f"{len(changed)}개 파일을 새 버전으로 바꿨어요.")
    for rel in changed:
        print(f"  - {rel}")
    if "requirements.txt" in changed:
        print("[업데이트] 필요한 패키지 설치 중...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-warn-script-location",
                        "-r", os.path.join(ROOT, "requirements.txt")],
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


TOKEN_PAGE = "https://github.com/settings/personal-access-tokens/new"


def _check_token(tok: str) -> int:
    """열쇠로 저장소를 볼 수 있는지 확인. HTTP 상태 코드 (0 = 인터넷 문제)."""
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}", headers={
        "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "User-Agent": "studio-updater"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def _ask_token(root: str, reason: str) -> bool:
    """깃허브 열쇠를 한 번 받아 github_token.txt에 저장. 저장했으면 True."""
    import webbrowser
    print()
    print("=" * 60)
    print(f" {reason}")
    print(" 깃허브 열쇠(토큰)를 한 번만 넣으면 다음부터는 자동으로 업데이트돼요.")
    print("=" * 60)
    print(" 1) 지금 열리는 깃허브 화면에서 (로그인 필요)")
    print("    - Token name: 아무 이름 (예: 편집기 업데이트)")
    print("    - Expiration: No expiration (또는 1년)")
    print("    - Repository access: Only select repositories → blog-auto 선택")
    print("    - Permissions → [+ Add permissions] → 검색칸에 Contents → 체크 (Read-only 그대로)")
    print("    - 맨 아래 [Generate token] → 생긴 열쇠(github_pat_...) 복사")
    print(" 2) 이 창에 붙여넣고 Enter (마우스 오른쪽 클릭 = 붙여넣기)")
    print("    ※ 열쇠는 이 컴퓨터의 github_token.txt에만 저장돼요. 채팅에는 절대 붙여넣지 마세요.")
    print()
    try:
        webbrowser.open(TOKEN_PAGE)
    except Exception:
        pass
    for _ in range(3):
        tok = input(" 열쇠 붙여넣기 (그만두려면 그냥 Enter): ").strip().strip('"')
        if not tok:
            return False
        code = _check_token(tok)
        if code == 200:
            with open(os.path.join(root, TOKEN_FILE), "w", encoding="utf-8") as f:
                f.write(tok)
            print(" ✔ 열쇠 확인 완료! 저장했어요.")
            return True
        if code == 0:
            print(" 인터넷 연결을 확인해 주세요.")
        else:
            print(f" 이 열쇠로는 저장소를 볼 수 없어요 (HTTP {code}). blog-auto 선택·Contents 읽기 권한을 확인하고 다시 붙여넣어 주세요.")
    return False


def desktop(root: str = ROOT) -> int:
    """바탕화면 '업데이트' 아이콘: 열쇠가 없으면 받아서 저장하고, 업데이트하고, 창을 잠시 띄워 둔다."""
    from_bat = bool(os.environ.get("STUDIO_FROM_BAT"))
    print("=" * 60)
    print(" 리즈 편집 스튜디오 업데이트")
    print("=" * 60)
    ok = False
    for attempt in range(2):
        if not _token(root) and not _ask_token(root, "처음 한 번: 깃허브 열쇠가 필요해요 (저장소가 비공개라서)"):
            break
        try:
            print(" 최신 버전을 받는 중...", flush=True)
            changed = update(root)
        except RuntimeError as e:
            print(f" 실패: {e}")
            if attempt == 0 and _token(root) and "HTTP 40" in str(e):
                try:
                    os.remove(os.path.join(root, TOKEN_FILE))  # 틀린 열쇠는 지우고 다시 받는다
                except OSError:
                    pass
                if _ask_token(root, "열쇠가 틀렸거나 기간이 끝났어요. 새 열쇠를 넣어 주세요"):
                    continue
            break
        except Exception as e:
            print(f" 실패 ({type(e).__name__}: {e}) — 인터넷 연결을 확인해 주세요.")
            break
        if changed:
            print(f" ✔ {len(changed)}개 파일을 새 버전으로 바꿨어요.")
            if "requirements.txt" in changed:
                print(" 필요한 부품 설치 중...", flush=True)
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-warn-script-location",
                                "-r", os.path.join(root, "requirements.txt")])
        else:
            print(" ✔ 이미 최신 버전이에요.")
        ok = True
        break
    try:
        from . import shortcut
        shortcut.create()
        shortcut.create_update()
    except Exception:
        pass
    print()
    print(" 완료! 이제 바탕화면 아이콘으로 프로그램을 여세요." if ok else
          " 업데이트하지 못했어요. 이 창을 캡처해서 보내 주세요.")
    if not from_bat:
        input(" Enter를 누르면 닫혀요...")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--desktop" in sys.argv:
        sys.exit(desktop())
    main()
