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


def _caption_track(p: Project, pkg: str, out_w: int, out_h: int, tmp: str) -> str:
    """보이는 자막들을 시간 구간마다 한 장으로 합친 그림 목록(ffconcat). 겹치기 한 번이면 끝나서 빠르다."""
    from PIL import Image

    cues = [c for c in p.cues if c.image and c.end > c.start]
    order = {k: i for i, k in enumerate(sorted({VIDEO_TRACKS.get(f"{c.kind}:{c.line}" if c.kind == "speech" else c.kind, 5)
                                                  for c in cues}))}

    def layer(c):
        return order.get(VIDEO_TRACKS.get(f"{c.kind}:{c.line}" if c.kind == "speech" else c.kind, 5), 0)

    points = sorted({0.0, p.duration} | {c.start for c in cues} | {c.end for c in cues})
    blank_png = blank(out_w, out_h, os.path.join(tmp, "blank.png"))
    cache: dict[tuple, str] = {(): blank_png}
    lines = ["ffconcat version 1.0"]

    def add(f, d):
        lines.append("file '" + os.path.abspath(f).replace("\\", "/").replace("'", "'\\''") + "'")
        lines.append(f"duration {d:.3f}")

    for a, b in zip(points, points[1:]):
        if b - a < 0.001:
            continue
        mid = (a + b) / 2
        active = tuple(sorted((c.image for c in cues if c.start <= mid < c.end),
                              key=lambda im: next(layer(c) for c in cues if c.image == im)))
        if active not in cache:
            img = Image.new("RGBA", (p.width, p.height), (0, 0, 0, 0))
            for im in active:
                with Image.open(os.path.join(pkg, im)) as one:
                    img.alpha_composite(one.convert("RGBA"))
            if (out_w, out_h) != (p.width, p.height):
                img = img.resize((out_w, out_h), Image.LANCZOS)
            path = os.path.join(tmp, f"cap_{len(cache):05}.png")
            img.save(path, compress_level=1)
            cache[active] = path
        add(cache[active], b - a)
    lines.append("file '" + os.path.abspath(blank_png).replace("\\", "/") + "'")
    lst = os.path.join(tmp, "captions.txt")
    with open(lst, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return lst


def _bed(p: Project, pkg: str, out: str) -> None:
    """배경음악(키프레임 볼륨) + 효과음을 한 파일로 (조각씩 써서 메모리를 아낀다)."""
    import wave

    n_total = int(p.duration * SR)
    segs = []
    for sg in p.bgm_segments:
        data = decode(os.path.join(pkg, sg["file"]), 2)
        if len(data):
            segs.append((int(sg["start"] * SR), int(sg["end"] * SR), data, [tuple(k) for k in sg.get("keys", [])]))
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
            for s0, s1, data, keys in segs:
                a, b = max(c0, s0), min(c1, s1, s0 + len(data))
                if a < b:
                    buf[a - c0:b - c0] += data[a - s0:b - s0] * gain_at(keys, np.arange(a, b) / SR)[:, None]
            for at, data in sfx:
                a, b = max(c0, at), min(c1, at + len(data))
                if a < b:
                    buf[a - c0:b - c0] += data[a - at:b - at, None]
            w.writeframes((np.clip(buf, -1, 1) * 32767).astype("<i2").tobytes())


def render(p: Project, pkg: str, out: str) -> str:
    W, H = p.width, p.height
    fps = p.fps if 10 < p.fps < 121 else 30
    # 10분이 넘는 영상은 미리보기를 720p로 (확인용이라 충분하고 몇 배 빠름)
    k_out = min(1.0, 720 / min(W, H)) if p.duration > 600 else 1.0
    oW, oH = int(round(W * k_out / 2) * 2), int(round(H * k_out / 2) * 2)
    with tempfile.TemporaryDirectory() as tmp:
        args, filters, vlabels = [], [], []
        n = 0
        for src, a, b, crop in _pieces(p):
            k, px, py = crop_position(src, crop, W, H) if crop else base_position(src, W, H)
            # 조각마다 프레임 수를 타임라인 눈금에 딱 맞춘다 (조각이 많아도 소리와 화면이 밀리지 않게)
            frames = round(b * fps) - round(a * fps)
            if frames <= 0:
                continue
            args += ["-ss", f"{a - src.start:.3f}", "-t", f"{b - a + 0.5:.3f}", "-i", src.path]
            filters.append(f"[{n}:v]{framing_filter(src, k, px, py, W, H)},scale={oW}:{oH},fps={fps:.5f},"
                           f"format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS[v{n}]")
            vlabels.append(f"[v{n}]")
            n += 1
        filters.append(f"{''.join(vlabels)}concat=n={len(vlabels)}:v=1:a=0[base]")
        lst = _caption_track(p, pkg, oW, oH, tmp)
        args += ["-f", "concat", "-safe", "0", "-i", lst]
        filters.append(f"[{n}:v]fps={fps:.5f},format=rgba[cap]")
        filters.append("[base][cap]overlay=0:0:eof_action=pass:format=auto[out]")
        last = "out"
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
                  "-c:v", "libx264", "-preset", "veryfast" if k_out == 1.0 else "superfast", "-crf", "21", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"] + media.COLOR_TAGS + [out])
        media.run_progress(p.duration, cmd)
    return out
