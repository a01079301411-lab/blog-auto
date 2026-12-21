"""편집기 처리 순서 (마스터 스펙 9장).

컷편집 영상 입력 (길이를 임의로 늘리거나 줄이지 않음)
 → 음성 인식(단어별 시각 + 소리 크기) → AI 화자 구분·받아쓰기 다듬기
 → [1단계] 말자막 → [2단계] 강조 후보·괄호/펀치 자막·상단 제목 박스
 → [3단계] 크롭 → [4단계] 효과음 → 배경음악 덕킹
 → 검수표 → 프리미어 타임라인(XML) + 자막 그림(PNG) + 미리보기 영상
"""
from __future__ import annotations

import json
import os
import shutil
import time

from shortform import progress
from . import ai, analyze, audio, captions, edits, graphics, plan, premiere, sync, validate
from .config import parse_cast, rules
from .model import Crop, Cue, Marker, Phrase, Project, Sfx, Utterance, Word, json_default

GUIDE = """프리미어 프로에서 여는 방법
1. 프리미어 프로 실행 → 새 프로젝트 (또는 쓰던 프로젝트)
2. 파일 > 가져오기 → 이 폴더의 '{xml}' 선택
3. 프로젝트 창에 생긴 시퀀스를 더블클릭하면 타임라인이 열려요.

트랙
  V1 원본 영상 (크롭 구간은 잘려 있고 효과 컨트롤 > 모션에 비율·위치가 들어가 있어요)
  V2 괄호 자막 · V3 말자막 · V4 말자막 위 줄 · V5 펀치 자막 · V6 상단 제목 박스
  A1·A2 원본 소리 · A3·A4 배경음악 (상황에 맞는 구간에만, 구간마다 다른 곡 · 대사 때 자동으로 작아짐) · A6 효과음

타임라인 마커(위쪽 눈금의 표시)를 차례로 눌러 보세요.
  크롭: 그 구간의 '위치·비율' 값 — 프리미어가 위치를 못 읽어 오면 이 값을 모션에 그대로 넣기
  강조 후보: 소리 지름 같은데 확실하지 않은 자막 — 빨간 큰 자막으로 바꿀지 판단
  제안: 자를 곳·▶▶ 압축할 곳·크롭할 곳·재후킹 등
  구조: 쇼츠 구조 검수에서 걸린 곳

자막을 고치려면 프리미어가 아니라 '자막편집.txt'를 고친 뒤 프로그램의
[자막 고치고 다시 만들기]를 누르세요 (자막 그림과 XML을 새로 만들어요).
→ 자막을 먼저 확정하고 나서 프리미어에서 마무리 작업을 하는 순서가 좋아요.

내보내기: 파일 > 내보내기 > 미디어, H.264, '라우드니스 정규화' 켜고 -14 LUFS.
"""


def _say(msg: str) -> None:
    print(msg, flush=True)


