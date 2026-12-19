"""run.bat이 부르는 실행기: 자동 업데이트 → 끌어다 놓은 영상으로 프리미어 편집 패키지 만들기."""
from __future__ import annotations

import subprocess
import sys

from . import update


def main() -> int:
    update.main()
    try:
        from . import shortcut
        if shortcut.create():
            print("바탕화면에 프로그램 아이콘을 만들었어요. 다음부터는 그걸 쓰면 돼요.")
    except Exception:
        pass
    print()
    if len(sys.argv) < 2:
        print("영상 파일을 run.bat 위로 끌어다 놓으세요. (여러 개면 순서대로 이어 붙여 한 패키지로 만들어요)")
        print("설정은 settings.ini의 [studio] 부분을 메모장으로 열어서 바꿀 수 있어요.")
        return 0
    code = subprocess.run([sys.executable, "-m", "studio", "make", *sys.argv[1:]], cwd=update.ROOT).returncode
    if code:
        print("\n[실패] 위 오류 메시지를 캡처해서 보내 주세요.")
    return code


if __name__ == "__main__":
    sys.exit(main())
