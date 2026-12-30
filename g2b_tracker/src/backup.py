"""중요 자료 자동 백업·자동 복구.
백업 위치 2곳: 프로그램 폴더 안 backup\\ + 프로그램 폴더 밖 '문서\\나라장터_백업' (폴더가 통째로 사라져도 남도록).
매일 추적·업데이트 전에 자동으로 하루 1번 백업, 30일치 보관.
프로그램을 실행했는데 키(.env)나 담당자·기록 파일이 없으면 가장 최근 백업에서 자동으로 되살린다."""
import os
import shutil
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP = 30
ITEMS = [".env", "영업DB.xlsx", "data/seen.json", "data/state.json", "data/contacts_v2.json", "data/sent.json",
         "data/my_contacts.csv", "data/dm_sent.csv", "data/dm_exclude.csv", "data/dm_extra.csv",
         "data/docu24_sent.csv", "data/prospects.json", "data/contract_backfill.json", "data/projects.json", "data/projects_backfill.json", "data/news_seen.json", "data/budget_seen.json", "data/license_cache.json", "data/schools.json", "data/libraries.json",
         "data/hospitals.json", "data/관공서 메일 데이터베이스.txt", "첨부"]
MUST = [".env", "data/seen.json", "data/contacts_v2.json"]


def homes():
    out = [ROOT / "backup"]
    up = os.environ.get("USERPROFILE")
    if up:
        docs = Path(up) / "Documents"
        out.append((docs if docs.exists() else Path(up)) / "나라장터_백업")
    return out


def _copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    else:
        shutil.copy2(src, dst)


def _size(p):
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size


def backup(force=False):
    """하루 1번. 지금 파일이 백업보다 눈에 띄게 작으면(자료가 날아간 상태) 그 백업은 덮어쓰지 않는다."""
    today = date.today().isoformat()
    for home in homes():
        dst = home / today
        if dst.exists() and not force:
            continue
        try:
            for rel in ITEMS:
                src = ROOT / rel
                if not src.exists():
                    continue
                _copy(src, dst / rel)
            days = sorted(p for p in home.iterdir() if p.is_dir() and p.name[:4].isdigit())
            for old in days[:-KEEP]:
                shutil.rmtree(old, ignore_errors=True)
        except OSError as e:
            print(f"백업 건너뜀({home}): {e}")


def latest():
    best = None
    for home in homes():
        if not home.exists():
            continue
        for d in sorted((p for p in home.iterdir() if p.is_dir() and p.name[:4].isdigit()), reverse=True):
            if (d / "data" / "contacts_v2.json").exists() or (d / ".env").exists():
                if best is None or d.name > best.name or (d.name == best.name and _size(d) > _size(best)):
                    best = d
                break
    return best


def restore_if_missing():
    """키·담당자·기록 파일이 없거나 담당자 파일이 백업보다 훨씬 작으면 백업에서 되살린다."""
    if real_root():  # 여기는 복사본이고 진짜 폴더가 따로 있음 → 복사본을 되살리지 않는다
        return []
    b = latest()
    if not b:
        return []
    fixed = []
    for rel in ITEMS:
        src, cur = b / rel, ROOT / rel
        if not src.exists():
            continue
        shrunk = cur.exists() and cur.is_file() and rel in MUST and cur.stat().st_size * 5 < src.stat().st_size
        if not cur.exists() or shrunk:
            if shrunk:
                shutil.copy2(cur, cur.with_name(cur.name + ".복구전"))
            _copy(src, cur)
            fixed.append(rel)
    if fixed:
        print(f"⚠ 빠진 자료를 백업({b})에서 되살렸어요: {', '.join(fixed)}")
    return fixed


def _marker():
    h = homes()
    return h[-1] / "진짜폴더.txt" if len(h) > 1 else None


def remember_root():
    """키가 있는 진짜 폴더 위치를 프로그램 밖에 적어 둔다."""
    m = _marker()
    if m and (ROOT / ".env").exists():
        try:
            m.parent.mkdir(parents=True, exist_ok=True)
            flag = m.with_name("바로가기_맞춤.txt")
            if not m.exists() or m.read_text(encoding="utf-8").strip() != str(ROOT) or not flag.exists():
                m.write_text(str(ROOT), encoding="utf-8")
                _shortcut()
                flag.write_text(str(ROOT), encoding="utf-8")
        except OSError:
            pass


def _shortcut():
    """바탕화면 '나라장터 추적' 바로가기를 진짜 폴더로 맞춘다 (윈도에서만)."""
    if os.name != "nt":
        return
    import subprocess
    ps = ("$w=New-Object -ComObject WScript.Shell; "
          "$l=$w.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\\나라장터 추적.lnk'); "
          f"$l.TargetPath='{ROOT}'; $l.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, capture_output=True)


def real_root():
    """지금 폴더에 키가 없으면, 키가 있는 진짜 폴더를 찾아 돌려준다 (없으면 None)."""
    if (ROOT / ".env").exists():
        return None
    cands = []
    m = _marker()
    if m and m.exists():
        cands.append(Path(m.read_text(encoding="utf-8").strip()))
    cands.append(Path(r"C:\나라장터\g2b_tracker"))
    for c in cands:
        try:
            if (c / ".env").exists() and c.resolve() != ROOT.resolve():
                return c
        except OSError:
            continue
    return None


if __name__ == "__main__":
    restore_if_missing()
    backup(force=True)
    print("백업 위치:", " / ".join(str(h) for h in homes()))
