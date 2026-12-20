"""납품 검수표: 가이드의 모든 규칙을 자동으로 점검한다 (사람은 최종 확인만).

결과 항목: {"group", "item", "ok": True/False/None(사람 확인), "detail", "times": [초...]}
"""
from __future__ import annotations

import re

from .captions import droppable, fits, limits, text_width
from .config import rules
from .model import Project


def _hms(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _item(group, item, ok, detail="", times=()):
    return {"group": group, "item": item, "ok": ok, "detail": detail, "times": [round(t, 2) for t in times]}


def captions(p: Project) -> list[dict]:
    g = "1단계 말자막"
    r = rules()
    speech = sorted([c for c in p.cues if c.kind == "speech"], key=lambda c: c.start)
    out = []
    chars, px, size = limits(p.fmt, p.width)
    long_ = [c for c in speech if not fits(c.text, p.fmt, p.width, None if not c.emphasis else size)]
    out.append(_item(g, f"한 줄 {chars}자·화면 폭 {round(r['speech_caption']['max_width_ratio'] * 100)}% 이내",
                     not long_, ", ".join(f"{_hms(c.start)} '{c.text}'({len(c.text)}자)" for c in long_[:6]),
                     [c.start for c in long_]))
    sc = r["speech_caption"]
    bad_color = [c for c in speech if not c.emphasis and
                 c.color.upper() != (sc["creator_color"] if p.creator_of(c.speaker) else sc["other_color"]).upper()]
    out.append(_item(g, "화자별 색 (크리에이터 흰색 #FFFFFF, 그 외 노란색 #FFF000)", not bad_color,
                     ", ".join(f"{_hms(c.start)} {c.speaker}" for c in bad_color[:6]), [c.start for c in bad_color]))
    # 한 사람 두 줄: 같은 시각에 같은 화자 자막이 두 개 보이면 위반
    same = []
    for i, a in enumerate(speech):
        for b in speech[i + 1:i + 4]:
            if b.start < a.end - 0.02 and a.speaker == b.speaker:
                same.append(b.start)
    out.append(_item(g, "한 사람 발언 두 줄 없음", not same, "", same))
    early = [c for c in speech if c.speech_end and c.start > c.speech_end]
    out.append(_item(g, "말보다 먼저 뜬 자막 없음 (첫소리와 동시)", not early,
                     "단어 시작 시각 그대로 사용 (앞쪽 허용 0ms)", [c.start for c in early]))
    sy = p.meta.get("sync")
    if sy:
        out.append(_item(g, "자막 싱크: 실제 말소리 시작·끝에 맞춤", True,
                         f"자막 {sy.get('total', 0)}개 중 {sy.get('fixed', 0)}개를 말소리에 맞춰 옮김"
                         f" (최대 {sy.get('max_shift', 0):.2f}초)"
                         + (f" · 무음까지 길게 잡힌 단어 {sy['stretched']}개 바로잡음" if sy.get("stretched") else "")))
    out.append(_item(g, "효과(페이드 등) 없음", True, "자막 그림에 효과를 넣지 않음"))
    gaps = []
    for a, b in zip(speech, speech[1:]):
        g_ = b.start - a.end
        at_cut = any(abs(a.end - cut) < 0.03 for cut in p.cuts)  # 컷에서 내린 건 규칙대로
        if g_ > 0.05 and not at_cut and (b.start - (a.speech_end or a.end)) < sc["hide_after_gap"]:
            gaps.append(a.start)
    out.append(_item(g, "다음 자막이 나올 때까지 유지 (2초 이상 끊길 때만 내림)", not gaps, "", gaps))
    # 말이 끝난 뒤에도 컷을 넘겨 남아 있는 자막 (말하는 도중의 컷은 말이 끝날 때까지 유지가 맞다)
    cross = [c.start for c in speech for cut in p.cuts
             if max(c.start, c.speech_end or c.start) + 0.05 < cut < c.end - 0.05]
    out.append(_item(g, "말이 끝난 뒤 컷 편집점을 넘는 자막 없음", not cross, "", cross))
    flash = [c.start for c in speech if c.end - c.start < 0.3]
    out.append(_item(g, "0.3초도 안 보이고 사라지는 자막 없음", not flash, "", flash))
    ell = []
    for a, b in zip(speech, speech[1:]):
        if b.start - (a.speech_end or a.end) >= sc["ellipsis_after_gap"] and not a.text.endswith(".."):
            ell.append(a.start)
    out.append(_item(g, "3초 이상 끊긴 말 끝에 '..'", not ell, "", ell))
    punct = [c for c in p.cues if c.kind in ("speech", "bracket", "punch") and
             (re.search(r"(?<![.\d])\.(?![.\d])|\.{3,}|…", c.text) or re.search(r"(?<!\d),|,(?!\d{3})", c.text))]
    out.append(_item(g, "마침표·쉼표 없음 (1,000 제외), ... 금지", not punct,
                     ", ".join(f"'{c.text}'" for c in punct[:5]), [c.start for c in punct]))
    laugh = [c for c in speech if droppable(c.text)]
    out.append(_item(g, "웃음소리·작은 추임새만 있는 자막 없음", not laugh, "", [c.start for c in laugh]))
    money = {"숫자,원": [], "한글원": []}
    for c in p.cues:
        if re.search(r"\d{1,3}(,\d{3})+\s*원|\d{4,}\s*원", c.text):
            money["숫자,원"].append(c.start)
        if re.search(r"(천|만|억)\s*원", c.text):
            money["한글원"].append(c.start)
    mixed = bool(money["숫자,원"] and money["한글원"])
    out.append(_item(g, "금액 표기 한 방식으로 통일", not mixed,
                     "1,000원 / 천원 섞임" if mixed else "", money["숫자,원"][:3] + money["한글원"][:3] if mixed else []))
    hours = {"24": [], "12": []}
    for c in p.cues:
        if re.search(r"(1[3-9]|2[0-3])\s*시", c.text):
            hours["24"].append(c.start)
        if re.search(r"(오전|오후)\s*\d", c.text):
            hours["12"].append(c.start)
    mixed_h = bool(hours["24"] and hours["12"])
    out.append(_item(g, "시간 표기 한 방식으로 통일", not mixed_h, "15시 / 오후 3시 섞임" if mixed_h else ""))
    ok_abbr = set(r["text"]["abbreviations_ok"])
    eng = [c for c in p.cues if c.kind in ("speech", "bracket", "punch")
           and [w for w in re.findall(r"[A-Za-z]+", c.text)
                if w not in ok_abbr and not w.isupper() and w.lower().strip("x")]]  # 욕설 가림 x는 제외
    out.append(_item(g, "영어는 한글로 (알파벳 약어만 영어)", not eng,
                     ", ".join(f"'{c.text}'" for c in eng[:5]), [c.start for c in eng]))
    prof = [c for c in p.cues if any(bad in c.text for bad in r["text"]["profanity"])]
    out.append(_item(g, "강한 욕설 마스킹 (시x, 병x)", not prof, "", [c.start for c in prof]))
    triple = []
    for i, a in enumerate(speech):
        live = [b for b in speech[i + 1:i + 5] if b.start < a.end - 0.02]
        if len(live) >= 2:
            triple.append(a.start)
    out.append(_item(g, "두 줄 배치 (나중 사람 위, 세 줄 이상 없음)", not triple, "", triple))
    out.append(_item(g, "화면 밖 인물 이름표 (예: 알바생))", None,
                     "목소리만 나오는 사람에게 이름표가 붙었는지 확인"))
    out.append(_item(g, "더듬는 말·말버릇 포함, 요약 없음", None,
                     "음성 인식이 더듬는 말을 빠뜨릴 수 있어요. 자막편집.txt에서 확인"))
    return out


def decoration(p: Project) -> list[dict]:
    g = "2단계 꾸미기"
    r = rules()
    out = []
    em = [c for c in p.cues if c.emphasis]
    over = [c for c in em if r["emphasis"]["short_size" if p.fmt == "short" else "long_size"] > r["emphasis"]["max_size"]]
    out.append(_item(g, "소리 지름·화냄만 크게+빨강 (사람 확정)", None,
                     f"빨간 자막 {len(em)}개. 후보는 타임라인 마커 '강조 후보'", [c.start for c in em]))
    out.append(_item(g, f"강조 크기 {r['emphasis']['max_size']} 이하", not over))
    clip = []
    for c in em:
        size = min(r["emphasis"]["short_size" if p.fmt == "short" else "long_size"], r["emphasis"]["max_size"])
        if text_width(c.text, size) > p.width * 0.94:
            clip.append(c.start)
    out.append(_item(g, "커진 자막이 화면 밖으로 잘리지 않음", not clip,
                     "잘릴 만큼 긴 강조 자막은 글꼴 크기를 자동으로 줄였어요" if clip else "", clip))
    allowed = {r["speech_caption"]["creator_color"].upper(), r["speech_caption"]["other_color"].upper(),
               r["emphasis"]["color"].upper(), r["bracket_caption"]["color"].upper(),
               r["punch_caption"]["color"].upper(), r["laugh_fill"]["color"].upper(), "#FFFFFF"}
    odd = [c for c in p.cues if c.kind != "title" and c.color.upper() not in allowed]
    out.append(_item(g, "말자막에 빨간색 외 다른 강조색 없음", not odd, "", [c.start for c in odd]))
    speech_spans = [(c.start, c.end) for c in p.cues if c.kind == "speech"]
    alone = [c for c in p.cues if c.kind == "bracket" and not any(s < c.end and c.start < e for s, e in speech_spans)
             and _talking(p, c.start, c.end)]
    out.append(_item(g, "말자막 자리에 괄호 자막만 넣지 않음", not alone, "", [c.start for c in alone]))
    return out


def _talking(p: Project, a: float, b: float) -> bool:
    return any(c.kind == "speech" and c.start < b and a < c.end for c in p.cues)


def crops(p: Project, shaky: dict) -> list[dict]:
    g = "3단계 크롭"
    r = rules()["crop"]
    out = []
    cs = sorted(p.crops, key=lambda c: c.start)
    out.append(_item(g, f"길이 {r['max_seconds']:.0f}초 이하", all(c.end - c.start <= r["max_seconds"] + 1e-3 for c in cs)))
    out.append(_item(g, "표정·행동 시작 0.5초 전에 시작", True, "AI가 고른 시작 시각에서 0.5초 앞당김"))
    out.append(_item(g, f"확대 {int(r['max_scale'] * 100)}% 이하", all(c.scale <= r["max_scale"] + 1e-6 for c in cs)))
    out.append(_item(g, "줌 애니메이션 없음 (고정 크롭)", True))
    consec = [b.start for a, b in zip(cs, cs[1:]) if b.start - a.end < r["min_gap_between"]]
    out.append(_item(g, "연속 크롭 없음 (같은 인물 연속·바로 다른 인물)", not consec, "", consec))
    n = len(cs)
    if p.fmt == "short":
        lo, hi = r["short_min"], r["short_max"]
    else:
        per = p.duration / 120
        lo, hi = round(r["per_2min_min"] * per), round(r["per_2min_static_max"] * per)
    out.append(_item(g, f"개수 기준 ({lo}~{hi}개)", lo <= n <= hi, f"{n}개"))
    out.append(_item(g, "크롭마다 이유 있음", all(c.reason.strip() for c in cs)))
    out.append(_item(g, "가장자리 검은 여백 없음", True, "위치를 화면 안으로 자동 제한"))
    shake = [c.start for c in cs if shaky.get(round(c.start, 2), 0) > rules()["crop"].get("max_shake", 12)]
    out.append(_item(g, "흔들리는 화면 크롭 없음", not shake, "", shake))
    out.append(_item(g, "프리미어에서 크롭 위치 확인", None,
                     "XML 가져오기에서 위치가 빠지는 경우가 있어요. 마커에 적힌 '위치·비율' 값과 같은지 확인"))
    return out


def sfx(p: Project, peaks: dict) -> list[dict]:
    g = "4단계 효과음"
    r = rules()["sfx"]
    out = []
    n = len(p.sfx)
    if p.fmt == "short":
        lo, hi = r["short_min"], r["short_max"]
    else:
        m = p.duration / 60
        lo, hi = round(r["per_minute_min"] * m), round(r["per_minute_max"] * m)
    out.append(_item(g, f"개수 기준 ({lo}~{hi}개)", lo <= n <= hi, f"{n}개"))
    a, b = r["range_db"]
    bad = [s.time for s in p.sfx if not (a - 0.5 <= peaks.get(s.file, r["peak_dbfs"]) <= b + 0.5)]
    out.append(_item(g, f"볼륨 {a:.0f}~{b:.0f}dB", not bad, f"피크 {r['peak_dbfs']}dBFS로 맞춤", bad))
    out.append(_item(g, "파형 시작점을 자막·행동에 맞춤", True, "효과음 앞 무음을 잘라 클립 시작 = 소리 시작"))
    kinds = set(r["kinds"])
    odd = [s.time for s in p.sfx if s.kind not in kinds]
    out.append(_item(g, "종류가 상황에 맞음", None if not odd else False,
                     "종류별 맞추는 지점은 AI가 골랐어요. 들어 보고 확인", odd))
    out.append(_item(g, f"효과음 전용 트랙 (A{r['track']})", True))
    return out


def bgm(p: Project) -> list[dict]:
    g = "배경음악"
    segs = sorted(p.bgm_segments, key=lambda s: s["start"])
    if not segs:
        return [_item(g, "배경음악", None, "넣지 않음 (끔 또는 넣을 구간 없음)")]
    out = []
    cover = sum(s["end"] - s["start"] for s in segs) / max(p.duration, 1)
    if p.fmt == "short":
        out.append(_item(g, "쇼츠: 전체에 한 곡", True, f"{segs[0].get('name', '')}"))
    else:
        lg = rules()["bgm"]["long"]
        out.append(_item(g, "롱폼: 처음부터 끝까지 깔지 않음 (상황별로 잠깐씩)", cover <= lg["max_coverage"] + 0.05,
                         f"{len(segs)}구간 · 전체의 {cover * 100:.0f}%"))
        same = [b["start"] for a, b in zip(segs, segs[1:]) if a.get("name") == b.get("name")]
        out.append(_item(g, "이어지는 구간에 같은 곡 반복 없음", not same, "", same))
        bad = [s["start"] for s in segs if not (lg["min_seconds"] - 0.5 <= s["end"] - s["start"] <= lg["max_seconds"] + 0.5)]
        out.append(_item(g, f"구간 길이 {lg['min_seconds']}~{lg['max_seconds']}초", not bad, "", bad))
    out.append(_item(g, "대사 때 자동으로 작아짐 (-18dB) · 서서히 들어오고 빠짐", all(s.get("keys") for s in segs)))
    out.append(_item(g, "분위기가 장면과 맞음", None,
                     " / ".join(f"{_hms(s['start'])} {s.get('mood', '')}" for s in segs[:8]) + " — 들어 보고 확인",
                     [s["start"] for s in segs]))
    return out


def structure(p: Project) -> list[dict]:
    if p.fmt != "short":
        return long_structure(p)
    g = "구조 (쇼츠)"
    r = rules()["structure_short"]
    s = p.structure or {}
    out = []
    speech = sorted([c for c in p.cues if c.kind == "speech"], key=lambda c: c.start)
    first = s.get("first_action")
    if first is None and speech:
        first = speech[0].start
    out.append(_item(g, f"{r['first_action_max']:.0f}초 안에 상황 진행 (인사·설명 없이)",
                     None if first is None else first <= r["first_action_max"],
                     f"첫 대사·행동 {first:.2f}초" if first is not None else "확인 필요"))
    rw = s.get("reason_to_watch_time")
    out.append(_item(g, f"{r['reason_to_watch_max']:.0f}초 안에 끝까지 볼 이유",
                     None if rw is None else rw <= r["reason_to_watch_max"],
                     (f"{rw:.1f}초: {s.get('reason_to_watch', '')}" if rw is not None else "못 찾음 — 보상·반전 예고·타이머 넣기")))
    single = bool(s.get("single_twist"))
    long_enough = p.duration >= r["min_seconds"] or single
    out.append(_item(g, f"{r['min_seconds']:.0f}초 이상 (중앙값 {r['median_target']:.0f}초)", long_enough,
                     f"{p.duration:.1f}초" + (" — 마지막 1초 반전 하나 구조라 허용" if single and p.duration < r["min_seconds"] else "")))
    att = s.get("attempts") or []
    out.append(_item(g, f"시도 {r['min_attempts']}회 이상", None if not s else len(att) >= r["min_attempts"],
                     f"{len(att)}회", att))
    punch = s.get("punch")
    punches = [c for c in p.cues if c.kind in ("punch", "laugh")]
    if punch is None and punches:
        punch = max(c.start for c in punches)
    tail = p.duration - max((c.end for c in punches), default=punch or 0) if punches else (
        p.duration - punch if punch is not None else None)
    out.append(_item(g, f"펀치 후 즉시 컷 ({r['punch_to_end_max']}초 이내)",
                     None if tail is None else tail <= r["punch_to_end_max"],
                     f"펀치 뒤 {tail:.1f}초 이어짐 — 끝을 잘라 재시청 루프" if tail is not None and tail > r["punch_to_end_max"] else ""))
    banned = rules()["title_box"]["banned_words"]
    titles = [c for c in p.cues if c.kind == "title"]
    hit = [w for c in titles for w in banned if w in c.text]
    out.append(_item(g, "제목 박스에 난이도 단어 없음 (대사로)", not hit, ", ".join(hit)))
    out.append(_item(g, "상단 제목 박스 (2줄, 0~6초)", bool(titles), titles[0].text if titles else "없음"))
    out.append(_item(g, "엔딩 반전", None if not s else bool(s.get("twist")),
                     "22개 중 10개가 엔딩 반전 (제3자·역전·기대 배반)"))
    return out


def long_structure(p: Project) -> list[dict]:
    g = "구조 (롱폼)"
    rr = rules()["retention"]
    sug = [m for m in p.markers if m.name.startswith("제안")]
    re_hooks = [m.time for m in sug if "재후킹" in m.name or "재후킹" in m.comment]
    out = [_item(g, f"0~{rr['long_cold_open_max']:.0f}초 콜드오픈", None, "가장 센 장면이나 암시로 시작하는지 확인 (제안 마커 참고)")]
    every = rr["long_rehook_every"][1]
    need = max(0, int(p.duration // every))
    out.append(_item(g, f"{rr['long_rehook_every'][0]}~{every}초마다 재후킹", None if need == 0 else len(re_hooks) >= need,
                     f"제안 {len(re_hooks)}곳 / 필요 약 {need}곳", re_hooks))
    out.append(_item(g, "1920×1080", (p.width, p.height) == (1920, 1080)))
    return out


def retention(p: Project, silences: list, statics: list) -> list[dict]:
    g = "이탈 방지"
    rr = rules()["retention"]
    out = [_item(g, f"무음 {rr['silence_max']}초 초과 없음", not silences,
                 "컷하거나 ▶▶ 압축 + 괄호 자막 (마커 표시)", [a for a, _ in silences])]
    lim = rr["static_max_short" if p.fmt == "short" else "static_max_long"]
    covered = [(a, b) for a, b in statics if not any(c.start < b and a < c.end for c in p.crops)]
    out.append(_item(g, f"같은 화면 {lim:.0f}초 초과 없음", not covered, "크롭 제안 (마커 표시)", [a for a, _ in covered]))
    return out


def metadata(p: Project) -> list[dict]:
    g = "제목·해시태그"
    m = p.meta or {}
    r = rules()["metadata"]
    title = m.get("title", "")
    tags = m.get("hashtags", [])
    out = []
    if title:
        lim = r["short_title_max"] if p.fmt == "short" else 100
        out.append(_item(g, f"제목 {lim}자 이내", len(title) <= lim, f"'{title}' ({len(title)}자)"))
        bad = [w for w in rules()["title_box"]["banned_words"] if w in title]
        out.append(_item(g, "제목에 난이도 단어 없음", not bad, ", ".join(bad)))
    if tags:
        a, b = r["hashtags"]
        ok = a <= len(tags) <= b and (p.fmt != "short" or any(t.lower().lstrip("#") == "shorts" for t in tags))
        out.append(_item(g, f"해시태그 {a}~{b}개" + (" (#shorts 포함)" if p.fmt == "short" else ""), ok, " ".join(tags)))
    return out


def run(p: Project, *, silences=(), statics=(), shaky=None, peaks=None) -> list[dict]:
    return (captions(p) + decoration(p) + crops(p, shaky or {}) + sfx(p, peaks or {}) + bgm(p) + structure(p)
            + retention(p, list(silences), list(statics)) + metadata(p))
