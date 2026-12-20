"""효과음(4단계)과 배경음악.

효과음
- sfx 폴더 아래 어디든(<종류>/, '<종류> 효과음'/ 폴더, 또는 채주부 효과음 목록에 있는 파일 이름)에서 고른다.
  없으면 함께 배포된 sfx_library, 그래도 없으면 기본음을 만들어 쓴다.
- 파형이 시작되는 지점을 맞추기 위해 앞부분 무음(-45dBFS 미만)을 잘라내고,
  피크를 -23dBFS로 맞춘 모노 WAV를 패키지에 넣는다 → 프리미어에서 클립 시작 = 소리 시작, 볼륨 0dB.
배경음악
- bgm 폴더의 음악(저작권 안전 소스만 넣기), 없으면 프로그램이 직접 만든 곡.
- -14 LUFS로 맞춘 뒤 대사 구간 -18dB, 대사 없는 구간 -10dB 키프레임(프리미어에서 바로 조절 가능).
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import subprocess
import wave

import numpy as np

from shortform import media
from .config import ROOT, rules

SR = 48000
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".aif", ".aiff")
SFX_DIR = os.path.join(ROOT, "sfx")
BGM_DIR = os.path.join(ROOT, "bgm")


def decode(path: str, channels: int = 1, sr: int = SR) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vn",
                          "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True, creationflags=media.NO_WINDOW).stdout
    data = np.frombuffer(out, np.float32)
    return data.reshape(-1, channels) if channels > 1 else data


def write_wav(path: str, data: np.ndarray, sr: int = SR) -> None:
    data = np.clip(data, -1, 1)
    ch = 1 if data.ndim == 1 else data.shape[1]
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((data * 32767).astype("<i2").tobytes())
    os.replace(tmp, path)


# ------------------------------------------------------------ 기본 효과음 (폴더가 비어 있을 때)

def _env(n, attack=0.005, release=0.15):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(attack, 1e-4)) * np.exp(-t / max(release, 1e-4))


def _tone(freqs, dur, release=0.15, wave_fn=np.sin):
    n = int(dur * SR)
    f = np.interp(np.arange(n), np.linspace(0, n, len(freqs)), freqs)
    phase = 2 * np.pi * np.cumsum(f) / SR
    return wave_fn(phase) * _env(n, release=release)


def _noise(dur, release, lowpass=0.0, seed=1):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(dur * SR))
    if lowpass:
        k = max(1, int(SR / lowpass))
        x = np.convolve(x, np.ones(k) / k, mode="same")
    return x * _env(len(x), release=release)


def _mix(*parts):
    n = max(len(x) for x in parts)
    out = np.zeros(n)
    for x in parts:
        out[:len(x)] += x
    return out


def synth(kind: str) -> np.ndarray:
    pad = np.zeros(int(0.05 * SR))  # 일부러 앞에 무음 (정렬 기능이 잘라낸다)
    if kind == "팝업":
        s = _tone([900, 1500], 0.12, 0.05)
    elif kind == "충격":
        s = _mix(_tone([120, 40], 0.9, 0.35), 0.6 * _noise(0.6, 0.12, 3000))
    elif kind == "전환":
        n = _noise(0.45, 0.5, 0)
        s = n * np.sin(np.linspace(0, np.pi, len(n))) * 0.6
    elif kind == "코믹":
        t = np.arange(int(0.5 * SR)) / SR
        s = np.sin(2 * np.pi * (300 * t + 40 * np.sin(2 * np.pi * 9 * t) / 9)) * _env(len(t), release=0.25)
    elif kind == "긴장":
        s = _mix(*[_tone([55 * m, 55 * m], 1.6, 0.9) for m in (1, 1.06)]) * 0.6
    elif kind == "귀여운":
        s = np.concatenate([_tone([1760, 1760], 0.12, 0.08), _tone([2349, 2349], 0.25, 0.12)])
    elif kind == "공격":
        s = _mix(_tone([160, 50], 0.25, 0.08), _noise(0.15, 0.04, 6000))
    elif kind == "당황":
        s = _tone([700, 250], 0.7, 0.4, wave_fn=lambda p: np.sign(np.sin(p)) * 0.4)
    elif kind == "물음표":
        s = np.concatenate([_tone([600, 600], 0.13, 0.08), _tone([900, 950], 0.25, 0.15)])
    elif kind == "슬픈":
        s = np.concatenate([_tone([f, f], 0.35, 0.3) for f in (523, 466, 392)])
    else:
        s = _tone([1000, 1000], 0.1, 0.05)
    return np.concatenate([pad, s.astype(np.float32)])


LIBRARY_DIR = os.path.join(ROOT, "sfx_library")  # 프로그램과 함께 배포되는 가이드 효과음
CATALOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sfx_catalog.json")


def _key(name: str) -> str:
    return "".join(name.lower().split()).replace("_", "")


def _catalog() -> dict[str, str]:
    """파일 이름(정규화) → 종류. 채주부 프로젝트의 효과음 정리 목록."""
    import json
    try:
        with open(CATALOG, encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return {}
    return {_key(n): kind for kind, names in data.items() if not kind.startswith("_") for n in names}


def kind_of(path: str) -> str | None:
    """효과음 파일의 종류: 폴더 이름('공격', '공격 효과음') → 목록 → 파일 이름 순."""
    kinds = rules()["sfx"]["kinds"]
    parent = os.path.basename(os.path.dirname(path))
    for k in kinds:
        if parent in (k, f"{k} 효과음", f"{k}효과음"):
            return k
    stem = os.path.splitext(os.path.basename(path))[0]
    hit = _catalog().get(_key(stem))
    if hit:
        return hit
    return next((k for k in kinds if k in stem), None)


def _all_audio(folder: str) -> list[str]:
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "_기본_자동생성"]
        out += [os.path.join(root, f) for f in files if f.lower().endswith(AUDIO_EXT)]
    return sorted(out)


def library(kind: str) -> list[str]:
    """사용자 sfx 폴더(하위 폴더 전부) + 함께 배포된 sfx_library. 둘 다 없으면 기본음."""
    os.makedirs(os.path.join(SFX_DIR, kind), exist_ok=True)  # 종류별 폴더를 만들어 두면 어디에 넣을지 바로 보인다
    files, seen = [], set()
    for folder in (SFX_DIR, LIBRARY_DIR):
        for p in _all_audio(folder) if os.path.isdir(folder) else []:
            name = os.path.basename(p).lower()
            if kind_of(p) == kind and name not in seen:  # 같은 파일을 양쪽에 넣어도 한 번만
                seen.add(name)
                files.append(p)
    if files:
        return files
    default_dir = os.path.join(SFX_DIR, "_기본_자동생성")
    os.makedirs(default_dir, exist_ok=True)
    path = os.path.join(default_dir, f"{kind}.wav")
    if not os.path.exists(path):
        write_wav(path, synth(kind))
    return [path]


def onset(data: np.ndarray, threshold_dbfs: float) -> int:
    """파형이 시작되는 샘플 위치."""
    th = 10 ** (threshold_dbfs / 20)
    idx = np.flatnonzero(np.abs(data) > th)
    return int(idx[0]) if len(idx) else 0


def prepare_sfx(kind: str, index: int, out_path: str) -> tuple[str, float, float, str]:
    """(파일, 길이 초, 잘라낸 앞 무음 초, 원본 이름)"""
    sx = rules()["sfx"]
    files = library(kind)
    src = files[index % len(files)]
    data = decode(src, 1)
    if not len(data):
        data = synth(kind)
    lead = onset(data, sx["onset_threshold_dbfs"])
    data = data[lead:]
    th = 10 ** (sx["onset_threshold_dbfs"] / 20)
    tail = np.flatnonzero(np.abs(data) > th)
    if len(tail):
        data = data[:int(tail[-1]) + int(0.05 * SR)]  # 뒤쪽 무음도 자른다
    cut = len(data) > int(sx.get("max_seconds", 4.0) * SR)
    if cut:  # 긴 효과음(음악처럼 긴 파일)은 앞부분만 쓰고 부드럽게 줄인다
        data = data[:int(sx.get("max_seconds", 4.0) * SR)].copy()
    peak = float(np.abs(data).max()) if len(data) else 0.0
    if peak > 0:
        data = data * (10 ** (sx["peak_dbfs"] / 20) / peak)
    fade = min(len(data), int((0.4 if cut else 0.02) * SR))
    if fade:
        data[-fade:] *= np.linspace(1, 0, fade)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    write_wav(out_path, data.astype(np.float32))
    return out_path, len(data) / SR, lead / SR, os.path.basename(src)


def peak_dbfs(path: str) -> float:
    data = decode(path, 1)
    p = float(np.abs(data).max()) if len(data) else 0.0
    return 20 * np.log10(max(p, 1e-9))


# ------------------------------------------------------------ 배경음악

def _bgm_files(mood_ko: str) -> list[str]:
    """bgm/<분위기>/ 폴더의 곡. 없으면 bgm 폴더 전체."""
    folder = os.path.join(BGM_DIR, mood_ko)
    own = [p for p in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)) if p.lower().endswith(AUDIO_EXT)]
    if own:
        return own
    return [p for p in sorted(glob.glob(os.path.join(BGM_DIR, "**", "*"), recursive=True)) if p.lower().endswith(AUDIO_EXT)]


def plan_segments(fmt: str, duration: float, wanted: list[dict], speech: list[tuple[float, float]]) -> list[dict]:
    """배경음악을 넣을 구간 [{start, end, mood, reason}].

    쇼츠: 전체에 한 곡. 롱폼: 상황에 맞는 구간에만 잠깐씩 (AI 기획 → 규칙으로 다듬기, AI가 없으면 말이 적은 구간)."""
    b = rules()["bgm"]
    moods = b["moods"]
    first_mood = next((w.get("mood") for w in wanted if w.get("mood") in moods), "코믹")
    if fmt == "short" and b.get("short_full", True):
        return [{"start": 0.0, "end": round(duration, 3), "mood": first_mood, "reason": "쇼츠 전체"}]
    lg = b["long"]
    cands = [dict(w) for w in wanted if w.get("end", 0) > w.get("start", 0)]
    if not cands:
        cands = _quiet_spans(duration, speech, lg)
    out: list[dict] = []
    used = 0.0
    for w in sorted(cands, key=lambda w: w["start"]):
        s = max(0.0, float(w["start"]))
        e = min(duration, float(w["end"]), s + lg["max_seconds"])
        if out and s < out[-1]["end"] + lg["min_gap"]:
            continue
        e = min(e, s + lg["max_coverage"] * duration - used)  # 전체 비율을 넘지 않게 줄인다
        if e - s < lg["min_seconds"]:
            continue
        mood = w.get("mood") if w.get("mood") in moods else "신남"
        out.append({"start": round(s, 3), "end": round(e, 3), "mood": mood, "reason": w.get("reason", "")})
        used += e - s
    return out


def _quiet_spans(duration: float, speech: list[tuple[float, float]], lg: dict) -> list[dict]:
    """AI 없이: 말이 적은 구간(이동·준비·몽타주 같은 곳)을 찾는다."""
    step, win = 2.0, 20.0
    talk = np.zeros(int(duration / step) + 1)
    for s, e in speech:
        for k in range(int(s / step), min(len(talk), int(e / step) + 1)):
            talk[k] += 1
    out, t = [], 0.0
    moods = ["신남", "코믹", "잔잔", "긴장"]
    while t + lg["min_seconds"] <= duration:
        k0, k1 = int(t / step), int(min(duration, t + win) / step)
        density = float((talk[k0:k1] > 0).mean()) if k1 > k0 else 1.0
        if density < 0.4:
            out.append({"start": t, "end": min(duration, t + win), "mood": moods[len(out) % len(moods)],
                        "reason": "말이 적은 구간"})
            t += win + lg["min_gap"]
        else:
            t += step
    return out


def segment_keys(start: float, end: float, speech: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """한 구간의 볼륨 키프레임: 서서히 들어오고(페이드 인), 대사 때 작아지고, 서서히 빠진다."""
    lg = rules()["bgm"]["long"]
    fi = 0.05 if start <= 0.01 else min(lg["fade_in"], (end - start) / 3)  # 영상 시작부터면 바로
    fo = 0.5 if end >= duration - 0.01 else min(lg["fade_out"], (end - start) / 3)
    glob_keys = duck_keys(speech, duration)

    def g(t):
        return float(np.interp(t, [k[0] for k in glob_keys], [k[1] for k in glob_keys]))

    keys = [(start, -40.0), (start + fi, g(start + fi))]
    keys += [(t, v) for t, v in glob_keys if start + fi < t < end - fo]
    keys += [(end - fo, g(end - fo)), (end, -40.0)]
    return [(round(t, 3), round(v, 2)) for t, v in keys]


def prepare_segments(pkg: str, segs: list[dict], seed: str, speech: list[tuple[float, float]],
                     duration: float) -> str:
    """구간마다 곡 파일을 만든다. 바로 앞 구간과 같은 곡은 쓰지 않는다. (출처 설명)"""
    from shortform import music
    b = rules()["bgm"]
    out_dir = os.path.join(pkg, "배경음악")
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    lufs = b["normalize_lufs"]
    uses: dict[str, int] = {}
    pos: dict[str, float] = {}
    prev = ""
    own_used, made = False, 0
    for i, sg in enumerate(segs, 1):
        length = sg["end"] - sg["start"]
        files = _bgm_files(sg["mood"])
        dest = os.path.join(out_dir, f"{i:02}_{sg['mood']}.wav")
        src, offset = None, 0.0
        if files:
            h = int(hashlib.md5(f"{seed}-{sg['mood']}".encode("utf-8")).hexdigest(), 16)
            order = [files[(h + k) % len(files)] for k in range(len(files))]
            pick = next((f for f in order if f != prev and uses.get(f, 0) < b["long"]["max_same_song"]), None)
            pick = pick or next((f for f in order if f != prev), order[0])
            total = media.duration(pick) or 0.0
            offset = pos.get(pick, 0.0)
            if total and offset + length > total:
                offset = 0.0  # 곡이 끝나면 처음부터
            src = pick
            pos[pick] = offset + length
            own_used = True
        else:
            # 자작곡: 구간마다 분위기에 맞는 새 곡 (같은 곡 반복 없음)
            src = os.path.join(out_dir, f"_생성_{i:02}.wav")
            music.make(src, b["moods"].get(sg["mood"], "bright"), max(10.0, length + 2), f"{seed}-{i}-{sg['mood']}")
            made += 1
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{offset:.3f}", "-t", f"{length + 0.5:.3f}",
               "-i", src, "-vn", "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11", "-ar", str(SR), "-ac", "2",
               "-c:a", "pcm_s16le", dest]
        media.run(cmd)
        if os.path.basename(src).startswith("_생성_"):
            try:
                os.remove(src)
            except OSError:
                pass
        uses[src] = uses.get(src, 0) + 1
        prev = src
        sg["file"] = os.path.join("배경음악", os.path.basename(dest))
        sg["name"] = os.path.basename(src) if not os.path.basename(src).startswith("_생성_") else f"자작곡 {i}"
        sg["keys"] = segment_keys(sg["start"], sg["end"], speech, duration)
    if not segs:
        return "넣을 구간 없음"
    note = f"{len(segs)}구간 · 전체의 {sum(s['end'] - s['start'] for s in segs) / max(duration, 1) * 100:.0f}%"
    if own_used:
        note += " · bgm 폴더 곡 (출처 표기가 필요한 곡이면 설명란에 적기)"
    if made:
        note += " · 프로그램이 직접 만든 곡 (저작권 걱정 없음)"
    return note


def rekey_segments(segs: list[dict], speech: list[tuple[float, float]], duration: float) -> None:
    for sg in segs:
        sg["keys"] = segment_keys(sg["start"], sg["end"], speech, duration)


def duck_keys(speech: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """배경음악 볼륨 키프레임 [(시각, dB)]."""
    b = rules()["bgm"]
    fade, gap = b["fade"], b["merge_gap"]
    hi, lo = b["idle_gain_db"], b["speech_gain_db"]
    spans: list[list[float]] = []
    for s, e in sorted(speech):
        if spans and s - spans[-1][1] <= gap:
            spans[-1][1] = max(spans[-1][1], e)
        else:
            spans.append([s, e])
    keys = [(0.0, hi)]
    for s, e in spans:
        a = max(keys[-1][0] + 0.01, s - fade)
        keys += [(a, hi), (max(a + 0.01, s), lo), (e, lo), (min(duration, e + fade), hi)]
    keys.append((duration, hi))
    out = []
    for t, v in keys:
        if out and t <= out[-1][0]:
            continue
        out.append((round(t, 3), v))
    return out


def gain_at(keys: list[tuple[float, float]], t: np.ndarray) -> np.ndarray:
    ts = np.array([k[0] for k in keys])
    vs = np.array([k[1] for k in keys])
    return 10 ** (np.interp(t, ts, vs) / 20)
