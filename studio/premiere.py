"""프리미어 프로가 여는 타임라인 파일 (Final Cut Pro XML, 프리미어: 파일 > 가져오기).

트랙 구성
  V1 원본 영상 (크롭 구간은 잘라서 '모션' 비율·위치 적용)
  V2 괄호 자막 / V3 말자막(한 줄·아래 줄) / V4 말자막 위 줄 / V5 펀치 자막·ㅋㅋㅋ / V6 상단 제목 박스
  A1·A2 원본 소리 / A3·A4 배경음악 (볼륨 키프레임) / A6 효과음 (가이드: 효과음 전용 트랙 하나)
  타임라인 마커: 사람이 확인할 곳 (크롭 위치값, 강조 후보, 자를 곳 제안, 구조 경고)
"""
from __future__ import annotations

import os
import sys
import urllib.parse
import xml.etree.ElementTree as ET

from .analyze import base_position, crop_position
from .config import rules
from .model import Project

VIDEO_TRACKS = {"bracket": 2, "speech:single": 3, "speech:lower": 3, "speech:upper": 4,
                "punch": 5, "laugh": 5, "sub": 5, "title": 6}


def rate_of(fps: float) -> tuple[int, bool]:
    for base in (24, 30, 60, 120):
        if abs(fps - base * 1000 / 1001) < 0.02:
            return base, True
    return max(1, round(fps)), False


class Timeline:
    def __init__(self, fps: float):
        self.timebase, self.ntsc = rate_of(fps)
        self.real = self.timebase * 1000 / 1001 if self.ntsc else float(self.timebase)
        self.file_ids: dict[str, str] = {}
        self.n_clip = 0

    def f(self, t: float) -> int:
        return int(round(t * self.real))

    def rate(self, parent):
        r = ET.SubElement(parent, "rate")
        ET.SubElement(r, "timebase").text = str(self.timebase)
        ET.SubElement(r, "ntsc").text = "TRUE" if self.ntsc else "FALSE"
        return r


def pathurl(path: str) -> str:
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p  # C:/... → /C:/...
    return "file://localhost" + urllib.parse.quote(p, safe="/:")


def _sub(parent, tag, text=None):
    e = ET.SubElement(parent, tag)
    if text is not None:
        e.text = str(text)
    return e


def _file(tl: Timeline, parent, path: str, *, dur_frames: int, width=0, height=0,
          channels=0, still=False):
    key = os.path.abspath(path)
    if key in tl.file_ids:
        ET.SubElement(parent, "file", id=tl.file_ids[key])
        return
    fid = f"file-{len(tl.file_ids) + 1}"
    tl.file_ids[key] = fid
    fe = ET.SubElement(parent, "file", id=fid)
    _sub(fe, "name", os.path.basename(path))
    _sub(fe, "pathurl", pathurl(path))
    tl.rate(fe)
    _sub(fe, "duration", dur_frames)
    media = _sub(fe, "media")
    if width:
        v = _sub(media, "video")
        sc = _sub(v, "samplecharacteristics")
        _sub(sc, "width", width)
        _sub(sc, "height", height)
        if still:
            _sub(v, "duration", dur_frames)
    if channels:
        a = _sub(media, "audio")
        sc = _sub(a, "samplecharacteristics")
        _sub(sc, "depth", 16)
        _sub(sc, "samplerate", 48000)
        _sub(a, "channelcount", channels)


def _clip(tl: Timeline, track, name: str, start: float, end: float, src_in: float, *, path: str,
          file_frames: int, width=0, height=0, channels=0, still=False, audio_index=0):
    tl.n_clip += 1
    c = ET.SubElement(track, "clipitem", id=f"clipitem-{tl.n_clip}")
    _sub(c, "name", name)
    _sub(c, "enabled", "TRUE")
    _sub(c, "duration", file_frames)
    tl.rate(c)
    a, b = tl.f(start), tl.f(end)
    i0 = tl.f(src_in)
    _sub(c, "start", a)
    _sub(c, "end", b)
    _sub(c, "in", i0)
    _sub(c, "out", i0 + (b - a))
    _file(tl, c, path, dur_frames=file_frames, width=width, height=height, channels=channels, still=still)
    if audio_index:
        st = _sub(c, "sourcetrack")
        _sub(st, "mediatype", "audio")
        _sub(st, "trackindex", audio_index)
    return c


