"""편집 패키지의 데이터 구조. 모든 시간은 타임라인 기준 초."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields


def json_default(o):
    """numpy 숫자 등 JSON이 모르는 값을 보통 숫자·목록으로 (저장 실패 방지)."""
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


@dataclass
class Word:
    start: float
    end: float
    text: str
    db: float = -60.0  # 이 단어 구간의 소리 크기 (dBFS)


@dataclass
class Phrase:
    """AI(또는 규칙)가 나눈 자막 한 덩어리. 단어 번호로 실제 말한 시간을 찾는다."""
    text: str
    w0: int
    w1: int
    shout: bool = False


@dataclass
class Utterance:
    speaker: str
    creator: bool
    phrases: list[Phrase]
    label: str = ""  # 화면 밖·목소리만 나오는 사람: "알바생)" 이름표


@dataclass
class Cue:
    start: float
    end: float
    text: str
    kind: str = "speech"     # speech / bracket / sub(보조) / punch / laugh / title
    speaker: str = ""
    creator: bool = True
    emphasis: bool = False   # 소리 지름·화냄: 빨간색 + 크게
    line: str = "single"     # single / lower / upper / top (괄호 자막이 두 줄 위에 얹힐 때)
    speech_end: float = 0.0  # 실제 말이 끝난 시각 (두 줄 판단·검수용)
    note: str = ""
    image: str = ""          # 만들어진 PNG (패키지 폴더 기준 경로)

    @property
    def color(self) -> str:
        from .config import rules
        r = rules()
        if self.kind == "speech":
            if self.emphasis:
                return r["emphasis"]["color"]
            sc = r["speech_caption"]
            return sc["creator_color"] if self.creator else sc["other_color"]
        if self.kind == "bracket":
            return r["bracket_caption"]["color"]
        if self.kind == "sub":
            return r["sub_caption"]["color"]
        if self.kind in ("punch", "laugh"):
            return r["punch_caption"]["color"]
        return "#FFFFFF"


@dataclass
class Crop:
    start: float
    end: float
    scale: float        # 1.0 = 확대 없음
    cx: float           # 확대 중심 (출력 화면 픽셀)
    cy: float
    target: str = ""
    reason: str = ""
    source_index: int = 0


@dataclass
class Sfx:
    time: float
    kind: str
    anchor: str = ""
    reason: str = ""
    file: str = ""        # 패키지 안 효과음 파일 (앞 무음 잘라내고 볼륨 맞춘 것)
    length: float = 0.0


@dataclass
class Marker:
    time: float
    name: str
    comment: str = ""


@dataclass
class Source:
    path: str
    start: float          # 타임라인에서 시작하는 시각
    duration: float
    width: int
    height: int
    fps: float
    channels: int = 2
    base_scale: float = 1.0   # 출력 화면을 채우는 배율 (원본 픽셀 기준)
    base_cx: float = 0.5      # 세로로 자를 때 화면 가운데로 올 원본 x 비율
    base_cy: float = 0.5


@dataclass
class Project:
    fmt: str                       # short / long
    width: int
    height: int
    fps: float
    duration: float
    sources: list[Source]
    cast: list[dict] = field(default_factory=list)
    context: str = ""
    cues: list[Cue] = field(default_factory=list)
    crops: list[Crop] = field(default_factory=list)
    sfx: list[Sfx] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    bgm: str = ""
    bgm_keys: list[tuple[float, float]] = field(default_factory=list)  # (시각, dB) — 예전 형식(전체 한 곡)
    # 배경음악 구간 [{start, end, mood, file, name, reason, keys: [(시각, dB)]}]
    bgm_segments: list[dict] = field(default_factory=list)
    cuts: list[float] = field(default_factory=list)
    structure: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    checks: list[dict] = field(default_factory=list)
    font: str = ""
    name: str = ""

    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=1, default=json_default)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)

        def build(kind, items):
            names = {f.name for f in fields(kind)}
            return [kind(**{k: v for k, v in it.items() if k in names}) for it in items]

        d["sources"] = build(Source, d["sources"])
        d["cues"] = build(Cue, d.get("cues", []))
        d["crops"] = build(Crop, d.get("crops", []))
        d["sfx"] = build(Sfx, d.get("sfx", []))
        d["markers"] = build(Marker, d.get("markers", []))
        d["bgm_keys"] = [tuple(k) for k in d.get("bgm_keys", [])]
        if d.get("bgm") and not d.get("bgm_segments"):  # 예전 패키지(전체 한 곡)
            d["bgm_segments"] = [{"start": 0.0, "end": d["duration"], "mood": "", "file": d["bgm"],
                                  "name": os.path.basename(d["bgm"]), "reason": "", "keys": d["bgm_keys"]}]
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def creator_of(self, speaker: str) -> bool:
        for c in self.cast:
            if c["name"] == speaker:
                return bool(c["creator"])
        # 출연자 목록에 없는 사람: 화자1·주인공 같은 기본 이름만 크리에이터로 본다
        return speaker in ("", "화자1", "주인공", "크리에이터")

    def source_at(self, t: float) -> tuple[int, Source]:
        for i, s in enumerate(self.sources):
            if s.start <= t < s.start + s.duration:
                return i, s
        return len(self.sources) - 1, self.sources[-1]
