"""자막·제목 박스를 투명 PNG로 그린다 (프리미어 타임라인에 그대로 올라간다).

채주부 가이드(에센셜 그래픽 설정)를 그대로 옮겼다.
- 말자막·괄호·두 줄: KoPubWorld바탕체 Medium 53, 흰색(다른 사람 노랑), 바깥 선 검정 2.5
- 그림자: 검정, 불투명도 86%, 각도 135°, 거리 3, 크기 3, 흐림 30
- 텍스트 위치 960,966 고정 (1920×1080, 글자 밑선 기준) — 두 줄이면 윗줄이 75 위
- 큰 상황 자막(펀치): 본고딕 Medium 80 / 보조 자막: KoPub 바탕체 40
선 굵기 2.5 같은 소수 값을 살리려고 2배로 그린 뒤 줄인다.
글꼴 크기는 진짜 글꼴 크기로 키운다(확대 변환 금지). 커진 자막이 화면 밖으로 잘리지 않게 맞춘다.
"""
from __future__ import annotations

import functools
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .captions import font_path
from .config import rules
from .model import Cue

SS = 2  # 2배로 그려서 줄이기 (소수 선 굵기·부드러운 가장자리)


_LOCAL = __import__("threading").local()  # 글꼴은 스레드마다 따로 (여러 장을 동시에 그릴 때 안전)


def _font(size: int, style: str = "speech_caption"):
    cache = getattr(_LOCAL, "fonts", None)
    if cache is None:
        cache = _LOCAL.fonts = {}
    key = (size, style)
    if key not in cache:
        path = font_path(style)
        try:
            cache[key] = ImageFont.truetype(path, size) if path else ImageFont.load_default()
        except OSError:
            cache[key] = ImageFont.load_default()
    return cache[key]


def _rgb(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _scale(W: int, H: int, fmt: str) -> float:
    """가이드 숫자는 1920×1080(롱폼)·1080×1920(쇼츠) 기준. 화면 크기가 다르면 비례."""
    return H / 1080 if fmt != "short" else W / 1080


def _fit_size(text: str, size: int, max_w: float, stroke: float, style: str = "speech_caption") -> int:
    while size > 16:
        if _font(size, style).getlength(text) + stroke * 2 <= max_w:
            return size
        size -= 1
    return size


def speech_geometry(cue: Cue, fmt: str, k: float = 1.0) -> tuple[int, int, float]:
    """(글꼴 크기, 글자 밑선 y, 외곽선 두께)"""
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
    if cue.emphasis and cue.line == "upper":
        y -= (size - sc["size"])  # 커진 윗줄이 아랫줄과 겹치지 않게
    return round(size * k), round(y * k), stroke * k


def _put(dst: Image.Image, src: Image.Image, x: int, y: int) -> None:
    """src를 dst의 (x, y)에 겹친다. 화면 밖으로 나간 부분은 잘라낸다."""
    cx, cy = max(0, -x), max(0, -y)
    if cx or cy:
        src = src.crop((cx, cy, src.width, src.height))
    dst.alpha_composite(src, (x + cx, y + cy))


def styled_text(img: Image.Image, text: str, x: float, y: float, size: int, color: str,
                stroke: float, style: str = "speech_caption", anchor: str = "ms",
                shadow: dict | None = None, k: float = 1.0) -> None:
    """가이드 모양의 글자 한 줄(채움 + 바깥 선 + 그림자)을 img 위 (x, y)에 그린다."""
    sc = rules()["speech_caption"]
    shadow = sc.get("shadow") if shadow is None else shadow
    f = _font(size * SS, style)
    sw = max(0, round(stroke * SS))
    l, t, r_, b = f.getbbox(text, anchor=anchor, stroke_width=sw)
    pad = sw + SS * 4
    if shadow:
        pad += round((shadow["distance"] + shadow["size"]) * k * SS + shadow["blur"] * 0.15 * k * SS * 3)
    w, h = r_ - l + pad * 2, b - t + pad * 2
    ox, oy = pad - l, pad - t  # 기준점이 놓일 자리 (작은 그림 안)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.text((ox, oy), text, font=f, anchor=anchor, fill=_rgb(color),
           stroke_width=sw, stroke_fill=_rgb(sc.get("stroke_color", "#000000")))
    if shadow and shadow.get("opacity", 0) > 0:
        alpha = layer.getchannel("A")
        spread = round(shadow["size"] * k * SS)
        if spread > 0:
            alpha = alpha.filter(ImageFilter.MaxFilter(spread * 2 + 1))
        blur = shadow["blur"] * 0.15 * k * SS
        if blur > 0:
            alpha = alpha.filter(ImageFilter.GaussianBlur(blur))
        alpha = alpha.point(lambda v: round(v * shadow["opacity"]))
        ang = math.radians(shadow["angle"] - 90)  # 135° = 오른쪽 아래
        dx = round(math.cos(ang) * shadow["distance"] * k * SS)
        dy = round(math.sin(ang) * shadow["distance"] * k * SS)
        sh = Image.new("RGBA", (w, h), _rgb(shadow["color"], 0))
        sh.putalpha(alpha)
        base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        _put(base, sh, dx, dy)
        base.alpha_composite(layer)
        layer = base
    small = layer.resize((max(1, round(w / SS)), max(1, round(h / SS))), Image.LANCZOS)
    _put(img, small, round(x - ox / SS), round(y - oy / SS))


