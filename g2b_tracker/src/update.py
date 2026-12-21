"""최신 버전 받기 (업데이트.bat). .env, output, logs, 영업DB.xlsx, 기록은 절대 건드리지 않는다.
사장님이 고친 data 파일(keywords.json, watchlist.txt, targets.csv)은 덮어쓰지 않고 '.새버전'으로 옆에 둔다."""
import hashlib
import io
import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP_URL = "https://github.com/a01079301411-lab/blog-auto/archive/refs/heads/claude/magical-darwin-l927px.zip"
SUB = "g2b_tracker/"
STATE = ROOT / ".update_state.json"
NEVER = {".env", "output", "logs", "backup", "영업DB.xlsx", "data/seen.json", "data/state.json", "data/contacts.json", "data/contacts_v2.json", "data/schools.json", "data/my_contacts.csv", "data/sent.json", "data/license_cache.json", "data/dm_sent.csv", "data/dm_exclude.csv", "data/dm_extra.csv", "data/docu24_sent.csv", "data/contacts_v2.json", ".update_state.json"}


def fp(b):
    return hashlib.sha256(b).hexdigest()


API_ZIP = "https://api.github.com/repos/a01079301411-lab/blog-auto/zipball/claude/magical-darwin-l927px"


def _token():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("GITHUB_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"')
    return ""


def _get_zip(quiet=False):
    """토큰(.env GITHUB_TOKEN)이 있으면 그걸로 바로, 없으면 공개 주소로 받는다. 브라우저는 쓰지 않는다."""
    tok = _token()
    if tok:
        try:
            req = urllib.request.Request(API_ZIP, headers={"Authorization": f"Bearer {tok}", "User-Agent": "g2b-tracker"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return zipfile.ZipFile(io.BytesIO(r.read()))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                print(f"업데이트 토큰이 만료됐거나 권한이 없어요 (HTTP {e.code}). 16_업데이트연결.bat 을 다시 실행하세요.")
            else:
                print(f"받지 못했어요: {e}")
            return None
        except Exception as e:
            print(f"받지 못했어요 (인터넷 확인): {e}")
            return None
    try:
        with urllib.request.urlopen(ZIP_URL, timeout=60) as r:
            return zipfile.ZipFile(io.BytesIO(r.read()))
    except Exception as e:
        print(f"받지 못했어요: {e}")
        print("→ 저장소가 비공개라서 그래요. 16_업데이트연결.bat 을 한 번만 실행하면 다음부터는 바로 받아요.")
        return None


def main():
    import sys
    quiet = "--quiet" in sys.argv
    try:  # 업데이트 전에 백업 (실패해도 업데이트는 계속)
        sys.path.insert(0, str(ROOT / "src"))
        import backup
        backup.restore_if_missing()
        backup.backup()
    except Exception as e:
        print(f"백업 건너뜀: {e}")
    print("최신 버전 받는 중...")
    z = _get_zip(quiet)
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
    if "requirements.txt" in changed or not quiet:  # 부품 목록이 바뀌었을 때만 (자동 실행 땐 조용히)
        import subprocess
        subprocess.call([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")])


if __name__ == "__main__":
    main()
