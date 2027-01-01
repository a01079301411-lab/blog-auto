"""15_알리기_도우미.bat 본체: 우편 DM → 공공구매종합정보망 → 학교장터 화면·파일을 차례로 연다.
로그인·결제·붙여넣기는 사람이 한다. (.bat 에 한글을 많이 두면 윈도우가 줄을 잘못 읽어 여기로 옮김)"""
import subprocess
import sys
import webbrowser

from config import OUTPUT, ROOT

NEXT = OUTPUT / "_다음묶음.txt"
INTRO = ROOT / "docs" / "smpp_소개문구.txt"


def run_main(*args):
    return subprocess.run([sys.executable, str(ROOT / "src" / "main.py"), *args], cwd=ROOT).returncode


def show_file(path):
    if path.exists():
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        print(f"  ! 파일이 없어요: {path}")


def copy_intro():
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-Content -Encoding UTF8 -LiteralPath '{INTRO}' | Set-Clipboard"], check=True)
        print("  회사 소개 문구를 클립보드에 복사했습니다.")
    except (OSError, subprocess.CalledProcessError):
        print(f"  복사가 안 됐어요. {INTRO} 를 열어 직접 복사해 주세요.")


def ask(text):
    try:
        return input(text).strip()
    except EOFError:
        return ""


def dm():
    while True:
        print("[1/3] 우편 DM - 이번에 보낼 묶음 준비 중...")
        if run_main("--dmfile") or not NEXT.exists():
            return
        lines = NEXT.read_text(encoding="utf-8-sig").splitlines()
        if len(lines) < 3:
            return
        label, xlsx, pdf = lines[:3]
        webbrowser.open("https://www.epost.go.kr/")
        show_file(OUTPUT / xlsx)  # 절대 경로면 그대로 쓰인다
        show_file(ROOT / "docs" / "우편DM" / pdf)
        print(f"""
  열린 것: 인터넷우체국 / 주소 파일 폴더 / PDF 폴더   (이번 묶음: {label})
  할 일:  1) 인터넷우체국 로그인
          2) 우편 → e-그린우편 → 신청접수
          3) 문서에 PDF, 받는 사람에 주소 파일을 끌어다 놓기 (흑백 / 양면)
          4) 결제
""")
        if ask("결제까지 끝났으면 Y, 다음에 할 거면 그냥 Enter : ").upper() != "Y":
            return
        if run_main("--dmdone", label):
            return
        if ask("\n다음 묶음도 이어서 보낼까요? 예면 Y, 그만하려면 그냥 Enter : ").upper() != "Y":
            return


def opengov():
    """20_정보공개청구.bat: 청구 문안 복사 + 정보공개포털 + 기관 목록. 로그인·신청은 사람이."""
    text = ROOT / "docs" / "정보공개청구" / "청구문안.txt"
    orgs = ROOT / "docs" / "정보공개청구" / "보낼기관.txt"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-Content -Encoding UTF8 -LiteralPath '{text}' | Set-Clipboard"], check=True)
        print("청구 문안을 클립보드에 복사했습니다.")
    except (OSError, subprocess.CalledProcessError):
        print(f"복사가 안 됐어요. {text} 를 열어 직접 복사해 주세요.")
    webbrowser.open("https://www.open.go.kr/")
    print(orgs.read_text(encoding="utf-8"))
    print("""
할 일:  1) 정보공개포털 로그인 (간편인증 가능)
        2) 청구신청 → 청구기관 찾기에 위 기관 이름
        3) 제목: 2027년 청사·시설 공사 및 이전 계획 목록
           내용 칸에 Ctrl+V → 공개방법 '전자파일' → 신청
        4) 답이 오면(보통 10일 안팎) 파일을 저한테 보내 주세요 → 기관별로 영업 대상에 넣습니다.
""")
    ask("끝나면 Enter : ")


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(errors="replace")
    if "--opengov" in sys.argv:
        return opengov()
    print("=" * 60)
    print("  알리기 도우미: 필요한 화면과 파일은 제가 다 열어 드립니다.")
    print("  대표님은 [로그인 / 결제 / 붙여넣기] 만 하시면 됩니다.")
    print("=" * 60 + "\n")
    dm()
    print("\n[2/3] 공공구매종합정보망")
    copy_intro()
    webbrowser.open("https://www.smpp.go.kr/")
    print("  할 일:  로그인 → 기업정보(주요 제품·서비스) 칸에 Ctrl+V → 저장")
    print("          (확인서 3종 유효기간도 한 번 봐 주세요)\n")
    ask("끝나면 Enter : ")
    print("[3/3] 학교장터 - 공급업체 가입 화면을 엽니다.")
    copy_intro()
    webbrowser.open("https://www.s2b.kr/")
    print("  할 일:  회원가입 → 공급자(업체) → 사업자 공동인증서 → 업체 소개 칸에 Ctrl+V")
    print("          이미 가입했으면 창만 닫으세요. 견적요청 찾기는 매일 자동입니다.\n")
    ask("끝나면 Enter : ")
    print('끝! 다음 주에 텔레그램으로 "주소록 새로 만듦"이 오면 이 파일을 다시 실행하세요.')


if __name__ == "__main__":
    main()
