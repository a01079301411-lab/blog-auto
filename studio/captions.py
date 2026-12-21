"""말자막 규칙 엔진 (채주부 가이드 1·2단계).

- 한 줄 최대 글자 수와 화면 폭(픽셀)을 함께 지킨다 (롱폼 26자, 쇼츠 16자 / 폭 70%)
- 한 문장씩, 쉼표 자리·연결어미 뒤에서 끊고 숫자+단위·안/못+서술어 등은 끊지 않는다
- 말의 첫소리와 동시에 뜨고(먼저 뜨지 않음) 다음 자막이 나올 때까지 유지
- 2초 이상 말이 끊기면 내리고, 3초 이상이면 앞 자막 끝에 '..'
- 컷 편집점을 넘지 않는다
- 두 사람: 겹치거나 앞사람 말이 2초 이하로 짧고 바로 이어지면 두 줄 (나중 사람이 위)
"""
from __future__ import annotations

import functools
import re
import statistics

from .config import rules
from .model import Cue, Phrase, Utterance, Word

CONNECTIVES = ("는데", "은데", "던데", "해서", "어서", "아서", "니까", "으니까", "지만", "는데요",
               "거든", "면서", "다가", "도록", "려고", "길래", "더니", "든지", "자마자")
UNITS = re.compile(r"^(원|만원|천원|억|만|천|백|개|명|살|시|분|초|번|층|kg|g|cm|m|km|%|등|위|년|월|일|"
                   r"장|대|잔|병|그릇|판|바퀴|미터|킬로|점|회|차|퍼|퍼센트)")
NO_BREAK_AFTER = {"안", "못", "더", "덜", "제일", "가장", "이", "그", "저", "이런", "그런", "저런",
                  "어떤", "무슨", "한", "두", "세", "네", "몇", "왜"}
SMALL_FILLERS = {"아", "어", "음", "으", "네", "에", "흠", "엄"}
LAUGH_ONLY = re.compile(r"^[\sㅋㅎㅠㅜ하흐크키히헤~!?.]*$")


# ------------------------------------------------------------ 글자 폭

@functools.cache
def _font(size: int, path: str):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return None


@functools.cache
def font_path(style: str = "speech_caption") -> str:
    """자막 종류(rules.json의 항목 이름)별 글꼴 파일. 말자막 = KoPub 바탕체 Medium."""
    try:
        from shortform import fonts
        r = rules()
        names = r.get(style, {}).get("font") or r["speech_caption"]["font"]
        path, _ = fonts.find_or_fallback(names)
        return path
    except Exception:
        return ""


def text_width(text: str, size: int, path: str | None = None) -> float:
    """글꼴 크기 size로 썼을 때의 픽셀 폭 (외곽선 제외)."""
    path = path if path is not None else font_path()
    f = _font(size, path) if path else None
    if f is None:
        return sum(size * (0.95 if ord(c) > 0x2E80 else 0.55) for c in text)
    return float(f.getlength(text))


def visible_len(text: str) -> int:
    """가이드의 글자 수: 띄어쓰기·!·?·숫자 모두 포함."""
    return len(text)


def limits(fmt: str, width: int) -> tuple[int, float, int]:
    """(최대 글자 수, 최대 픽셀 폭, 글꼴 크기)"""
    sc = rules()["speech_caption"]
    chars = sc["short_max_chars"] if fmt == "short" else sc["max_chars"]
    size = sc[fmt]["size"]
    return chars, width * sc["max_width_ratio"], size


def fits(text: str, fmt: str, width: int, size: int | None = None) -> bool:
    chars, px, base = limits(fmt, width)
    return visible_len(text) <= chars and text_width(text, size or base) <= px


# ------------------------------------------------------------ 표기 정리

def clean_text(text: str) -> str:
    r = rules()["text"]
    t = text.replace("…", "..").strip()
    t = re.sub(r"\.{3,}", "..", t)
    t = re.sub(r"(?<!\.)(?<!\d)\.(?!\.)|(?<=\d)\.(?!\d)(?!\.)", "", t)   # 마침표 (소수점·'..' 제외)
    t = re.sub(r"(?<!\d),|,(?!\d{3})", "", t)                          # 쉼표 (1,000 제외)
    for bad, good in r["profanity"].items():
        t = t.replace(bad, good)
    t = re.sub(r"[\"'“”‘’]{2,}", "\"", t)
    return re.sub(r"\s+", " ", t).strip()


def droppable(text: str) -> bool:
    """웃음소리만 있거나 '아', '네' 같은 작은 추임새뿐이면 자막을 넣지 않는다."""
    t = text.strip()
    if not t:
        return True
    if LAUGH_ONLY.match(t) and re.search(r"[ㅋㅎㅠㅜ하흐크키히헤]", t):
        return True
    return re.sub(r"[~!?.]", "", t) in SMALL_FILLERS


