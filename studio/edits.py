"""사람이 고치는 파일들: 자막편집.txt (자막 전체), 검수표.txt, 업로드정보.txt, 자막.srt."""
from __future__ import annotations

import re

from .config import parse_cast
from .model import Cue, Project

KINDS = {"speech": "말", "bracket": "괄호", "sub": "보조", "punch": "펀치", "laugh": "ㅋㅋ", "title": "제목"}
BACK = {"말": "speech", "말!": "speech", "괄호": "bracket", "보조": "sub", "펀치": "punch", "ㅋㅋ": "laugh", "제목": "title"}

HEADER = """# 자막 편집 파일 — 고친 뒤 프로그램의 [자막 고치고 다시 만들기]를 누르세요.
# 한 줄 = 자막 하나:   시작 ~ 끝 | 화자 | 종류 | 내용
# 종류: 말 / 말! (소리 지름·화냄 → 빨간 큰 자막) / 괄호 / 보조 (작은 설명 자막) / 펀치 / ㅋㅋ / 제목 ('흰 줄 / 빨간 줄')
# 시간은 분:초 (예 0:03.25). 줄을 지우면 빠지고, 새 줄을 넣으면 들어가요.
# 화자 이름을 고치면 색도 바뀌어요: 맨 아래 '출연자:' 줄의 크리에이터는 흰색, 그 외는 노란색.
# 두 사람이 겹치는 시간은 자동으로 두 줄(나중에 말한 사람이 위)로 놓아요.
"""


def _t(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:05.2f}"


def _parse_t(s: str) -> float:
    s = s.strip()
    if ":" in s:
        m, _, sec = s.rpartition(":")
        return int(m or 0) * 60 + float(sec)
    return float(s)


def cast_text(cast: list[dict]) -> str:
    return ", ".join(f"{c['name']}={'크리에이터' if c['creator'] else (c.get('role') or '그 외')}" for c in cast)


def write_caption_file(p: Project, path: str) -> None:
    lines = [HEADER]
    for c in sorted(p.cues, key=lambda c: (c.start, c.kind != "title")):
        kind = "말!" if (c.kind == "speech" and c.emphasis) else KINDS.get(c.kind, c.kind)
        who = c.speaker if c.kind == "speech" else "-"
        lines.append(f"{_t(c.start)} ~ {_t(c.end)} | {who} | {kind} | {c.text}")
    lines.append("")
    lines.append(f"출연자: {cast_text(p.cast)}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


LINE = re.compile(r"^\s*([\d:.]+)\s*~\s*([\d:.]+)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*)$")


def read_caption_file(p: Project, path: str) -> tuple[list[Cue], list[str]]:
    """(자막 목록, 읽지 못한 줄)"""
    with open(path, encoding="utf-8-sig") as f:
        raw = f.read().splitlines()
    for line in raw:
        if line.strip().startswith("출연자:"):
            p.cast = parse_cast(line.split(":", 1)[1])
    cues, bad = [], []
    old = {(round(c.start, 2), c.text): c for c in p.cues}
    for line in raw:
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("출연자:"):
            continue
        m = LINE.match(s)
        if not m:
            bad.append(s)
            continue
        a, b, who, kind, text = m.groups()
        try:
            start, end = _parse_t(a), _parse_t(b)
        except ValueError:
            bad.append(s)
            continue
        k = BACK.get(kind.strip())
        if not k or end <= start or not text.strip():
            bad.append(s)
            continue
        who = who.strip() if k == "speech" else ""
        prev = old.get((round(start, 2), text.strip()))
        cues.append(Cue(start=start, end=end, text=text.strip(), kind=k, speaker=who,
                        creator=p.creator_of(who) if k == "speech" else True,
                        emphasis=kind.strip() == "말!",
                        speech_end=prev.speech_end if prev else 0.0))
    return cues, bad


def write_srt(p: Project, path: str) -> None:
    speech = sorted([c for c in p.cues if c.kind == "speech"], key=lambda c: c.start)

    def ts(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    out = []
    for i, c in enumerate(speech, 1):
        out += [str(i), f"{ts(c.start)} --> {ts(c.end)}", c.text, ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))


MARK = {True: "✅", False: "❌", None: "👀"}


def write_report(p: Project, path: str, notes: list[str]) -> str:
    fails = [c for c in p.checks if c["ok"] is False]
    looks = [c for c in p.checks if c["ok"] is None]
    lines = [f"납품 검수표 — {p.name}",
             f"{'쇼츠' if p.fmt == 'short' else '롱폼'} {p.width}×{p.height} · {p.duration:.1f}초 · "
             f"자막 {sum(1 for c in p.cues if c.kind == 'speech')}개 · 크롭 {len(p.crops)}개 · 효과음 {len(p.sfx)}개",
             f"결과: 통과 {sum(1 for c in p.checks if c['ok'])} · 고칠 것 {len(fails)} · 사람 확인 {len(looks)}",
             "(✅ 통과  ❌ 고칠 것  👀 사람이 보고 확인)", ""]
    group = None
    for c in p.checks:
        if c["group"] != group:
            group = c["group"]
            lines += ["", f"■ {group}"]
        extra = f" — {c['detail']}" if c["detail"] else ""
        when = ""
        if c["times"] and c["ok"] is not True:
            when = "  [" + ", ".join(_t(t) for t in c["times"][:8]) + (" …" if len(c["times"]) > 8 else "") + "]"
        lines.append(f"  {MARK[c['ok']]} {c['item']}{extra}{when}")
    if notes:
        lines += ["", "■ 참고"] + [f"  - {n}" for n in notes]
    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return text


def write_upload(p: Project, path: str) -> None:
    m = p.meta or {}
    lines = ["업로드 정보 (AI 제안 — 확인 후 사용)", "",
             f"제목: {m.get('title', '')}",
             f"해시태그: {' '.join(m.get('hashtags', []))}",
             f"엔딩 댓글 유도 자막: {m.get('ending_comment', '')}", "",
             "설명:", m.get("description", "")]
    if m.get("bgm_note"):
        lines += ["", f"배경음악: {m['bgm_note']}"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
