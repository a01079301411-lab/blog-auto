"""미리보기 영상: 프리미어 패키지와 똑같은 배치(크롭·자막 그림·효과음·배경음악)를 FFmpeg로 구워
휴대폰으로 바로 확인할 수 있게 한다. 최종본은 프리미어에서 내보낸다."""
from __future__ import annotations

import os
import tempfile

import numpy as np

from shortform import media
from .analyze import base_position, crop_position, framing_filter
from .audio import SR, decode, gain_at
from .config import rules
from .graphics import blank
from .model import Project
from .premiere import VIDEO_TRACKS


def _pieces(p: Project):
    for si, src in enumerate(p.sources):
        s0, s1 = src.start, src.start + src.duration
        crops = [c for c in p.crops if c.source_index == si]
        pts = sorted({s0, s1} | {max(s0, c.start) for c in crops} | {min(s1, c.end) for c in crops})
        for a, b in zip(pts, pts[1:]):
            if b - a < 0.02:
                continue
            crop = next((c for c in crops if c.start <= a + 1e-6 and b <= c.end + 1e-6), None)
            yield src, a, b, crop


def _caption_groups(p: Project) -> list[list]:
    groups: dict[str, list] = {}
    for cue in sorted(p.cues, key=lambda c: c.start):
        if not cue.image:
            continue
        key = f"{cue.kind}:{cue.line}" if cue.kind == "speech" else cue.kind
        base = str(VIDEO_TRACKS.get(key, 5))
        k = 0
        while groups.get(f"{base}.{k}") and groups[f"{base}.{k}"][-1].end > cue.start + 1e-3:
            k += 1
        groups.setdefault(f"{base}.{k}", []).append(cue)
    return [groups[k] for k in sorted(groups, key=lambda s: (int(s.split(".")[0]), int(s.split(".")[1])))]


def _concat_list(cues, pkg: str, duration: float, blank_png: str, path: str) -> None:
    lines, t = ["ffconcat version 1.0"], 0.0

    def add(f, d):
        f = os.path.abspath(f).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{f}'")
        lines.append(f"duration {max(d, 0.001):.3f}")

    for c in cues:
        if c.start > t + 1e-3:
            add(blank_png, c.start - t)
        add(os.path.join(pkg, c.image), c.end - max(c.start, t))
        t = c.end
    if duration > t:
        add(blank_png, duration - t)
    lines.append(f"file '{os.path.abspath(blank_png).replace(chr(92), '/')}'")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _bed(p: Project, pkg: str, out: str) -> None:
    """배경음악(키프레임 볼륨) + 효과음을 한 파일로 (조각씩 써서 메모리를 아낀다)."""
    import wave

    n_total = int(p.duration * SR)
    bgm = decode(os.path.join(pkg, p.bgm), 2) if p.bgm else np.zeros((0, 2), np.float32)
    sfx = []
    for s in p.sfx:
        if s.file:
            data = decode(os.path.join(pkg, s.file), 1)
            sfx.append((int(s.time * SR), data))
    chunk = SR * 10
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        for c0 in range(0, n_total, chunk):
            c1 = min(n_total, c0 + chunk)
            buf = np.zeros((c1 - c0, 2), np.float32)
            if len(bgm):
                idx = np.arange(c0, c1) % len(bgm)
                buf += bgm[idx] * gain_at(p.bgm_keys, np.arange(c0, c1) / SR)[:, None]
            for at, data in sfx:
                a, b = max(c0, at), min(c1, at + len(data))
                if a < b:
                    buf[a - c0:b - c0] += data[a - at:b - at, None]
            w.writeframes((np.clip(buf, -1, 1) * 32767).astype("<i2").tobytes())


def render(p: Project, pkg: str, out: str) -> str:
    W, H = p.width, p.height
    fps = p.fps if 10 < p.fps < 121 else 30
    with tempfile.TemporaryDirectory() as tmp:
        args, filters, vlabels = [], [], []
        n = 0
        for src, a, b, crop in _pieces(p):
            k, px, py = crop_position(src, crop, W, H) if crop else base_position(src, W, H)
            args += ["-ss", f"{a - src.start:.3f}", "-t", f"{b - a:.3f}", "-i", src.path]
            filters.append(f"[{n}:v]{framing_filter(src, k, px, py, W, H)},fps={fps:.3f},format=yuv420p,"
                           f"trim=duration={b - a:.3f},setpts=PTS-STARTPTS[v{n}]")
            vlabels.append(f"[v{n}]")
            n += 1
        filters.append(f"{''.join(vlabels)}concat=n={len(vlabels)}:v=1:a=0[base]")
        last = "base"
        blank_png = blank(W, H, os.path.join(tmp, "blank.png"))
        for gi, cues in enumerate(_caption_groups(p)):
            lst = os.path.join(tmp, f"cap{gi}.txt")
            _concat_list(cues, pkg, p.duration, blank_png, lst)
            args += ["-f", "concat", "-safe", "0", "-i", lst]
            filters.append(f"[{n}:v]fps={fps:.3f},format=rgba[c{gi}]")
            filters.append(f"[{last}][c{gi}]overlay=0:0:eof_action=pass:format=auto[o{gi}]")
            last = f"o{gi}"
            n += 1
        # 소리: 원본들 + (배경음악·효과음)
        alabels = []
        for si, src in enumerate(p.sources):
            if src.channels:
                args += ["-i", src.path]
                filters.append(f"[{n}:a]aresample={SR},aformat=channel_layouts=stereo,apad,"
                               f"atrim=duration={src.duration:.3f}[a{si}]")
            else:
                args += ["-f", "lavfi", "-t", f"{src.duration:.3f}", "-i",
                         f"anullsrc=channel_layout=stereo:sample_rate={SR}"]
                filters.append(f"[{n}:a]anull[a{si}]")
            alabels.append(f"[a{si}]")
            n += 1
        filters.append(f"{''.join(alabels)}concat=n={len(alabels)}:v=0:a=1[src]")
        bed = os.path.join(tmp, "bed.wav")
        _bed(p, pkg, bed)
        args += ["-i", bed]
        lufs = rules()["bgm"]["target_lufs"]
        filters.append(f"[src][{n}:a]amix=inputs=2:normalize=0:duration=first,"
                       f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample={SR}[aout]")
        script = os.path.join(tmp, "graph.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(";\n".join(filters))
        cmd = (["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + args
               + media.filter_script_args(script)
               + ["-map", f"[{last}]", "-map", "[aout]", "-t", f"{p.duration:.3f}",
                  "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"] + media.COLOR_TAGS + [out])
        media.run_progress(p.duration, cmd)
    return out