# ------------------------------------------------------------ 단어 ↔ 글자 시간 맞추기

def _token_times(tokens: list[str], words: list[Word]) -> list[tuple[float, float]]:
    """자막 글(토큰)의 각 조각이 실제로 말해진 시간. 글자 비율로 단어 시간에 맞춘다."""
    if not words:
        return [(0.0, 0.0)] * len(tokens)
    if len(tokens) == len(words):
        return [(w.start, w.end) for w in words]
    wl = [max(len(w.text.strip()), 1) for w in words]
    total_w = float(sum(wl))
    spans, acc = [], 0.0
    for w, n in zip(words, wl):
        spans.append((acc / total_w, (acc + n) / total_w, w))
        acc += n

    def at(frac: float, prefer_start: bool) -> float:
        for a, b, w in spans:
            if frac <= b + 1e-9:
                if prefer_start and frac - a < (b - a) * 0.5:
                    return w.start  # 단어 앞부분이면 그 단어의 첫소리
                if not prefer_start and b - frac < (b - a) * 0.5:
                    return w.end
                return w.start + (w.end - w.start) * (frac - a) / max(b - a, 1e-9)
        return words[-1].end

    tl = [max(len(t), 1) for t in tokens]
    total_t = float(sum(tl))
    out, acc = [], 0.0
    for n in tl:
        out.append((at(acc / total_t, True), at((acc + n) / total_t, False)))
        acc += n
    # 시간이 거꾸로 가지 않게
    for i in range(1, len(out)):
        s, e = out[i]
        s = max(s, out[i - 1][0])
        out[i] = (s, max(e, s))
    return out


# ------------------------------------------------------------ 나누기

def _join(tokens) -> str:
    return " ".join(t for t, _, _ in tokens)


def _break_score(left: list, right: list) -> float:
    """여기서 끊으면 몇 점인지 (높을수록 좋은 자리, -inf는 금지)."""
    a = left[-1][0]
    b = right[0][0]
    mt = rules()["speech_caption"]["min_tail_chars"]
    if len(_join(left).replace(" ", "")) < mt or len(_join(right).replace(" ", "")) < mt:
        return float("-inf")  # 한두 글자만 남게 끊지 않는다
    if re.search(r"\d$", a) and UNITS.match(b):
        return float("-inf")  # 숫자+단위
    if a in NO_BREAK_AFTER:
        return float("-inf")  # 안/못+서술어, 꾸미는 말+꾸밈 받는 말
    score = 0.0
    if re.search(r"[?!]$", a) or a.endswith(".") or a.endswith("~"):
        score += 6
    elif a.endswith(","):
        score += 4
    elif any(re.sub(r"[,.!?~]+$", "", a).endswith(c) for c in CONNECTIVES):
        score += 3
    elif re.search(r"(고|면|며|게)$", re.sub(r"[,.!?~]+$", "", a)):
        score += 1.5
    if re.search(r"[A-Za-z]$", a) and re.match(r"[A-Za-z]", b):
        score -= 4  # 영어 단어 사이
    return score


def _natural(tokens: list) -> list[list]:
    """문장 끝(. ? !)에서 항상, 쉼표 자리에서는 앞말이 10자를 넘을 때 끊는다."""
    head = rules()["speech_caption"]["merge_comma_head_chars"]
    out, cur = [], []
    for i, tok in enumerate(tokens):
        cur.append(tok)
        last = i == len(tokens) - 1
        t = tok[0]
        if last:
            break
        if re.search(r"[.?!]$", t) and not t.endswith(".."):
            out.append(cur)
            cur = []
        elif t.endswith(",") and len(_join(cur)) > head:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _fit(tokens: list, fmt: str, width: int) -> list[list]:
    text = clean_text(_join(tokens))
    if fits(text, fmt, width) or len(tokens) < 2:
        return [tokens]
    best, best_score = None, float("-inf")
    n = len(tokens)
    for i in range(1, n):
        left, right = tokens[:i], tokens[i:]
        s = _break_score(left, right)
        if s == float("-inf"):
            continue
        # 길이가 비슷할수록, 왼쪽이 한 줄에 들어갈수록 좋다
        la, lb = len(_join(left)), len(_join(right))
        s -= abs(la - lb) * 0.15
        if fits(clean_text(_join(left)), fmt, width):
            s += 2
        if s > best_score:
            best, best_score = i, s
    if best is None:  # 규칙상 끊을 자리가 없으면 가운데에서라도 (검수표에 남는다)
        best = n // 2
    return _fit(tokens[:best], fmt, width) + _fit(tokens[best:], fmt, width)


