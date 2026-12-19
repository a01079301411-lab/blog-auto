"""자막·제목 박스를 투명 PNG로 그린다 (프리미어 타임라인에 그대로 올라간다).

글꼴 크기는 진짜 글꼴 크기로 키운다(확대 변환 금지). 커진 자막이 화면 밖으로 잘리지 않게 맞춘다.
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

from .captions import font_path
from .config import rules
from .model import Cue


def _font(size: int):
    path = font_path()
    try:
        return ImageFont.truetype(path, size) if path else ImageFont.load_default()
    except OSError:
        return ImageFont.load_default()


def _rgb(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _fit_size(text: str, size: int, max_w: float, stroke: int) -> int:
    while size > 20:
        f = _font(size)
        if f.getlength(text) + stroke * 2 <= max_w:
            return size
        size -= 2
    return size


def speech_geometry(cue: Cue, fmt: str) -> tuple[int, int, int]:
    """(글꼴 크기, 가운데 y, 외곽선 두께)"""
    r = rules()
    sc = r["speech_caption"][fmt]
    size, y, gap, stroke = sc["size"], sc["y"], sc["upper_gap"], sc["stroke"]
    if cue.kind == "bracket":
        size = round(size * r["bracket_caption"]["scale"])
    if cue.emphasis:
        size = min(r["emphasis"]["short_size" if fmt == "short" else "long_size"], r["emphasis"]["max_size"])
    if cue.line == "upper":
        y -= gap
    elif cue.line == "top":
        y -= gap * 2
    if cue.emphasis and cue.line in ("single", "lower"):
        y -= (size - sc["size"]) // 2  # 커진 만큼 위로 (아래가 잘리지 않게)
    return size, y, stroke


def render(cue: Cue, W: int, H: int, fmt: str, path: str) -> str:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = rules()
    if cue.kind == "title":
        _title(d, cue, W, H)
    elif cue.kind == "laugh":
        size = _fit_size(cue.text, round(W * 0.2), W * 0.95, 12)
        f = _font(size)
        for k in range(3):
            d.text((W / 2, H * (0.3 + 0.2 * k)), cue.text, font=f, anchor="mm",
                   fill=_rgb(cue.color), stroke_width=12, stroke_fill=(0, 0, 0, 255))
    elif cue.kind == "punch":
        pc = r["punch_caption"]
        size = _fit_size(cue.text, pc["size_short" if fmt == "short" else "size_long"], W * 0.92, 10)
        y = pc["y_short" if fmt == "short" else "y_long"]
        d.text((W / 2, y), cue.text, font=_font(size), anchor="mm", fill=_rgb(cue.color),
               stroke_width=10, stroke_fill=(0, 0, 0, 255))
    else:
        size, y, stroke = speech_geometry(cue, fmt)
        size = _fit_size(cue.text, size, W * 0.94, stroke)
        f = _font(size)
        top_pad = size // 2 + stroke
        y = max(top_pad, min(H - top_pad, y))
        d.text((W / 2, y), cue.text, font=f, anchor="mm", fill=_rgb(cue.color),
               stroke_width=stroke, stroke_fill=_rgb(r["speech_caption"]["stroke_color"]))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, optimize=True)
    return path


def _title(d: ImageDraw.ImageDraw, cue: Cue, W: int, H: int) -> None:
    tb = rules()["title_box"]
    line1, _, line2 = cue.text.partition(" / ")
    lines = [(line1.strip(), tb["line1_color"]), (line2.strip(), tb["line2_color"])]
    lines = [(t, c) for t, c in lines if t]
    size = min(_fit_size(t, tb["size"], W * 0.84, 0) for t, _ in lines)
    f = _font(size)
    line_h = round(size * 1.3)
    box_h = line_h * len(lines) + round(size * 0.6)
    box_w = max(f.getlength(t) for t, _ in lines) + size * 1.2
    cy = tb["y"]
    x0, y0 = (W - box_w) / 2, cy - box_h / 2
    alpha = round(255 * tb["box_opacity"])
    d.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=round(size * 0.25),
                        fill=_rgb(tb["box_color"], alpha))
    y = y0 + round(size * 0.3) + line_h / 2
    for t, c in lines:
        d.text((W / 2, y), t, font=f, anchor="mm", fill=_rgb(c))
        y += line_h


def blank(W: int, H: int, path: str) -> str:
    if not os.path.exists(path):
        Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(path)
    return path
