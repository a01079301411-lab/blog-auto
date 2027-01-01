"""21_업데이트고치기.bat: 한 번만 실행.
예전 업데이트가 '직접 고친 파일'로 보고 새 버전을 '.새버전'으로 옆에만 둔 프로그램 파일을 최신으로 바꾸고,
바뀐 업데이트로 다시 한 번 받은 뒤 예산 조회까지 해 본다. (data 폴더의 기록은 건드리지 않음)"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
n = 0
for new in ROOT.rglob("*.새버전"):
    rel = new.relative_to(ROOT).as_posix()
    if rel.startswith(("data/", "output/", "backup/", "logs/")):
        continue
    orig = new.with_name(new.name[: -len(".새버전")])
    orig.write_bytes(new.read_bytes())
    new.unlink()
    n += 1
    print("  최신으로:", orig.relative_to(ROOT))
print(f"\n프로그램 파일 {n}개를 최신으로 바꿨어요. 한 번 더 업데이트합니다...\n")
subprocess.call([sys.executable, str(ROOT / "src" / "update.py"), "--quiet"], cwd=ROOT)
print("\n예산(지방재정365) 조회를 해 봅니다 (2~5분)...\n")
subprocess.call([sys.executable, str(ROOT / "src" / "main.py"), "--budget"], cwd=ROOT)
