"""19_예산키넣기.bat: 지방재정365 인증키(LOFIN_KEY)를 .env 에 넣고 바로 한 번 조회해 본다."""
import subprocess
import sys
import webbrowser

from setup import ROOT, read_env

env_path = ROOT / ".env"
env = read_env(env_path)
print("지방재정365 인증키 넣기")
print("  1) 방금 열린 www.lofin365.go.kr 에서 회원가입·로그인")
print("  2) 마이페이지(또는 'Open API' 메뉴) → 인증키 발급 → 복사")
webbrowser.open("https://www.lofin365.go.kr")
cur = env.get("LOFIN_KEY", "")
v = input(f"\n인증키 붙여넣기{' [그대로 두려면 엔터]' if cur else ''}: ").strip() or cur
if not v:
    print("키가 없어서 끝냅니다. 나중에 다시 실행하세요.")
    sys.exit(0)
env["LOFIN_KEY"] = v
env_path.write_text("\n".join(f"{k}={x}" for k, x in env.items()) + "\n", encoding="utf-8")
print("\n저장했어요. 바로 한 번 조회해 봅니다 (2~5분)...\n")
subprocess.call([sys.executable, str(ROOT / "src" / "main.py"), "--budget"], cwd=ROOT)