def render(cue: Cue, W: int, H: int, fmt: str, path: str) -> str:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    r = rules()
    k = _scale(W, H, fmt)
    if cue.kind == "title":
        _title(img, cue, W, H, k)
    elif cue.kind == "laugh":
        size = _fit_size(cue.text, round(W * 0.2), W * 0.95, 6 * k, "laugh_fill")
        for i in range(3):
            styled_text(img, cue.text, W / 2, H * (0.3 + 0.2 * i), size, cue.color, 6 * k,
                        "laugh_fill", anchor="mm", k=k)
    elif cue.kind == "punch":
        pc = r["punch_caption"]
        short = fmt == "short"
        stroke = pc.get("stroke_short" if short else "stroke_long", 2.5) * k
        size = _fit_size(cue.text, round(pc["size_short" if short else "size_long"] * k), W * 0.92, stroke,
                         "punch_caption")
        y = pc["y_short" if short else "y_long"] * k
        styled_text(img, cue.text, W / 2, y, size, cue.color, stroke, "punch_caption", anchor="mm", k=k)
    elif cue.kind == "sub":
        sb = r["sub_caption"]
        short = fmt == "short"
        stroke = r["speech_caption"][fmt]["stroke"] * k
        size = _fit_size(cue.text, round(sb["size_short" if short else "size_long"] * k), W * 0.9, stroke)
        styled_text(img, cue.text, W / 2, sb["y_short" if short else "y_long"] * k, size, cue.color, stroke, k=k)
    else:
        size, y, stroke = speech_geometry(cue, fmt, k)
        size = _fit_size(cue.text, size, W * 0.94, stroke)
        y = max(size + stroke, min(H - size // 3 - stroke, y))  # 밑선 기준: 위·아래 잘림 방지
        styled_text(img, cue.text, W / 2, y, size, cue.color, stroke, k=k)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, compress_level=3)  # optimize는 몇 배 느리고 크기 차이는 작다
    return path


def _title(img: Image.Image, cue: Cue, W: int, H: int, k: float) -> None:
    tb = rules()["title_box"]
    d = ImageDraw.Draw(img)
    line1, _, line2 = cue.text.partition(" / ")
    lines = [(line1.strip(), tb["line1_color"]), (line2.strip(), tb["line2_color"])]
    lines = [(t, c) for t, c in lines if t]
    size = min(_fit_size(t, round(tb["size"] * k), W * 0.84, 0, "title_box") for t, _ in lines)
    f = _font(size, "title_box")
    line_h = round(size * 1.3)
    box_h = line_h * len(lines) + round(size * 0.6)
    box_w = max(f.getlength(t) for t, _ in lines) + size * 1.2
    cy = tb["y"] * k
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
