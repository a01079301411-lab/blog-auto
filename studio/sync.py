"""자막 싱크 보정.

음성 인식(Whisper)의 단어 시각은 0.1~0.5초씩 어긋나는 일이 많다. 특히 말이 시작되기 전 무음에
단어 시작을 붙이거나(자막이 먼저 뜸), 말이 끝난 뒤까지 단어 끝을 늘린다(자막이 늦게 사라짐).
그래서 실제 소리(말소리 대역 250~4000Hz의 크기)를 10ms 단위로 재서
- 자막 시작 = 그 근처에서 말소리가 실제로 올라오는 순간
- 말 끝 = 말소리가 실제로 잦아드는 순간
으로 맞춘다. 근처에 뚜렷한 시작/끝이 없으면(말이 이어지는 중간) 음성 인식 시각을 그대로 둔다.

또 AI가 고친 말자막 문구가 엉뚱한 단어 번호에 붙으면 자막 전체가 밀리므로, 문구와 그 번호의
실제 단어를 비교해서 어긋났으면 가까운 번호로 다시 맞춘다.
"""
from __future__ import annotations

import difflib

import numpy as np

SR = 16000
HOP = 160          # 10ms
WIN = 400          # 25ms
BAND = (250, 4000)


def envelope(audio: np.ndarray, sr: int = SR) -> np.ndarray:
    """말소리 대역 크기(dB), 10ms마다 하나."""
    if not len(audio):
        return np.zeros(0, np.float32)
    n = max(0, (len(audio) - WIN) // HOP + 1)
    out = np.empty(n, np.float32)
    freqs = np.fft.rfftfreq(WIN, 1 / sr)
    band = (freqs >= BAND[0]) & (freqs <= BAND[1])
    win = np.hanning(WIN).astype(np.float32)
    step = 20000  # 한 번에 200초씩 (메모리 절약)
    for a in range(0, n, step):
        b = min(n, a + step)
        idx = (np.arange(a, b) * HOP)[:, None] + np.arange(WIN)[None, :]
        frames = audio[idx] * win
        spec = np.abs(np.fft.rfft(frames, axis=1)[:, band]) ** 2
        out[a:b] = 10 * np.log10(spec.mean(axis=1) + 1e-10)
    return out


class Timeline:
    """여러 원본의 소리 크기를 이어 붙인 전체 타임라인."""

    def __init__(self):
        self.parts: list[tuple[float, np.ndarray]] = []

    def add(self, offset: float, audio: np.ndarray) -> None:
        self.parts.append((offset, envelope(audio)))

    def _env(self, t: float):
        for off, env in self.parts:
            if off - 1e-6 <= t < off + len(env) * HOP / SR:
                return off, env
        return None, None

    def _levels(self, env, i0, i1):
        i0, i1 = max(0, i0), min(len(env), i1)
        return env[i0:i1], i0

    def _threshold(self, env, i: int) -> float | None:
        ctx, _ = self._levels(env, i - 150, i + 150)  # 앞뒤 1.5초
        if len(ctx) < 20:
            return None
        floor, peak = np.percentile(ctx, 15), np.percentile(ctx, 95)
        if peak - floor < 10:  # 말소리와 배경의 차이가 작으면(시끄러운 곳) 보정하지 않는다
            return None
        return floor + max(6.0, 0.35 * (peak - floor))

    def onset(self, t: float, before: float = 0.35, after: float = 0.30) -> float | None:
        """t 근처에서 말소리가 실제로 시작되는 시각 (조용함 → 소리)."""
        off, env = self._env(t)
        if env is None:
            return None
        i = int(round((t - off) * SR / HOP))
        th = self._threshold(env, i)
        if th is None:
            return None
        seg, base = self._levels(env, i - int(before * 100), i + int(after * 100))
        above = seg > th
        best = None
        for k in range(len(seg)):
            if not above[k]:
                continue
            quiet = seg[max(0, k - 8):k]  # 바로 앞 80ms는 조용해야 '시작'
            if len(quiet) >= 4 and (quiet < th).all() and above[k:k + 4].sum() >= 3:
                cand = off + (base + k) * HOP / SR + 0.02  # 25ms 창이 소리에 먼저 걸리는 만큼 보정
                if best is None or abs(cand - t) < abs(best - t):
                    best = cand
        return best

    def offset_end(self, t: float, before: float = 0.40, after: float = 0.25) -> float | None:
        """t 근처에서 말소리가 실제로 끝나는 시각 (소리 → 조용함)."""
        off, env = self._env(t)
        if env is None:
            return None
        i = int(round((t - off) * SR / HOP))
        th = self._threshold(env, i)
        if th is None:
            return None
        seg, base = self._levels(env, i - int(before * 100), i + int(after * 100))
        above = seg > th
        best = None
        for k in range(1, len(seg)):
            if above[k - 1] and not above[k] and len(seg[k:k + 15]) >= 10 and (seg[k:k + 15] < th).all():
                cand = off + (base + k) * HOP / SR
                if best is None or abs(cand - t) < abs(best - t):
                    best = cand
        return best

    def fix_words(self, words) -> int:
        """비정상적으로 길게 잡힌 단어(앞 무음까지 먹은 단어)의 시작을 실제 말소리로 옮긴다.

        음성 인식은 긴 무음 뒤 첫 단어의 시작을 무음 시작에 붙이는 일이 있다
        (예: '왜 자꾸 져?'가 26초 동안 떠 있음). 고친 단어 수를 돌려준다."""
        fixed = 0
        for w in words:
            n = max(1, len("".join(ch for ch in w.text if ch.isalnum())))
            limit = 0.45 + 0.3 * n  # 한 글자 0.3초를 넘게 끄는 경우는 드물다
            if w.end - w.start <= limit:
                continue
            new = self.last_onset(w.start, w.end)
            if new is None or w.end - new > limit * 3:
                new = w.end - limit  # 소리로 못 찾으면 글자 수에 맞는 길이로
            if new > w.start + 0.05:
                w.start = round(new, 3)
                fixed += 1
        return fixed

    def last_onset(self, a: float, b: float) -> float | None:
        """a~b 안에서 말소리가 마지막으로 시작되는 시각 (그 뒤로 끝까지 대부분 소리가 있는 곳)."""
        off, env = self._env(b - 0.01)
        if env is None:
            return None
        i0 = max(0, int((a - off) * 100))
        i1 = min(len(env), int((b - off) * 100))
        if i1 - i0 < 10:
            return None
        th = self._threshold(env, (i0 + i1) // 2)
        if th is None:
            return None
        seg = env[i0:i1] > th
        if not seg.any():
            return None
        best = None
        for k in range(1, len(seg)):
            if seg[k] and not seg[k - 1] and seg[k:].mean() >= 0.5:
                best = k
                break  # 가장 이른 '끝까지 이어지는' 시작
        if best is None:
            best = int(np.argmax(seg))
        return off + (i0 + best) / 100 + 0.02

    def refine(self, start: float, end: float) -> tuple[float, float, bool]:
        """(시작, 말 끝, 바뀌었는지)"""
        s2 = self.onset(start)
        e2 = self.offset_end(end)
        ns = s2 if s2 is not None else start
        ne = e2 if e2 is not None else end
        if ne - ns < 0.15:  # 이상하게 짧아지면 보정하지 않는다
            return start, end, False
        return ns, ne, (s2 is not None or e2 is not None)


# ------------------------------------------------------------ AI 단어 번호 확인

def _plain(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def similarity(text: str, words, a: int, b: int) -> float:
    if a < 0 or b >= len(words) or b < a:
        return 0.0
    return difflib.SequenceMatcher(None, _plain(text), _plain("".join(w.text for w in words[a:b + 1]))).ratio()


def realign(text: str, words, a: int, b: int, lo: int, hi: int, reach: int = 4) -> tuple[int, int, float]:
    """문구에 가장 잘 맞는 단어 번호 구간 (lo~hi 안에서, 원래 자리 ±reach)."""
    best = (a, b, similarity(text, words, a, b))
    if best[2] >= 0.6:
        return best
    n = b - a
    for da in range(-reach, reach + 1):
        for dn in (-1, 0, 1):
            na, nb = a + da, a + da + n + dn
            if na < lo or nb > hi or nb < na:
                continue
            s = similarity(text, words, na, nb)
            if s > best[2] + 0.1:
                best = (na, nb, s)
    return best