def _hms(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


# ------------------------------------------------------------ 만들기

def make(videos: list[str], *, fmt: str = "auto", cast: str = "", context: str = "",
         model: str = "large-v3-turbo", use_ai: bool = True, sfx: bool = True, bgm: bool = True,
         preview: bool = True, output: str = "", client=None) -> str:
    began = time.time()
    ai.ERRORS.clear()
    use_ai = use_ai and (client is not None or ai.available())
    if not use_ai:
        _say("  (Claude API 키가 없어 AI 없이 규칙만으로 만들어요: 화자 구분·제목 박스·크롭·효과음은 빠져요)")

    # 원본
    progress.set_range(0.0, 0.05)
    sources, t = [], 0.0
    for v in videos:
        s = analyze.probe_source(v, t)
        sources.append(s)
        t += s.duration
    fmt = analyze.decide_format(sources, fmt)
    W, H = analyze.frame_size(fmt)
    name = os.path.splitext(os.path.basename(videos[0]))[0]
    out_dir = output or os.path.dirname(os.path.abspath(videos[0]))
    pkg = os.path.join(out_dir, f"{name}_프리미어")
    work = os.path.join(pkg, "_작업")
    os.makedirs(work, exist_ok=True)
    p = Project(fmt=fmt, width=W, height=H, fps=sources[0].fps, duration=round(t, 3), sources=sources,
                cast=parse_cast(cast), context=context, name=name)
    _say(f"[1/7] 원본 {len(sources)}개 · {'쇼츠' if fmt == 'short' else '롱폼'} {W}×{H} · {t:.1f}초")

    # 화면 분석은 음성 인식과 동시에 돌린다 (둘 다 오래 걸려서, 따로 하면 시간이 두 배)
    from concurrent.futures import ThreadPoolExecutor
    timings: dict[str, float] = {}
    t0 = time.time()
    _say("[2/7] 화면 분석 (컷 전환·정지 화면·얼굴) — 음성 인식과 동시에 진행")
    pool = ThreadPoolExecutor(max_workers=1)
    scan_job = pool.submit(lambda: [analyze.scan(s) for s in sources])

    # 음성 인식
    progress.set_range(0.05, 0.55)
    _say(f"[3/7] 음성 인식 ({model})")
    from shortform.transcribe import transcribe
    words: list[Word] = []
    sentences = []
    silences = []
    timeline = sync.Timeline()
    stretched = 0
    for i, s in enumerate(sources):
        progress.sub(i, len(sources))
        if not s.channels:
            continue
        tr = transcribe(s.path, model=model, cache=os.path.join(work, f"음성인식_{i + 1}.json"))
        ws = [Word(w.start + s.start, w.end + s.start, w.text) for w in tr.words if w.text.strip()]
        mono = analyze.audio_mono(s.path)
        timeline.add(s.start, mono)
        stretched += timeline.fix_words(ws)  # 무음까지 먹은 단어 → 실제 말소리 시작으로
        analyze.word_loudness(ws, mono, s.start)
        words += ws
        for se in tr.sentences:
            se.start += s.start
            se.end += s.start
        sentences += tr.sentences
        silences += analyze.silences(mono, s.start, rules()["retention"]["silence_max"])
        del mono
    timings["음성 인식"] = time.time() - t0
    t1 = time.time()
    scans = scan_job.result()
    pool.shutdown()
    timings["화면 분석 (음성 인식 뒤 추가로 기다린 시간)"] = time.time() - t1
    for s, sc in zip(sources, scans):
        s.base_scale = analyze.fill_scale(s, W, H)
        if (s.width > s.height) != (W > H):
            s.base_cx = analyze.dominant_face_x(sc)  # 세로로 자를 때 사람이 가운데 오게
    cuts = sorted({round(c + s.start, 3) for s, sc in zip(sources, scans) for c in sc["cuts"]}
                  | {round(s.start, 3) for s in sources[1:]})
    p.cuts = [c for c in cuts if 0.2 < c < p.duration - 0.2]

    # 1단계 말자막
    progress.set_range(0.55, 0.65)
    _say("[4/7] 말자막 (가이드 1단계)")
    t0 = time.time()
    utterances = None
    if use_ai and words:
        key = f"{len(words)}|{p.duration:.1f}|{cast}|{context}"
        cached = _load_ai(work, "AI_말자막.json", key)
        if cached is not None:
            _say("  지난번 AI 말자막 결과를 다시 써요 (AI 비용·시간 절약)")
            utterances = [Utterance(u["speaker"], u["creator"], [Phrase(**ph) for ph in u["phrases"]], u.get("label", ""))
                          for u in cached]
        else:
            n_err = len(ai.ERRORS)
            utterances = plan.edit_transcript(words, sentences, cast=p.cast, context=context, fmt=fmt, client=client)
            if utterances and len(ai.ERRORS) == n_err:  # 일부라도 실패했으면 저장하지 않는다 (다음에 다시 시도)
                from dataclasses import asdict
                _save_ai(work, "AI_말자막.json", key, [asdict(u) for u in utterances])
    if utterances is None:
        utterances = captions.fallback_utterances(words, sentences)
    for u in utterances:  # 출연자 목록이 AI 판단보다 우선. 목록에 없던 사람은 목록에 더한다 (자막편집.txt에서 고침)
        if any(c["name"] == u.speaker for c in p.cast):
            u.creator = p.creator_of(u.speaker)
        else:
            p.cast.append({"name": u.speaker, "creator": u.creator, "role": "크리에이터" if u.creator else "그 외"})
    sync_stats: dict = {}
    cues, candidates = captions.build_cues(utterances, words, fmt=fmt, width=W, duration=p.duration, cuts=p.cuts,
                                           timeline=timeline, stats=sync_stats)
    sync_stats["stretched"] = stretched
    p.meta["sync"] = sync_stats
    timings["말자막 (AI 다듬기 포함)"] = time.time() - t0
    p.cues = cues
    for t0, text in candidates:
        p.markers.append(Marker(t0, "강조 후보", f"소리 지름·화냄이면 빨간 큰 자막으로: '{text}' (자막편집.txt에서 '말!'로)"))

    # 이탈 방지 탐지 (말이 없는 무음만)
    speech_spans = [(c.start, c.speech_end or c.end) for c in p.cues]
    silences = [(a, b) for a, b in silences
                if b - a > rules()["retention"]["silence_max"] and not any(s < b and a < e for s, e in speech_spans)]
    static_lim = rules()["retention"]["static_max_short" if fmt == "short" else "static_max_long"]
    statics = [sp for s, sc in zip(sources, scans) for sp in analyze.static_spans(sc, s.start, static_lim)]

    # 2~4단계: PD 기획
    progress.set_range(0.65, 0.8)
    _say("[5/7] PD 기획 (제목 박스·괄호/펀치 자막·크롭·효과음·구조 점검)")
    t0 = time.time()
    pd = None
    if use_ai:
        notes = _notes(p, silences, statics, words)
        key = f"{len(p.cues)}|{p.duration:.1f}|{fmt}|{cast}|{context}"
        pd = _load_ai(work, "AI_기획.json", key)
        if pd is not None:
            _say("  지난번 AI 기획 결과를 다시 써요 (AI 비용·시간 절약)")
        n_err = len(ai.ERRORS)
        if pd is not None:
            pass
        elif p.fmt != "short" and p.duration > 300:
            pd = plan.pd_long(p, lambda a, b, n: _frames(p, a, b, n), notes, client=client)
        else:
            pd = plan.pd_plan(p, _frames(p), notes, client=client)
        if pd and len(ai.ERRORS) == n_err:
            _save_ai(work, "AI_기획.json", key, pd)
    p.meta["ai_used"] = bool(use_ai and pd)
    if ai.ERRORS:
        p.meta["ai_errors"] = list(dict.fromkeys(ai.ERRORS))[:5]
    timings["PD 기획 (AI)"] = time.time() - t0
    shaky = _apply_plan(p, pd, scans)
    for a, b in silences:
        p.markers.append(Marker(a, "제안: 무음", f"{b - a:.1f}초 무음 — 컷하거나 ▶▶ 압축 + 괄호 자막"))
    for a, b in statics:
        if not any(c.start < b and a < c.end for c in p.crops):
            p.markers.append(Marker(a, "제안: 크롭", f"같은 화면 {b - a:.0f}초 — 표정·손 클로즈업으로 끊기"))

    # 효과음·배경음악
    progress.set_range(0.8, 0.88)
    _say("[6/7] 효과음·배경음악")
    t0 = time.time()
    peaks = {}
    if sfx:
        for i, s in enumerate(p.sfx):
            fname = os.path.join("효과음", f"{i + 1:02}_{s.kind}.wav")
            path, length, lead, src_name = audio.prepare_sfx(s.kind, i, os.path.join(pkg, fname))
            s.file, s.length = fname, round(length, 3)
            s.anchor = s.anchor or src_name
            peaks[fname] = audio.peak_dbfs(path)
    else:
        p.sfx = []
    if bgm:
        speech = [(c.start, c.speech_end or c.end) for c in p.cues if c.kind == "speech"]
        segs = audio.plan_segments(fmt, p.duration, (pd or {}).get("bgm", []), speech)
        p.meta["bgm_note"] = audio.prepare_segments(pkg, segs, name, speech, p.duration)
        p.bgm_segments = segs
        for sg in segs:
            p.markers.append(Marker(sg["start"], f"배경음악 {sg['mood']}",
                                    f"{sg['end'] - sg['start']:.0f}초 · {sg['name']} · {sg.get('reason', '')}"))

    timings["효과음·배경음악"] = time.time() - t0
    p.meta["timings"] = timings
    analysis = {"silences": silences, "statics": statics, "shaky": shaky, "peaks": peaks}
    with open(os.path.join(work, "분석.json"), "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=1, default=json_default)

    progress.set_range(0.88, 1.0)
    _say("[7/7] 프리미어 패키지·검수표" + (" · 미리보기 영상" if preview else ""))
    finish(p, pkg, preview=preview)
    _say(f"\n완료 ({(time.time() - began) / 60:.1f}분): {pkg}")
    return pkg


def _load_ai(work: str, name: str, key: str):
    """같은 영상·같은 설정으로 다시 만들 때 지난번 AI 결과를 다시 쓴다 (중간에 실패해도 AI를 다시 부르지 않게)."""
    try:
        with open(os.path.join(work, name), encoding="utf-8") as f:
            d = json.load(f)
        return d["data"] if d.get("key") == key else None
    except (OSError, ValueError, KeyError):
        return None


def _save_ai(work: str, name: str, key: str, data) -> None:
    try:
        with open(os.path.join(work, name), "w", encoding="utf-8") as f:
            json.dump({"key": key, "data": data}, f, ensure_ascii=False, default=json_default)
    except OSError:
        pass


def _frames(p: Project, a: float = 0.0, b: float | None = None, n: int | None = None) -> list[tuple[float, str]]:
    b = p.duration if b is None else b
    if n is None:
        n = 16 if p.fmt == "short" else min(40, max(16, int(p.duration / 30)))
    span = b - a
    times = [min(p.duration - 0.1, a + 0.3 + (span - 0.6) * k / max(n - 1, 1)) for k in range(n)]
    out = []
    for t in times:
        b64 = analyze.frame_jpeg(p, t, 360 if p.fmt == "short" else 480)
        if b64:
            out.append((round(t, 2), b64))
    return out


def _notes(p: Project, silences, statics, words) -> str:
    lines = [f"컷 전환: {', '.join(f'{c:.1f}' for c in p.cuts[:60]) or '없음'}"]
    if silences:
        lines.append("무음 1.5초 초과: " + ", ".join(f"{a:.1f}~{b:.1f}" for a, b in silences[:30]))
    if statics:
        lines.append("같은 화면이 오래 이어짐: " + ", ".join(f"{a:.1f}~{b:.1f}" for a, b in statics[:30]))
    if words:
        loud = sorted(words, key=lambda w: w.db, reverse=True)[:8]
        lines.append("소리가 큰 순간: " + ", ".join(f"{w.start:.1f}({w.text.strip()})" for w in sorted(loud, key=lambda w: w.start)))
    return "\n".join(lines)


def _apply_plan(p: Project, pd: dict | None, scans: list[dict]) -> dict:
    """AI 기획을 규칙에 맞게 다듬어 넣는다. (크롭 시작 시각별 흔들림 값)"""
    r = rules()
    W, H = p.width, p.height
    shaky: dict = {}
    if not pd:
        return shaky
    dur = p.duration
    clean = captions.clean_text

    tb = pd.get("title_box")
    if p.fmt == "short" and tb and (tb.get("line1") or tb.get("line2")):
        rt = r["title_box"]
        p.cues.append(Cue(rt["start"], min(rt["end"], dur), f"{clean(tb['line1'])} / {tb['line2'].strip()}",
                          kind="title"))
    for b in pd.get("brackets", []):
        s, e = max(0.0, b["start"]), min(dur, b["end"])
        if e - s >= 0.3 and b["text"].strip():
            p.cues.append(Cue(s, e, clean(b["text"]), kind="bracket"))
    n_punch = r["punch_caption"]["max_count"]
    if p.fmt != "short":  # 롱폼은 5분마다 4개까지
        n_punch = max(n_punch, round(n_punch * dur / 300))
    punches = sorted(pd.get("punches", []), key=lambda x: x["start"])[-n_punch:]
    for b in punches:
        s, e = max(0.0, b["start"]), min(dur, b["end"])
        if e - s >= 0.2 and b["text"].strip():
            p.cues.append(Cue(s, e, clean(b["text"]), kind="punch"))
    lf = pd.get("laugh_fill")
    if lf and lf["end"] > lf["start"]:
        p.cues.append(Cue(max(0.0, lf["start"]), min(dur, lf["end"]), r["laugh_fill"]["text"], kind="laugh"))

    # 크롭
    rc = r["crop"]
    limit = rc["short_max"] if p.fmt == "short" else max(1, round(rc["per_2min_static_max"] * dur / 120))
    chosen: list[Crop] = []
    for c in sorted(pd.get("crops", []), key=lambda x: x["start"]):
        s = max(0.0, c["start"] - rc["lead"])
        si, src = p.source_at(s)
        e = min(c["end"], s + rc["max_seconds"], src.start + src.duration, dur)
        if e - s < 0.8:
            continue
        if chosen and s - chosen[-1].end < rc["min_gap_between"]:
            continue
        box = c["box"]
        bw, bh = max(0.05, box["w"]) * W, max(0.05, box["h"]) * H
        scale = min(rc["max_scale"], max(rc["min_scale"], min(W / bw, H / bh)))
        cx, cy = (box["x"] + box["w"] / 2) * W, (box["y"] + box["h"] / 2) * H
        cx, cy = _snap_face(p, src, scans[si], s + 0.5, cx, cy, bw, bh)
        shake = analyze.shakiness(scans[si], src.start, s, e)
        shaky[round(s, 2)] = round(shake, 2)
        if shake > rc.get("max_shake", 12):
            p.markers.append(Marker(s, "제안: 크롭 보류", f"흔들리는 화면이라 크롭하지 않았어요 ({c['target']}: {c['reason']})"))
            continue
        crop = Crop(round(s, 3), round(e, 3), round(scale, 3), round(cx, 1), round(cy, 1),
                    c.get("target", ""), c.get("reason", ""), si)
        chosen.append(crop)
        if len(chosen) >= limit:
            break
    p.crops = chosen
    for c in chosen:
        k, px, py = analyze.crop_position(p.sources[c.source_index], c, W, H)
        p.markers.append(Marker(c.start, f"크롭 {c.target}".strip(),
                                f"{premiere.motion_text(k, px, py)} · {c.end - c.start:.1f}초 · 이유: {c.reason}"))

    # 효과음
    rs = r["sfx"]
    kinds = set(rs["kinds"])
    hi = rs["short_max"] if p.fmt == "short" else max(1, round(rs["per_minute_max"] * dur / 60))
    picked: list[Sfx] = []
    for s in sorted(pd.get("sfx", []), key=lambda x: x["time"]):
        t0 = min(max(0.0, s["time"]), dur - 0.1)
        if picked and t0 - picked[-1].time < 0.6:
            continue
        kind = s["kind"] if s["kind"] in kinds else "팝업"
        picked.append(Sfx(round(t0, 3), kind, s.get("anchor", ""), s.get("reason", "")))
    p.sfx = picked[:hi]

    p.structure = dict(pd.get("structure") or {})
    p.structure["hook_type"] = pd.get("hook_type", "")
    p.structure["hook_note"] = pd.get("hook_note", "")
    for sgt in pd.get("suggestions", []):
        p.markers.append(Marker(max(0.0, min(dur, sgt["time"])), f"제안: {sgt['kind']}", sgt["note"]))
    yt = pd.get("youtube") or {}
    p.meta.update({k: yt.get(k) for k in ("title", "hashtags", "ending_comment", "description")})
    return shaky


def _snap_face(p, src, scan, t, cx, cy, bw, bh):
    """AI가 고른 영역 안에 얼굴이 있으면 얼굴 쪽으로 정확히 맞춘다."""
    faces = analyze.faces_near(scan, src.start, t)
    if not faces:
        return cx, cy
    k, px, py = analyze.base_position(src, p.width, p.height)
    best, bd = None, 9e9
    for fx, fy, fw, fh in faces:
        ox = px + (fx - 0.5) * src.width * k
        oy = py + (fy - 0.5) * src.height * k
        if abs(ox - cx) <= bw / 2 and abs(oy - cy) <= bh / 2:
            d = (ox - cx) ** 2 + (oy - cy) ** 2
            if d < bd:
                best, bd = (ox, oy), d
    return best if best else (cx, cy)


# ------------------------------------------------------------ 마무리 (만들기·다시 만들기 공통)

def finish(p: Project, pkg: str, *, preview: bool, notes: list[str] | None = None) -> None:
    work = os.path.join(pkg, "_작업")
    os.makedirs(work, exist_ok=True)
    try:
        with open(os.path.join(work, "분석.json"), encoding="utf-8") as f:
            analysis = json.load(f)
    except (OSError, ValueError):
        analysis = {}
    captions.layout(p.cues)
    p.font = captions.font_path()

    # 자막 그림
    img_dir = os.path.join(pkg, "자막")
    shutil.rmtree(img_dir, ignore_errors=True)
    t_png = time.time()
    names = {"speech": "말", "bracket": "괄호", "sub": "보조", "punch": "펀치", "laugh": "ㅋㅋ", "title": "제목"}
    for i, c in enumerate(sorted(p.cues, key=lambda c: c.start), 1):
        c.image = os.path.join("자막", f"{i:04}_{names.get(c.kind, c.kind)}.png")
    os.makedirs(img_dir, exist_ok=True)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(8, os.cpu_count() or 2))) as ex:  # 여러 장을 동시에
        list(ex.map(lambda c: graphics.render(c, p.width, p.height, p.fmt, os.path.join(pkg, c.image)), p.cues))

    p.meta.setdefault("timings", {})["자막 그림"] = time.time() - t_png

    # 구조 경고 마커
    p.checks = validate.run(p, silences=analysis.get("silences", []), statics=analysis.get("statics", []),
                            shaky={float(k): v for k, v in analysis.get("shaky", {}).items()},
                            peaks=analysis.get("peaks", {}))
    p.markers = [m for m in p.markers if not m.name.startswith("구조")]
    for c in p.checks:
        if c["ok"] is False and c["group"].startswith("구조"):
            p.markers.append(Marker(c["times"][0] if c["times"] else 0.0, f"구조: {c['item']}", c["detail"]))

    xml_name = f"{p.name}_프리미어.xml"
    premiere.write(p, pkg, os.path.join(pkg, xml_name))
    edits.write_caption_file(p, os.path.join(pkg, "자막편집.txt"))
    edits.write_srt(p, os.path.join(pkg, "자막.srt"))
    edits.write_upload(p, os.path.join(pkg, "업로드정보.txt"))
    all_notes = list(notes or [])
    if not p.meta.get("ai_used"):
        if p.meta.get("ai_errors"):
            all_notes.append("AI 호출이 실패해서 AI 기능(화자 구분·자막 다듬기·크롭·효과음 기획)이 빠졌어요. 이유: "
                             + " / ".join(dict.fromkeys(p.meta["ai_errors"]))[:400])
        else:
            all_notes.append("Claude API 키가 없어 AI 기능(화자 구분·제목 박스·크롭·효과음 기획)을 쓰지 않았어요.")
    if p.meta.get("bgm_note"):
        all_notes.append(f"배경음악: {p.meta['bgm_note']}")
    tm = p.meta.get("timings") or {}
    if tm:
        all_notes.append("걸린 시간: " + " · ".join(f"{k} {v / 60:.1f}분" for k, v in tm.items()))
    if p.structure.get("hook_type"):
        all_notes.append(f"후킹 유형: {p.structure['hook_type']} — {p.structure.get('hook_note', '')}")
    report = edits.write_report(p, os.path.join(pkg, "검수표.txt"), all_notes)
    with open(os.path.join(pkg, "프리미어_사용법.txt"), "w", encoding="utf-8") as f:
        f.write(GUIDE.replace("{xml}", xml_name))
    p.save(os.path.join(work, "project.json"))
    _say(report)
    if preview:
        from . import preview as pv
        _say("  미리보기 영상 만드는 중..." + (" (긴 영상은 720p로 빠르게)" if p.duration > 600 else ""))
        try:
            t_pv = time.time()
            pv.render(p, pkg, os.path.join(pkg, f"{p.name}_미리보기.mp4"))
            _say(f"  미리보기 {(time.time() - t_pv) / 60:.1f}분")
        except Exception as e:  # 미리보기가 실패해도 프리미어 패키지는 쓸 수 있다
            _say(f"  (미리보기 영상을 만들지 못했어요: {str(e)[-300:]})")


