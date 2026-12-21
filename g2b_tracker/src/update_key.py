"""업데이트 연결 (16_업데이트연결.bat): 깃허브 '읽기 전용' 토큰을 .env 에 한 번만 넣어 두면
업데이트.bat 과 매일 자동 실행이 브라우저 없이 바로 최신 버전을 받는다."""
import json
import urllib.error
import urllib.request
import webbrowser
from getpass import getpass

from telegram_setup import ENV, save

REPO = "a01079301411-lab/blog-auto"
NEW_TOKEN = ("https://github.com/settings/personal-access-tokens/new?name=g2b-updater"
             "&description=%EB%82%98%EB%9D%BC%EC%9E%A5%ED%84%B0%20%EC%B6%94%EC%A0%81%20%EC%97%85%EB%8D%B0%EC%9D%B4%ED%8A%B8%20%EC%A0%84%EC%9A%A9"
             "&target_name=a01079301411-lab&expires_in=366&contents=read")


def check(token):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "g2b-tracker"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r).get("full_name") == REPO, ""
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:
        return False, str(e)


def main():
    if not ENV.exists():
        print(".env 파일이 없어요. 0_처음설치.bat 을 먼저 실행해 주세요.")
        return
    print("깃허브 토큰 만들기 화면을 엽니다 (깃허브 로그인 상태여야 해요).\n")
    print("  1) Token name: 아무거나 (g2b-updater)")
    print("  2) Expiration: 1년 (만료되면 이 파일만 다시 실행)")
    print("  3) Repository access: Only select repositories → blog-auto 선택")
    print("  4) Permissions → Repository permissions → Contents: Read-only")
    print("  5) 맨 아래 Generate token → 나온 github_pat_... 를 복사\n")
    print("  * 읽기 전용이라 이 토큰으로는 아무것도 고치거나 지울 수 없어요. 채팅에는 붙여넣지 마세요.\n")
    webbrowser.open(NEW_TOKEN)
    for _ in range(3):
        token = getpass("복사한 토큰 붙여넣기 (화면엔 안 보여요) 후 Enter: ").strip()
        if not token:
            continue
        ok, err = check(token)
        if ok:
            save({"GITHUB_TOKEN": token})
            print("\n연결 완료! 이제 업데이트.bat 은 브라우저 없이 바로 받고, 매일 아침 자동 실행 때도 알아서 최신으로 바꿔요.")
            return
        print(f"이 토큰으로는 저장소를 못 읽어요 ({err}). blog-auto 선택·Contents Read-only 인지 확인하고 다시 붙여넣어 주세요.")
    print("세 번 실패했어요. 토큰 화면을 다시 확인한 뒤 16_업데이트연결.bat 을 다시 실행하세요.")


if __name__ == "__main__":
    main()
