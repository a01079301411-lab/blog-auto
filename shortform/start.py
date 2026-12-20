"""바탕화면 아이콘이 여는 입구. 새 편집 프로그램(studio) 창을 연다. 무엇이든 실패하면(설치가 덜 됐거나
부품이 없을 때) 조용히 꺼지지 않고 이유를 알림 창과 logs/시작_오류.txt로 알려 준다."""
from __future__ import annotations

import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tell(text: str) -> None:
    try:
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
        with open(os.path.join(ROOT, "logs", "시작_오류.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass
    hint = "프로그램 폴더의 install.bat을 한 번 실행한 뒤 다시 열어 보세요."
    if "No module named" in text:
        hint = "필요한 부품이 이 컴퓨터에 설치되지 않았어요. " + hint
    msg = f"프로그램을 여는 중에 문제가 생겼어요.\n\n{text[-900:]}\n\n{hint}\n그래도 안 되면 이 창을 캡처해서 보내 주세요."
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "리즈 편집 스튜디오", 0x10)
    except Exception:
        print(msg)


def main() -> None:
    os.chdir(ROOT)
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    try:
        from studio import gui
    except Exception:
        _tell(traceback.format_exc())
        sys.exit(1)
    try:  # 바탕화면에서 바로 업데이트할 수 있게 '업데이트' 아이콘을 만들어 둔다 (이미 있으면 그대로)
        from shortform import shortcut
        shortcut.create_update()
    except Exception:
        pass
    gui.main()


if __name__ == "__main__":
    main()
