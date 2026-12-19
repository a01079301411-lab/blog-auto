"""자가검진 (업데이트 뒤 한 번만): 검색 성과 확인 → 블로그 종합 점검. 자동실행(글 발행) 다음에 돈다.
결과는 텔레그램 알림과 output 폴더(검색성과 보고서, 블로그점검_날짜/진단보고서.md)로.
2026-12-19 사장님 위임: 1·2번 프로그램 전체 검수 — 네이버 블로그 실제 성과를 사장님 계정으로 확인.
"""
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAG = ROOT / "output" / ".selfcheck_1219"


def main():
    if FLAG.exists():
        return
    FLAG.parent.mkdir(parents=True, exist_ok=True)
    FLAG.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    for script in ("seo_check.py", "audit.py"):  # 둘 다 로그인된 크롬을 쓰니 차례로
        subprocess.run([sys.executable, str(ROOT / "src" / script)], cwd=ROOT, check=False)


if __name__ == "__main__":
    main()