def split_at_times(tokens: list, times: list[float]) -> list[list]:
    """컷 편집점: 자막이 컷을 넘지 않도록 그 시각에서 나눈다."""
    pieces = [tokens]
    for c in times:
        nxt = []
        for p in pieces:
            if p[0][1] < c - 0.05 < p[-1][2] - 0.2 and len(p) > 1:
                k = min(range(1, len(p)), key=lambda i: abs(p[i][1] - c))
                nxt += [p[:k], p[k:]]
            else:
                nxt.append(p)
        pieces = nxt
    return pieces


# ------------------------------------------------------------ 자막 만들기

def phrases_to_pieces(utterances: list[Utterance], words: list[Word], fmt: str, width: int,
                      cuts: list[float]) -> list[dict]:
    pieces = []
    for u in utterances:
        for ph in u.phrases:
            w0, w1 = max(0, ph.w0), min(len(words) - 1, ph.w1)
            if w1 < w0:
                continue
            ws = words[w0:w1 + 1]
            text = ph.text.strip()
            if u.label and not text.startswith(u.label):
                text = f"{u.label} {text}"
            toks = text.split()
            if not toks:
                continue
            times = _token_times(toks, ws)
            tokens = [(t, s, e) for t, (s, e) in zip(toks, times)]
            loud = max((w.db for w in ws), default=-60.0)
            for nat in _natural(tokens):
                for part in split_at_times(nat, cuts):
                    for fitted in _fit(part, fmt, width):
                        pieces.append({"tokens": fitted, "speaker": u.speaker, "creator": u.creator,
                                       "shout": ph.shout, "db": loud})
    pieces.sort(key=lambda p: p["tokens"][0][1])
    return pieces


def build_cues(utterances: list[Utterance], words: list[Word], *, fmt: str, width: int,
               duration: float, cuts: list[float], timeline=None,
               stats: dict | None = None) -> tuple[list[Cue], list[tuple[float, str]]]:
    """말자막을 만든다. (자막 목록, 강조 후보 [(시각, 내용)])

    timeline(sync.Timeline)이 있으면 자막 시작·말 끝을 실제 말소리에 맞춘다."""
    sc = rules()["speech_caption"]
    em = rules()["emphasis"]
    pieces = phrases_to_pieces(utterances, words, fmt, width, cuts)

    # 화자별 평균 소리 크기 (소리 지름 판단 기준)
    by_spk: dict[str, list[float]] = {}
    for p in pieces:
        by_spk.setdefault(p["speaker"], []).append(p["db"])
    avg = {k: statistics.median(v) for k, v in by_spk.items() if v}

    cues: list[Cue] = []
    candidates: list[tuple[float, str]] = []
    for p in pieces:
        text = clean_text(_join(p["tokens"]))
        if droppable(text):
            continue
        start, speech_end = p["tokens"][0][1], p["tokens"][-1][2]
        if timeline is not None:
            s2, e2, moved = timeline.refine(start, speech_end)
            if stats is not None:
                stats["total"] = stats.get("total", 0) + 1
                if moved:
                    shift = max(abs(s2 - start), abs(e2 - speech_end))
                    stats["fixed"] = stats.get("fixed", 0) + int(shift >= 0.08)
                    stats["max_shift"] = float(max(stats.get("max_shift", 0.0), round(abs(s2 - start), 2)))
            start, speech_end = s2, e2
        speech_end = max(speech_end, start + 0.15)  # 말 끝이 시작보다 앞서는 일 방지
        loud = p["db"] - avg.get(p["speaker"], p["db"]) >= em["loudness_over_speaker_db"]
        emphasis = bool(p["shout"] and loud)
        if p["shout"] != loud:
            candidates.append((start, text))
        cues.append(Cue(start=round(start, 3), end=0.0, text=text, speaker=p["speaker"],
                        creator=p["creator"], emphasis=emphasis, speech_end=round(speech_end, 3)))

    cues.sort(key=lambda c: c.start)
    _merge_flash(cues, sc["short_max_chars" if fmt == "short" else "max_chars"])
    _timing(cues, duration, cuts, sc)
    _stack(cues, sc, cuts)
    return cues, candidates


MIN_SHOW = 0.5  # 이보다 짧게 보였다 사라지면 못 읽는다