def _motion(clip, scale_pct: float, cx: float, cy: float):
    filt = _sub(clip, "filter")
    eff = _sub(filt, "effect")
    _sub(eff, "name", "Basic Motion")
    _sub(eff, "effectid", "basic")
    _sub(eff, "effectcategory", "motion")
    _sub(eff, "effecttype", "motion")
    _sub(eff, "mediatype", "video")
    p = ET.SubElement(eff, "parameter", authoringApp="PremierePro")
    _sub(p, "parameterid", "scale")
    _sub(p, "name", "Scale")
    _sub(p, "valuemin", 0)
    _sub(p, "valuemax", 1000)
    _sub(p, "value", f"{scale_pct:.3f}")
    p = ET.SubElement(eff, "parameter", authoringApp="PremierePro")
    _sub(p, "parameterid", "center")
    _sub(p, "name", "Center")
    v = _sub(p, "value")
    _sub(v, "horiz", f"{cx:.6f}")
    _sub(v, "vert", f"{cy:.6f}")


def _levels(clip, tl: Timeline, keys: list[tuple[float, float]], clip_start: float, clip_end: float):
    filt = _sub(clip, "filter")
    eff = _sub(filt, "effect")
    _sub(eff, "name", "Audio Levels")
    _sub(eff, "effectid", "audiolevels")
    _sub(eff, "effectcategory", "audiolevels")
    _sub(eff, "effecttype", "audiolevels")
    _sub(eff, "mediatype", "audio")
    p = ET.SubElement(eff, "parameter", authoringApp="PremierePro")
    _sub(p, "parameterid", "level")
    _sub(p, "name", "Level")
    _sub(p, "valuemin", 0)
    _sub(p, "valuemax", 3.98109)
    first = keys[0][1] if keys else 0.0
    _sub(p, "value", f"{10 ** (first / 20):.5f}")
    for t, db in keys:
        if clip_start - 0.5 <= t <= clip_end + 0.5:
            k = _sub(p, "keyframe")
            _sub(k, "when", max(0, tl.f(t - clip_start)))
            _sub(k, "value", f"{10 ** (db / 20):.5f}")


def center_value(p: float, size: float, W: int) -> float:
    mode = rules().get("premiere", {}).get("center_mode", "fraction_of_frame")
    return (p - size / 2) / (W if mode == "fraction_of_width" else size)