# ------------------------------------------------------------ 자막 고치고 다시 만들기

def rebuild(pkg: str, *, preview: bool = True) -> str:
    path = os.path.join(pkg, "_작업", "project.json")
    if not os.path.exists(path):
        raise RuntimeError("이 폴더에는 편집 패키지가 없어요. '..._프리미어' 폴더를 골라 주세요.")
    p = Project.load(path)
    for s in p.sources:  # 폴더를 옮겼으면 원본을 패키지 옆에서 찾는다
        if not os.path.exists(s.path):
            alt = os.path.join(os.path.dirname(os.path.abspath(pkg)), os.path.basename(s.path))
            if os.path.exists(alt):
                s.path = alt
    cues, bad = edits.read_caption_file(p, os.path.join(pkg, "자막편집.txt"))
    for c in cues:
        if c.kind == "speech":
            c.creator = p.creator_of(c.speaker)
            if c.text != captions.clean_text(c.text):
                c.text = captions.clean_text(c.text)
    p.cues = cues
    notes = [f"읽지 못한 줄 {len(bad)}개 (형식 확인): " + " / ".join(bad[:3])] if bad else []
    if p.bgm_segments:  # 자막을 고쳤으면 대사 구간이 바뀌므로 배경음악 볼륨도 다시
        audio.rekey_segments(p.bgm_segments, [(c.start, c.speech_end or c.end) for c in p.cues
                                              if c.kind == "speech"], p.duration)
    _say(f"자막 {len(cues)}개로 다시 만들어요.")
    finish(p, pkg, preview=preview, notes=notes)
    _say(f"\n완료 (다시 만들기): {pkg}")
    return pkg
