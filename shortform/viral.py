"""바이럴 학습: 잘된 릴스·쇼츠를 하나하나 뜯어서 공식을 배우고, 영상을 만들 때 쓴다.

1) 링크(인스타 릴스·유튜브 쇼츠·틱톡)는 yt-dlp로 내려받고, 파일은 그대로 쓴다.
2) 영상마다: 장면 전환 시각(컷 수·컷 길이), 소리 크기, 말(음성 인식), 첫 3초를 촘촘히 +
   전체를 고르게 뽑은 장면 사진, 좋아요·댓글·설명글 → Claude가 '해부 노트'를 쓴다
   (훅, 구성과 타이밍, 글자·자막, 편집 기술, 소리, 왜 터졌는지, 우리 채널에 쓰는 법).
3) 모든 해부 노트를 모아 '바이럴 공식'(playbook)을 만든다.
4) 숏폼을 만들 때 기획자·작가·PD가 이 공식을 함께 본다.

저장: viral_library/ (library.json, playbook.json, 바이럴_학습노트.txt, videos/)
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time

from .highlights import MODEL

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB_DIR = os.path.join(ROOT, "viral_library")
LIBRARY = os.path.join(LIB_DIR, "library.json")
PLAYBOOK = os.path.join(LIB_DIR, "playbook.json")
NOTES = os.path.join(LIB_DIR, "바이럴_학습노트.txt")
LINKS = os.path.join(LIB_DIR, "학습할_링크.txt")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi")


def _say(text: str) -> None:
    print(text, flush=True)


def _load(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def library() -> dict:
    """배운 영상들: 기본으로 넣어 둔 것 + 이 컴퓨터에서 배운 것 (같은 영상이면 새로 배운 것)."""
    seed = _load(os.path.join(LIB_DIR, "seed_library.json"), {})
    mine = _load(LIBRARY, {})
    return {**seed, **{k: v for k, v in mine.items() if v.get("hook_0_3s") or k not in seed}}


def video_id(source: str) -> str:
    m = re.search(r"instagram\.com/(?:reel|reels|p)/([A-Za-z0-9_-]+)", source)
    if m:
        return "ig_" + m.group(1)
    m = re.search(r"(?:youtube\.com/shorts/|youtu\.be/|[?&]v=)([A-Za-z0-9_-]{6,})", source)
    if m:
        return "yt_" + m.group(1)
    m = re.search(r"tiktok\.com/.*/video/(\d+)", source)
    if m:
        return "tt_" + m.group(1)
    base = os.path.splitext(os.path.basename(source))[0]
    return "file_" + re.sub(r"[^\w가-힣-]", "_", base)[:60]


def clean_links(text: str) -> list[str]:
    """붙여 넣은 글에서 링크·파일 경로를 뽑는다. 같은 영상(추적 꼬리표만 다른 링크)은 하나로."""
    out, seen = [], set()
    for raw in re.split(r"[\s,]+", text or ""):
        s = raw.strip().strip('"\'')
        if not s:
            continue
        if not (s.startswith("http") or os.path.isfile(s)):
            continue
        key = video_id(s)
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


# ---------------------------------------------------------------- 내려받기

def download(url: str, folder: str) -> tuple[str | None, dict]:
    """yt-dlp로 영상과 정보(좋아요·댓글·설명글)를 받는다. 막히면 브라우저 로그인 정보로 한 번 더."""
    try:
        import yt_dlp
    except ImportError:
        _say("  (yt-dlp가 없어요. 'pip install yt-dlp' 후 다시 해 주세요)")
        return None, {}
    os.makedirs(folder, exist_ok=True)
    vid = video_id(url)
    base = {"outtmpl": os.path.join(folder, vid + ".%(ext)s"), "quiet": True,
            "no_warnings": True, "format": "mp4/bestvideo*+bestaudio/best",
            "merge_output_format": "mp4", "retries": 3}
    tries = [base] + [{**base, "cookiesfrombrowser": (b,)} for b in ("chrome", "edge", "whale", "firefox")]
    last = ""
    for opts in tries:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            path = next((os.path.join(folder, f) for f in os.listdir(folder)
                         if f.startswith(vid + ".") and f.endswith(VIDEO_EXT)), None)
            meta = {k: info.get(k) for k in ("uploader", "channel", "title", "description",
                                             "like_count", "comment_count", "view_count",
                                             "repost_count", "duration", "upload_date")}
            return path, meta
        except Exception as e:  # 로그인 필요·횟수 제한 등: 다음 방법으로
            last = str(e)[:160]
            time.sleep(3)
    _say(f"  (내려받기 실패: {last})\n  → 인스타 앱에서 영상을 저장하거나 화면 녹화한 파일을 넣어 주세요.")
    return None, {}


# ---------------------------------------------------------------- 영상 측정

def measure(path: str) -> dict:
    """컷(장면 전환), 길이, 소리 크기, 무음 비율."""
    from . import media

    out = {"duration": round(media.duration(path), 2)}
    try:
        w, h = media.display_size(path)
        out["size"] = f"{w}x{h}"
    except Exception:
        pass
    text = _stderr(["ffmpeg", "-hide_banner", "-i", path, "-vf", "select='gt(scene,0.3)',showinfo",
                    "-an", "-f", "null", "-"])
    cuts = [round(float(x), 2) for x in re.findall(r"pts_time:([0-9.]+)", text)]
    out["cuts"] = cuts
    d = out["duration"] or 1
    out["shots"] = len(cuts) + 1
    out["avg_shot_sec"] = round(d / (len(cuts) + 1), 2)
    out["first_cut_sec"] = cuts[0] if cuts else None
    loud = _stderr(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af", "ebur128", "-f", "null", "-"])
    m = re.findall(r"I:\s+(-?[0-9.]+) LUFS", loud)
    out["loudness_lufs"] = float(m[-1]) if m else None
    sil = _stderr(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af",
                   "silencedetect=n=-40dB:d=0.5", "-f", "null", "-"])
    quiet = sum(float(x) for x in re.findall(r"silence_duration: ([0-9.]+)", sil))
    out["silent_ratio"] = round(min(quiet / d, 1.0), 2)
    return out


def _stderr(cmd: list[str]) -> str:
    import subprocess

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=600)
        return r.stderr or ""
    except Exception:
        return ""


def frames(path: str, duration: float, cuts: list[float]) -> list[tuple[float, str]]:
    """첫 3초는 0.5초마다, 그 뒤는 장면 전환마다 + 고르게. 최대 24장."""
    from . import media
    from .references import _jpeg

    times = [0.1, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    times += [c + 0.15 for c in cuts if c > 3]
    step = max(1.0, (duration - 3) / 12)
    t = 3.0 + step
    while t < duration - 0.2:
        times.append(t)
        t += step
    times.append(max(duration - 0.4, 0))
    times = sorted({round(x, 1) for x in times if 0 <= x < duration})
    if len(times) > 24:  # 첫 3초는 다 두고 나머지를 고르게 줄인다
        head = [x for x in times if x <= 3.0]
        rest = [x for x in times if x > 3.0]
        k = 24 - len(head)
        rest = [rest[round(i * (len(rest) - 1) / max(k - 1, 1))] for i in range(k)]
        times = head + sorted(set(rest))
    shots = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, t in enumerate(times):
            out = os.path.join(tmp, f"{i}.jpg")
            try:
                media.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}",
                           "-i", path, "-frames:v", "1", "-vf", "scale=-2:640", out])
                with open(out, "rb") as f:
                    img = _jpeg(f.read(), 640)
                if img:
                    shots.append((t, img))
            except (RuntimeError, OSError):
                continue
    return shots


def speech(path: str) -> str:
    """말이 있으면 시간과 함께 받아 적는다 (언어 자동)."""
    try:
        from .transcribe import transcribe
        cache = os.path.splitext(path)[0] + ".transcript.json"
        tr = transcribe(path, model="small", language=None, cache=cache)
        return "\n".join(f"{s.start:.1f}-{s.end:.1f}s {s.text}" for s in tr.sentences)
    except Exception as e:
        _say(f"  (음성 인식 건너뜀: {type(e).__name__})")
        return ""


# ---------------------------------------------------------------- 해부 (Claude)

BREAKDOWN = """\
You are a top short-form video strategist and editor. Take apart one viral video completely,
second by second, so a Korean creator can reproduce WHY it worked (never copy its content).
You get: frames with timestamps (every 0.5s in the first 3 seconds, then at every cut and
evenly through the video), measured cut times, loudness, the speech transcript, the caption
and engagement numbers. Be concrete and measurable (seconds, sizes, positions, counts).
Ratios matter: saves or shares close to likes mean people keep or send it (utility, template,
"send this to a friend"); many comments mean debate, question or identity.

