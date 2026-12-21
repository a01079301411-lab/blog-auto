"""최신 버전 받기 (업데이트.bat). .env, output, logs, 영업DB.xlsx, 기록은 절대 건드리지 않는다.
사장님이 고친 data 파일(keywords.json, watchlist.txt, targets.csv)은 덮어쓰지 않고 '.새버전'으로 옆에 둔다."""
import hashlib
import io
import json
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP_URL = "https://github.com/a01079301411-lab/blog-auto/archive/refs/heads/claude/magical-darwin-l927px.zip"
SUB = "g2b_tracker/"
STATE = ROOT / ".update_state.json"
NEVER = {".env", "output", "logs", "backup", "영업DB.xlsx", "data/seen.json", "data/state.json", "data/contacts.json", "data/contacts_v2.json", "data/schools.json", "data/my_contacts.csv", "data/sent.json", "data/license_cache.json", "data/dm_sent.csv", "data/dm_exclude.csv", "data/dm_extra.csv", ".update_state.json"}


def fp(b):
    return hashlib.sha256(b).hexdigest()


API_ZIP = "https://api.github.com/repos/a01079301411-lab/blog-auto/zipball/claude/magical-darwin-l927px"
ZIP_NAME = "blog-auto-claude-magical-darwin-l927px"  # 브라우저로 받으면 이 이름(뒤에 (1) 등이 붙을 수 있음)


def _token():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("GITHUB_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"')
    return ""


def _downloads():
    import os
    home = Path(os.path.expanduser("~"))
    return [d for d in (home / "Downloads", home / "다운로드", home / "OneDrive" / "Downloads") if d.exists()]


def _newest_zip(after=0.0):
    found = [f for d in _downloads() for f in d.glob(ZIP_NAME + "*.zip") if f.stat().st_mtime > after]
    return max(found, key=lambda f: f.stat().st_mtime) if found else None


def _get_zip():
    """1) 공개 주소 2) .env 의 GITHUB_TOKEN 3) 브라우저(깃허브 로그인 상태)로 받은 zip 순서로 시도."""
    import time
    try:
        with urllib.request.urlopen(ZIP_URL, timeout=60) as r:
            return zipfile.ZipFile(io.BytesIO(r.read()))
    except Exception as e:
        first = e
    tok = _token()
    if tok:
        try:
            req = urllib.request.Request(API_ZIP, headers={"Authorization": f"Bearer {tok}", "User-Agent": "g2b-tracker"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return zipfile.ZipFile(io.BytesIO(r.read()))
        except Exception as e:
            print(f"토큰으로도 못 받았어요: {e}")
    # 저장소가 비공개라 바로 못 받음 → 로그인된 브라우저로 받게 하고 다운로드 폴더를 지켜본다
    recent = _newest_zip(time.time() - 600)
    if recent:
        print(f"방금 받아둔 파일 사용: {recent}")
        return zipfile.ZipFile(recent)
    print(f"바로 못 받았어요({first}). 브라우저로 받을게요.")
    print("→ 깃허브 로그인 화면이 뜨면 로그인만 하세요. 다운로드가 끝나면 자동으로 이어서 진행합니다 (최대 5분 대기).")
    import webbrowser
    start = time.time()
    webbrowser.open(ZIP_URL)
    while time.time() - start < 300:
        f = _newest_zip(start - 5)
        if f:
            time.sleep(2)  # 다운로드 마무리 대기
            try:
                return zipfile.ZipFile(f)
            except zipfile.BadZipFile:
                continue
        time.sleep(3)
    print("5분 안에 다운로드가 안 보여요. 브라우저에서 받은 뒤 업데이트.bat 을 다시 실행하세요.")
    return None


def main():
    print("최신 버전 받는 중...")
    z = _get_zip()
    if z is None:
        return
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    new_state, changed, kept = {}, [], []
    for info in z.infolist():
        parts = info.filename.split("/", 1)
        if info.is_dir() or len(parts) < 2 or not parts[1].startswith(SUB):
            continue
        rel = parts[1][len(SUB):]
        if not rel or any(rel == p or rel.startswith(p + "/") for p in NEVER):
            continue
        data = z.read(info)
        target = ROOT / rel
        new_state[rel] = fp(data)
        cur = target.read_bytes() if target.exists() else None
        if cur == data:
            continue
        if cur is not None and rel.startswith("data/") and rel in state and fp(cur) != state[rel]:
            target.with_name(target.name + ".새버전").write_bytes(data)
            new_state[rel] = state[rel]
            kept.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        changed.append(rel)
    STATE.write_text(json.dumps(new_state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"업데이트 {len(changed)}개 파일." + (f" 직접 고치신 파일 {len(kept)}개는 그대로 두고 '.새버전'을 옆에 놨어요." if kept else ""))
    import subprocess, sys
    subprocess.call([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")])


if __name__ == "__main__":
    main()