def write(project: Project, pkg: str, out_path: str) -> str:
    tl = Timeline(project.fps)
    W, H = project.width, project.height
    root = ET.Element("xmeml", version="4")
    seq = ET.SubElement(root, "sequence", id="sequence-1")
    _sub(seq, "name", project.name or "편집")
    _sub(seq, "duration", tl.f(project.duration))
    tl.rate(seq)
    media = _sub(seq, "media")
    video = _sub(media, "video")
    fmt = _sub(video, "format")
    sc = _sub(fmt, "samplecharacteristics")
    tl.rate(sc)
    _sub(sc, "width", W)
    _sub(sc, "height", H)
    _sub(sc, "pixelaspectratio", "square")
    _sub(sc, "fielddominance", "none")

    tracks = {i: _sub(video, "track") for i in range(1, 7)}
    extra: list = []

    # V1 원본 (크롭 구간마다 잘라서 모션 적용)
    for si, src in enumerate(project.sources):
        s0, s1 = src.start, src.start + src.duration
        file_frames = tl.f(src.duration)
        points = {s0, s1}
        crops = [c for c in project.crops if c.source_index == si]
        for c in crops:
            points |= {max(s0, c.start), min(s1, c.end)}
        pts = sorted(points)
        for a, b in zip(pts, pts[1:]):
            if b - a < 0.5 / tl.real:
                continue
            crop = next((c for c in crops if c.start <= a + 1e-6 and b <= c.end + 1e-6), None)
            k, px, py = crop_position(src, crop, W, H) if crop else base_position(src, W, H)
            clip = _clip(tl, tracks[1], os.path.basename(src.path), a, b, a - src.start, path=src.path,
                         file_frames=file_frames, width=src.width, height=src.height,
                         channels=src.channels)
            _motion(clip, k * 100, center_value(px, W, W), center_value(py, H, W))

    # V2~V6 자막 그림
    ends: dict[int, float] = {}
    for cue in sorted(project.cues, key=lambda c: c.start):
        if not cue.image:
            continue
        key = f"{cue.kind}:{cue.line}" if cue.kind == "speech" else cue.kind
        ti = VIDEO_TRACKS.get(key, 5)
        track = tracks[ti]
        if ends.get(ti, -1) > cue.start + 1e-3:  # 겹치면 위에 새 트랙
            for j, (t_el, t_end) in enumerate(extra):
                if t_end <= cue.start + 1e-3:
                    track, ti = t_el, 100 + j
                    break
            else:
                t_el = _sub(video, "track")
                extra.append((t_el, 0.0))
                track, ti = t_el, 100 + len(extra) - 1
        path = os.path.join(pkg, cue.image)
        n = tl.f(cue.end - cue.start)
        _clip(tl, track, cue.text[:30], cue.start, cue.end, 0.0, path=path, file_frames=max(n, 1),
              width=W, height=H, still=True)
        ends[ti] = cue.end
        if ti >= 100:
            extra[ti - 100] = (track, cue.end)

    # 소리
    audio = _sub(media, "audio")
    _sub(audio, "numOutputChannels", 2)
    af = _sub(audio, "format")
    asc = _sub(af, "samplecharacteristics")
    _sub(asc, "depth", 16)
    _sub(asc, "samplerate", 48000)
    atracks = {i: _sub(audio, "track") for i in range(1, 7)}
    for src in project.sources:
        if not src.channels:
            continue
        for ch in range(1, min(src.channels, 2) + 1):
            _clip(tl, atracks[ch], os.path.basename(src.path), src.start, src.start + src.duration, 0.0,
                  path=src.path, file_frames=tl.f(src.duration), width=src.width, height=src.height,
                  channels=src.channels, audio_index=ch)
    from shortform import media as m
    for sg in project.bgm_segments:  # 상황별 배경음악 구간 (구간마다 다른 곡)
        bgm_path = os.path.join(pkg, sg["file"])
        blen = m.duration(bgm_path)
        if blen <= 0.3:
            continue
        t, e = sg["start"], min(project.duration, sg["end"], sg["start"] + blen)
        for ch in (1, 2):
            clip = _clip(tl, atracks[2 + ch], os.path.basename(bgm_path), t, e, 0.0, path=bgm_path,
                         file_frames=tl.f(blen), channels=2, audio_index=ch)
            _levels(clip, tl, [tuple(k) for k in sg.get("keys", [])], t, e)
    sfx_track = atracks[rules()["sfx"]["track"]] if rules()["sfx"]["track"] in atracks else atracks[6]
    last_end = -1.0
    for s in sorted(project.sfx, key=lambda s: s.time):
        if not s.file:
            continue
        start = max(s.time, last_end + 1 / tl.real)
        end = min(project.duration, start + s.length)
        if end - start < 0.05:
            continue
        _clip(tl, sfx_track, f"{s.kind} {os.path.basename(s.file)}", start, end, 0.0,
              path=os.path.join(pkg, s.file), file_frames=tl.f(s.length) + 1, channels=1, audio_index=1)
        last_end = end

    # 시작 타임코드
    tc = _sub(seq, "timecode")
    tl.rate(tc)
    _sub(tc, "string", "00:00:00:00")
    _sub(tc, "frame", 0)
    _sub(tc, "displayformat", "NDF")

    for mk in sorted(project.markers, key=lambda m: m.time):
        me = _sub(seq, "marker")
        _sub(me, "comment", mk.comment)
        _sub(me, "name", mk.name)
        _sub(me, "in", tl.f(mk.time))
        _sub(me, "out", -1)

    ET.indent(root, space=" ")
    xml = ET.tostring(root, encoding="unicode")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + xml)
    return out_path


def motion_text(k: float, px: float, py: float) -> str:
    """프리미어 효과 컨트롤 > 모션에 그대로 넣는 값."""
    return f"위치 {px:.1f}, {py:.1f} / 비율 {k * 100:.1f}"


if sys.version_info < (3, 9):  # ET.indent
    raise RuntimeError("파이썬 3.9 이상이 필요해요")