The creator runs: (1) a moving company in Daegu (대구토탈홈서비스 로젠이사), (2) a family
channel '여친 있는 유부남' (three daughters = 여친, wife = 본처), (3) CrossFit / workout clips.
In apply_ideas give 3 concrete ideas, one for each, using this video's mechanism.
Write every value in Korean."""

def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


S = {"type": "string"}
BREAKDOWN_SCHEMA = _obj({
    "format": S,                    # 영상 형식 (POV 스킷, VFX 템플릿, 반전, 튜토리얼 ...)
    "one_line": S,                  # 한 줄 요약
    "hook_0_3s": _obj({"visual": S, "text_on_screen": S, "audio": S, "why_it_stops_scroll": S}),
    "timeline": {"type": "array", "items": _obj({"start": {"type": "number"}, "end": {"type": "number"},
                                                  "what": S, "purpose": S})},
    "payoff": S,
    "ending_loop": S,
    "pacing": S,
    "text_and_subtitles": S,
    "editing_techniques": {"type": "array", "items": S},
    "audio": S,
    "camera": S,
    "caption_strategy": S,
    "why_viral": {"type": "array", "items": S},
    "engagement_read": S,
    "replicable_template": S,
    "apply_ideas": {"type": "array", "items": _obj({"channel": S, "idea": S})},
    "score": {"type": "integer"},
})

PLAYBOOK_SYSTEM = """\
You are the head of a short-form content studio. From the breakdowns of viral videos the
creator chose, write the studio's playbook: the rules every new edit must follow. Generalize
across videos (what repeats), keep it concrete and checkable (seconds, counts, positions,
wording patterns), and separate what applies to each of the creator's channels: moving
company (대구 이사업체), family channel '여친 있는 유부남', CrossFit/workout. Never tell the
editor to copy a specific video. Write every value in Korean."""

LIST = {"type": "array", "items": S}
PLAYBOOK_SCHEMA = _obj({
    "summary": S,
    "hook_rules": LIST,
    "structure_rules": LIST,
    "pacing_rules": LIST,
    "text_rules": LIST,
    "audio_rules": LIST,
    "ending_rules": LIST,
    "caption_rules": LIST,
    "formats": {"type": "array", "items": _obj({"name": S, "how": S, "best_for": S})},
    "by_channel": _obj({"moving": LIST, "family": LIST, "workout": LIST}),
    "avoid": LIST,
    "checklist": LIST,
})


def _client(client=None):
    if client is not None:
        return client
    import anthropic

    return anthropic.Anthropic()


def _ask(system: str, content: list[dict], schema: dict, client=None) -> dict | None:
    with _client(client).beta.messages.stream(
        model=MODEL,
        max_tokens=32000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        thinking={"type": "adaptive"},
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": content}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason != "end_turn":
        _say(f"  (AI 답변이 끝나지 않음: {msg.stop_reason})")
        return None
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError:
        return None


def analyze(path: str, meta: dict, *, client=None) -> dict | None:
    m = measure(path)
    _say(f"  길이 {m['duration']}초, 컷 {m['shots']}개 (평균 {m['avg_shot_sec']}초), "
         f"소리 {m.get('loudness_lufs')} LUFS")
    words = speech(path)
    shots = frames(path, m["duration"], m["cuts"])
    content: list[dict] = []
    for t, img in shots:
        content += [{"type": "text", "text": f"frame {t:.1f}s"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": img}}]
    info = {k: v for k, v in (meta or {}).items() if v not in (None, "")}
    content.append({"type": "text", "text":
                    f"<measured>\n{json.dumps(m, ensure_ascii=False)}\n</measured>\n"
                    f"<transcript>\n{words or '(말 없음)'}\n</transcript>\n"
                    f"<post>\n{json.dumps(info, ensure_ascii=False)[:3000]}\n</post>\n"
                    "Take this video apart."})
    data = _ask(BREAKDOWN, content, BREAKDOWN_SCHEMA, client)
    if data:
        data["_measured"] = m
        data["_meta"] = info
    return data


def learn(sources: list[str], *, client=None, redo: bool = False) -> int:
    """링크·파일들을 해부해서 라이브러리에 넣고, 바이럴 공식을 다시 만든다."""
    lib = _load(LIBRARY, {})
    known = library()
    folder = os.path.join(LIB_DIR, "videos")
    done = 0
    for n, src in enumerate(sources, 1):
        vid = video_id(src)
        _say(f"\n[{n}/{len(sources)}] {src}")
        if known.get(vid, {}).get("hook_0_3s") and not redo:
            _say("  이미 배운 영상이에요 (다시 배우려면 '다시 학습')")
            continue
        if os.path.isfile(src):
            path, meta = src, {"file": os.path.basename(src)}
        else:
            _say("  내려받는 중...")
            path, meta = download(src, folder)
            if n < len(sources):
                time.sleep(4)  # 인스타 횟수 제한을 피하려고 잠깐 쉰다
        if not path:
            lib.setdefault(vid, {"source": src, "status": "내려받기 실패"})
            _save(LIBRARY, lib)
            continue
        _say("  해부 중 (장면·컷·소리·글자·말)...")
        try:
            data = analyze(path, meta, client=client)
        except Exception as e:
            _say(f"  (해부 실패: {type(e).__name__}: {str(e)[:120]})")
            data = None
        if not data:
            continue
        data.update({"source": src, "status": "완료", "learned": time.strftime("%Y-%m-%d")})
        lib[vid] = data
        _save(LIBRARY, lib)
        done += 1
        _say(f"  ▶ {data.get('format', '')}: {data.get('one_line', '')}")
        _say(f"    훅: {data.get('hook_0_3s', {}).get('why_it_stops_scroll', '')}")
        for w in data.get("why_viral", [])[:3]:
            _say(f"    · {w}")
    if done or redo or not os.path.exists(PLAYBOOK):
        build_playbook(client=client)
    return done


def build_playbook(*, client=None) -> dict | None:
    lib = {k: v for k, v in library().items() if v.get("hook_0_3s")}
    if not lib:
        return None
    _say(f"\n[바이럴 공식] 배운 영상 {len(lib)}개에서 공통 공식을 뽑는 중...")
    notes = []
    for k, v in lib.items():
        slim = {x: v.get(x) for x in ("format", "one_line", "hook_0_3s", "timeline", "payoff",
                                       "ending_loop", "pacing", "text_and_subtitles",
                                       "editing_techniques", "audio", "camera", "caption_strategy",
                                       "why_viral", "engagement_read", "replicable_template",
                                       "_measured", "_meta")}
        if isinstance(slim.get("_meta"), dict):
            slim["_meta"] = {a: b for a, b in slim["_meta"].items() if a != "description"}
        notes.append(f"<video id='{k}'>\n{json.dumps(slim, ensure_ascii=False)}\n</video>")
    seed = _load(os.path.join(LIB_DIR, "seed_playbook.json"), {})
    extra = (f"\n<earlier_notes>\n{json.dumps(seed, ensure_ascii=False)}\n</earlier_notes>"
             if seed else "")
    try:
        data = _ask(PLAYBOOK_SYSTEM, [{"type": "text", "text": "\n".join(notes) + extra}],
                    PLAYBOOK_SCHEMA, client)
    except Exception as e:
        _say(f"  (공식 만들기 실패: {type(e).__name__}: {str(e)[:120]})")
        return None
    if not data:
        return None
    data["_videos"] = len(lib)
    data["_built"] = time.strftime("%Y-%m-%d %H:%M")
    _save(PLAYBOOK, data)
    with open(NOTES, "w", encoding="utf-8") as f:
        f.write(notes_text(data, lib))
    _say(f"  완료! 학습 노트: {NOTES}")
    return data


# ---------------------------------------------------------------- 쓰기

SECTIONS = [("hook_rules", "훅 (첫 3초)"), ("structure_rules", "구성"), ("pacing_rules", "컷 템포"),
            ("text_rules", "글자·자막"), ("audio_rules", "소리"), ("ending_rules", "마무리·반복 재생"),
            ("caption_rules", "설명글"), ("avoid", "피할 것"), ("checklist", "올리기 전 체크")]


def current() -> dict:
    """지금 쓰는 바이럴 공식: 영상으로 배운 것이 있으면 그것, 없으면 기본(시작용) 공식."""
    return _load(PLAYBOOK, {}) or _load(os.path.join(LIB_DIR, "seed_playbook.json"), {})


def prompt_text(guide: str = "") -> str:
    """기획자·작가·PD에게 줄 바이럴 공식."""
    pb = current()
    if not pb:
        return ""
    channel = {"moving": "moving", "vlog": "family", "story": "family", "funny": "family",
               "workout": "workout"}.get(guide, "")
    rows = []
    for key, label in SECTIONS:
        items = pb.get(key) or []
        if items:
            rows.append(f"[{label}] " + " / ".join(items))
    if channel and (pb.get("by_channel") or {}).get(channel):
        rows.append("[이 채널] " + " / ".join(pb["by_channel"][channel]))
    if pb.get("formats"):
        rows.append("[잘 터지는 형식] " + " / ".join(f"{f['name']}: {f['how']}" for f in pb["formats"][:8]))
    return ("<viral_playbook>\nThe creator studied viral videos they chose and this is the studio "
            "playbook learned from them. Follow it in every choice (moments, order, hook, text, "
            "title, thumbnail, ending); the creator's direct instructions still win. Never copy "
            "another video's content; use only what is in this footage.\n" + "\n".join(rows)
            + "\n</viral_playbook>")


def notes_text(pb: dict, lib: dict) -> str:
    out = [f"바이럴 학습 노트 (영상 {len(lib)}개, {pb.get('_built', '')})", "", pb.get("summary", ""), ""]
    for key, label in SECTIONS:
        if pb.get(key):
            out.append(f"■ {label}")
            out += [f"  - {x}" for x in pb[key]]
            out.append("")
    if pb.get("formats"):
        out.append("■ 잘 터지는 형식")
        out += [f"  - {f['name']}: {f['how']} (잘 맞는 곳: {f['best_for']})" for f in pb["formats"]]
        out.append("")
    names = {"moving": "이사업체", "family": "여친 있는 유부남", "workout": "크로스핏·운동"}
    for k, label in names.items():
        items = (pb.get("by_channel") or {}).get(k) or []
        if items:
            out.append(f"■ {label}에 쓰는 법")
            out += [f"  - {x}" for x in items]
            out.append("")
    out.append("=" * 40)
    out.append("영상별 해부")
    for k, v in lib.items():
        meta = v.get("_meta") or {}
        stats = ", ".join(f"{a} {meta[b]:,}" for a, b in (("좋아요", "like_count"),
                          ("댓글", "comment_count"), ("조회", "view_count"))
                          if isinstance(meta.get(b), int))
        out += ["", f"▶ {v.get('source', k)}", f"  {v.get('format', '')} | {v.get('one_line', '')}"
                + (f" ({stats})" if stats else "")]
        hook = v.get("hook_0_3s") or {}
        out.append(f"  훅: {hook.get('visual', '')} / 글자: {hook.get('text_on_screen', '')} / "
                   f"이유: {hook.get('why_it_stops_scroll', '')}")
        for seg in v.get("timeline", []):
            out.append(f"   {seg['start']:.1f}~{seg['end']:.1f}초 {seg['what']} → {seg['purpose']}")
        out.append(f"  왜 터졌나: {' / '.join(v.get('why_viral', []))}")
        out.append(f"  따라 할 틀: {v.get('replicable_template', '')}")
        for idea in v.get("apply_ideas", []):
            out.append(f"  · {idea['channel']}: {idea['idea']}")
    return "\n".join(out) + "\n"