def _merge_flash(cues: list[Cue], max_chars: int) -> None:
    """다음 자막이 0.5초도 안 돼 나오는 짧은 자막 처리 (깜빡이는 자막 방지).

    같은 사람이면 한 자막으로 합치고('세 명이야? 네 명이야?'), 너무 길어 못 합치면
    다음 자막을 0.5초 뒤로 민다(그래도 다음 말이 끝나기 전에 나오도록)."""
    i = 0
    while i < len(cues) - 1:
        a, b = cues[i], cues[i + 1]
        if b.start - a.start >= MIN_SHOW or a.speaker != b.speaker:
            i += 1
            continue
        if len(a.text) + 1 + len(b.text) <= max_chars + 4:
            a.text = f"{a.text} {b.text}"
            a.speech_end = max(a.speech_end, b.speech_end)
            a.emphasis = a.emphasis or b.emphasis
            del cues[i + 1]
            continue  # 합친 자막을 다음 것과 다시 본다
        later = a.start + MIN_SHOW
        if later < b.speech_end - 0.2:
            b.start = round(later, 3)
        i += 1


def _timing(cues: list[Cue], duration: float, cuts: list[float], sc: dict) -> None:
    for i, c in enumerate(cues):
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        if nxt is None:
            c.end = min(c.speech_end + 0.5, duration)
        else:
            gap = nxt - c.speech_end
            if gap >= sc["hide_after_gap"]:
                c.end = min(c.speech_end + 0.3, nxt)
                if gap >= sc["ellipsis_after_gap"] and not c.text.endswith(".."):
                    c.text = c.text.rstrip("~") + ".."
            else:
                c.end = nxt
        # 컷 편집점에서 자막도 끝난다. 단, 말이 아직 이어지는 중이면 자르지 않는다
        # (말하는 도중 화면만 바뀌는 곳에서 자막이 0.1초 만에 사라지던 문제)
        for cut in cuts:
            if max(c.start, c.speech_end) - 0.05 < cut < c.end:
                c.end = cut
                break
        c.end = round(max(c.end, c.start + 0.1), 3)


def _next_cut(cuts: list[float], t: float) -> float:
    return min((c for c in cuts if c > t + 0.05), default=float("inf"))


def _stack(cues: list[Cue], sc: dict, cuts: list[float] = ()) -> None:
    """두 사람 말: 겹치거나 앞사람 말이 2초 이하로 짧고 바로 이어지면 두 줄로 쌓는다."""
    i = 0
    while i < len(cues) - 1:
        a, b = cues[i], cues[i + 1]
        overlap = a.speech_end > b.start + 0.05
        short_follow = (a.speech_end - a.start <= sc["stack_max_prev_speech"]
                        and b.start - a.speech_end <= sc["stack_max_gap"])
        if a.speaker != b.speaker and a.line == "single" and (overlap or short_follow):
            a.line, b.line = "lower", "upper"
            # 다음 자막이 나올 때 같이 사라진다 (단, 앞사람 말이 끝난 뒤 컷이 있으면 거기까지)
            a.end = max(a.speech_end, a.start + MIN_SHOW, min(b.end, _next_cut(cuts, a.speech_end)))
            i += 2
            continue
        i += 1


def layout(cues: list[Cue]) -> None:
    """시간만 보고 줄 위치를 다시 정한다 (자막을 손으로 고친 뒤 다시 만들 때)."""
    speech = sorted([c for c in cues if c.kind == "speech"], key=lambda c: (c.start, c.end))
    for c in speech:
        c.line = "single"
    for i, c in enumerate(speech):
        for p in speech[max(0, i - 3):i]:
            if p.end > c.start + 0.02 and p.line in ("single", "lower"):
                if p.speaker == c.speaker:  # 한 사람 말은 두 줄로 쌓지 않는다 → 앞 자막을 끊는다
                    p.end = max(p.start + 0.1, c.start)
                    continue
                p.line, c.line = "lower", "upper"
                break
    for c in cues:
        if c.kind != "bracket":
            continue
        over = [s for s in speech if s.start < c.end and c.start < s.end]
        c.line = "top" if any(s.line == "upper" for s in over) else ("upper" if over else "single")


# ------------------------------------------------------------ AI 없이 쓸 때

def fallback_utterances(words: list[Word], sentences: list, speaker: str = "화자1") -> list[Utterance]:
    """음성 인식 문장을 그대로 한 사람 말로 본다 (AI를 쓸 수 없을 때)."""
    out, wi = [], 0
    for s in sentences:
        idx = [i for i in range(wi, len(words)) if s.start - 0.05 <= (words[i].start + words[i].end) / 2 <= s.end + 0.05]
        if not idx:
            continue
        wi = idx[-1] + 1
        text = " ".join(words[i].text.strip() for i in idx)
        out.append(Utterance(speaker, True, [Phrase(text, idx[0], idx[-1])]))
    return out
