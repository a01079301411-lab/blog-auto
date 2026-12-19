"""리즈 편집 스튜디오의 기반 부품 (음성 인식, FFmpeg, 얼굴 인식, 글꼴, 업데이트 등).

편집 기능 본체는 studio 패키지에 있다.
"""

# 업데이트할 때마다 올린다 (프로그램 창 제목과 업데이트 확인에 보인다)
__version__ = "11.0"

# 윈도우에서 한글 경로(사용자 이름, 바탕 화면 등)를 FFmpeg가 못 여는 컴퓨터가 있어서 미리 바꿔 준다
from . import winpath as _winpath  # noqa: E402

_winpath.install()
