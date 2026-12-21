"""문서24 공문 보내기 도우미 (17_문서24보내기.bat).
로그인·보내기 버튼은 대표님이, 나머지(받는 기관 이름·제목·본문 복사, 붙임 파일 모으기, 보낸 기록)는 프로그램이.
보낸 기록은 data/docu24_sent.csv (업데이트해도 안 지워짐). 같은 기관엔 180일 안에 다시 안 보냄."""
import csv
import shutil
import subprocess
import tempfile
import webbrowser
from datetime import date, timedelta
from pathlib import Path

from config import DATA, OUTPUT, ROOT

LIST = ROOT / "docs" / "문서24" / "보낼곳.csv"
BODY = ROOT / "docs" / "문서24" / "공문_본문.txt"
SENT = DATA / "docu24_sent.csv"
ATTACH = OUTPUT / "문서24_붙임"
BROCHURE = ROOT / "docs" / "소개서" / "로젠이사_기관이전_제안서.pdf"
URL = "https://docu.gdoc.go.kr/"
PER_DAY = 10


def clip(text):
    """윈도 클립보드에 한글 그대로 복사."""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as f:
        f.write(text)
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-Content -Encoding UTF8 -Raw '{f.name}' | Set-Clipboard"], check=False)
    Path(f.name).unlink(missing_ok=True)


def sent_log():
    if not SENT.exists():
        return {}
    with SENT.open(encoding="utf-8-sig") as f:
        return {r["기관"]: r["보낸날짜"] for r in csv.DictReader(f)}


def record(org):
    new = not SENT.exists()
    with SENT.open("a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["기관", "보낸날짜"])
        w.writerow([org, date.today().isoformat()])


def prepare_attach():
    """붙임 파일을 한 폴더에: 제안서 + 첨부 폴더의 확인서·허가증 (통장 사본 제외)."""
    ATTACH.mkdir(parents=True, exist_ok=True)
    for p in ATTACH.iterdir():
        p.unlink()
    files = [BROCHURE] if BROCHURE.exists() else []
    att = ROOT / "첨부"
    if att.is_dir():
        files += [p for p in sorted(att.iterdir()) if p.is_file() and "통장" not in p.name
                  and not p.name.startswith(("~", ".", "여기에"))]
    for p in files:
        shutil.copy2(p, ATTACH / p.name)
    return [p.name for p in files]


def main():
    # 문서24 이용 조건: '영리 목적의 상업적 광고·홍보'는 보낼 수 없음 → 업체 소개 공문은 보내지 않는다 (2026-12-21 확인)
    print("문서24는 이용 조건상 '영리 목적의 광고·홍보' 문서를 보낼 수 없어서, 업체 소개 공문 발송을 멈췄어요.")
    print("업체 소개는 우편 DM(15_알리기_도우미 1단계)과 전화로 진행합니다.")
    return
    text = BODY.read_text(encoding="utf-8")
    first = text.splitlines()[0]
    title = first.split(":", 1)[1].strip() if first.startswith("제목") else first
    body = text.split("\n", 1)[1].strip()
    with LIST.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    done = sent_log()
    cut = (date.today() - timedelta(days=180)).isoformat()
    todo = [r for r in rows if done.get(r["문서24에서 검색할 기관명"], "") < cut]
    print(f"보낼 곳 {len(rows)}곳 중 남은 곳 {len(todo)}곳 (오늘은 {min(PER_DAY, len(todo))}곳까지)")
    if not todo:
        print("다 보냈어요. 6개월 뒤 다시 보낼 수 있어요.")
        return
    names = prepare_attach()
    print(f"붙임 파일 {len(names)}개를 한 폴더에 모았어요: {', '.join(names) or '(없음 - 첨부 폴더 확인)'}")
    subprocess.run(["explorer", str(ATTACH)], check=False)
    webbrowser.open(URL)
    print("\n문서24 를 열었어요. 로그인(기업회원·공동인증서/간편인증)부터 해 주세요.")
    input("로그인 끝났으면 Enter...")
    for i, r in enumerate(todo[:PER_DAY], 1):
        org, ref = r["문서24에서 검색할 기관명"], r["참조(본문에 적을 부서)"]
        print(f"\n━━━ {i}/{min(PER_DAY, len(todo))}  {org}  ({ref}) ━━━")
        print("  문서24 '문서 보내기(새 문서)' 화면을 열어 두세요.")
        clip(org)
        input(f"  [1] 받는 기관 이름 복사됨 → 받는기관 검색칸에 Ctrl+V → '{org}' 선택 → Enter")
        clip(title)
        input("  [2] 제목 복사됨 → 제목 칸에 Ctrl+V → Enter")
        clip(body.replace("총무·회계(재무)·시설 담당 부서", f"{ref} 등 담당 부서"))
        input("  [3] 본문 복사됨 → 본문 칸에 Ctrl+V → Enter")
        print("  [4] 열려 있는 '문서24_붙임' 폴더 파일을 전부 끌어다 첨부 → 보내기")
        ans = input("  보냈으면 Enter, 이 기관 건너뛰려면 s, 그만하려면 q : ").strip().lower()
        if ans == "q":
            break
        if ans == "s":
            continue
        record(org)
        print("  ✔ 기록했어요.")
    left = len([r for r in rows if sent_log().get(r["문서24에서 검색할 기관명"], "") < cut])
    print(f"\n오늘 끝! 남은 곳 {left}곳. 내일 다시 17_문서24보내기.bat 을 실행하세요.")


if __name__ == "__main__":
    main()
