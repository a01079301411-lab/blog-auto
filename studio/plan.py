"""AI 담당: ① 말자막 받아쓰기 다듬기·화자 구분 ② PD 기획 (제목 박스, 괄호·펀치 자막, 크롭, 효과음, 구조 점검)."""
from __future__ import annotations

from . import ai, sync
from .ai import B, I, N, S, arr, nullable, obj
from .config import rules
from .model import Phrase, Utterance, Word

# ------------------------------------------------------------ ① 말자막

CAPTION_SYSTEM = """너는 리즈(글로우업리즈) 편집팀의 말자막 담당이다. 채주부 편집 가이드 v2를 그대로 지킨다.

입력: 음성 인식 단어 목록 [번호] 시각 단어. 출연자 목록과 영상 설명.
할 일: 누가 말했는지 나누고, 들리는 그대로의 말자막 문구를 만들고, 자막 한 덩어리씩 나눈다.

화자
- 출연자 목록의 이름을 그대로 쓴다. 목록에 없으면 역할로 부른다 (알바생, 사장님, 행인, 전화 상대, 촬영자).
- creator: 출연자 목록에서 크리에이터인 사람만 true. 그 외(PD, 직원, 전화 상대, 행인)는 false.
- label: 화면 밖·뒷모습·목소리만 나오는 사람이면 "알바생)"처럼 이름표, 아니면 빈 문자열.

나누기 (phrases)
1. 한 문장씩. 2. 쉼표가 들어갈 자리에서 끊는다(앞말이 10자 이하면 뒷말과 합침). 3. 애매하면 연결어미(~는데, ~해서, ~니까, ~지만) 뒤에서.
4. 끊지 않는 곳: 숫자+단위, 이름·호칭, 고유명사, 영어·외래어, 꾸미는 말+꾸밈 받는 말, 안/못+서술어, 조사, 어미.
5. 한두 글자만 남게 끊지 않는다. 한 덩어리는 {max_chars}자 이내(띄어쓰기·!·?·숫자 포함).
- first/last: 그 덩어리에 해당하는 단어 번호(처음, 끝). 앞 덩어리와 겹치지 않고 순서대로.

표기
- 들리는 대로 전부. 줄이기·요약 금지. 더듬는 말·말버릇·반복도 적는다. 맞춤법·띄어쓰기는 정확히, 사투리·신조어는 들리는 대로.
- 작은 추임새("아", "네")는 빼고 큰 리액션("헐 대박", "와 미쳤네")만. 웃음소리만 있는 부분은 덩어리로 만들지 않는다. 말하며 웃으면 말 뒤에 ㅋㅋ.
- 마침표·쉼표 쓰지 않음(천 단위 1,000 예외). 말 끊김·한숨은 .. (최대 2개). ... 금지. 물결 ~ 사용. 따옴표·!·?는 필요한 곳에 꼭.
- 강한 욕설은 한 글자 + x (시x, 병x). "개"는 그대로. 금액·시간 표기는 영상 안에서 한 방식으로 통일.
- 영어는 한글로(위스키, 아이폰). 알파벳 약어(TV, SNS)만 영어. 전화번호·주소 등 개인정보는 적지 않는다. 사람 이름은 적는다.
- 음성 인식이 틀린 단어는 문맥에 맞게 바로잡는다.
- shout: 소리 지르거나 화내는 말이면 true (빨간 큰 자막 후보).
"""

CAPTION_SCHEMA = obj({"utterances": arr(obj({
    "speaker": S, "creator": B, "label": S,
    "phrases": arr(obj({"text": S, "first": I, "last": I, "shout": B})),
}))})


def _batches(words: list[Word], sentences: list, size: int = 450) -> list[tuple[int, int]]:
    """문장 경계에서 끊은 단어 번호 구간들."""
    bounds, start = [], 0
    ends = sorted({max((i for i, w in enumerate(words) if w.end <= s.end + 0.05), default=-1) for s in sentences})
    last = -1
    for e in ends:
        if e < 0:
            continue
        if e - start + 1 >= size:
            bounds.append((start, e))
            start = e + 1
        last = e
    if start < len(words):
        bounds.append((start, len(words) - 1))
    return [b for b in bounds if b[1] >= b[0]] or [(0, len(words) - 1)]


def edit_transcript(words: list[Word], sentences: list, *, cast: list[dict], context: str,
                    fmt: str, client=None) -> list[Utterance] | None:
    if not words:
        return []
    max_chars = rules()["speech_caption"]["short_max_chars" if fmt == "short" else "max_chars"]
    system = CAPTION_SYSTEM.replace("{max_chars}", str(max_chars))
    cast_text = ", ".join(f"{c['name']}({'크리에이터' if c['creator'] else '그 외'})" for c in cast) or "(목록 없음)"
    batches = _batches(words, sentences)
    done = [0]

    def run(ab):
        a, b = ab
        lines = "\n".join(f"[{i}] {words[i].start:.2f} {words[i].text.strip()}" for i in range(a, b + 1))
        prompt = (f"출연자: {cast_text}\n영상 설명: {context or '(없음)'}\n"
                  f"단어 번호는 {a}~{b}만 쓴다.\n\n{lines}")
        res = ai.ask(system, prompt, CAPTION_SCHEMA, client=client, effort="medium")
        done[0] += 1
        print(f"  말자막 다듬기 {done[0]}/{len(batches)}", flush=True)
        return res

    # 긴 영상은 여러 조각을 동시에 맡긴다 (30분 영상 기준 몇 배 빨라짐)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(4, len(batches))) as ex:
        results = list(ex.map(run, batches))
    if not any(results):
        return None

    out: list[Utterance] = []
    for (a, b), res in zip(batches, results):
        if not res:
            out += _plain(words, sentences, a, b)  # AI가 실패한 조각만 음성 인식 문장 그대로
            continue
        prev = a - 1
        for u in res.get("utterances", []):
            phrases = []
            for p in u.get("phrases", []):
                f, l = int(p["first"]), int(p["last"])
                if l < f or f < a or l > b:
                    continue  # 범위를 벗어난 번호는 버린다
                # 문구와 그 번호의 실제 단어가 다르면(자막이 밀리는 원인) 가까운 번호로 다시 맞춘다
                f, l, _ = sync.realign(p["text"], words, f, l, prev + 1, b)
                if f <= prev or l < f:
                    continue  # 앞 덩어리와 겹치는 번호는 버린다
                phrases.append(Phrase(p["text"], f, l, bool(p.get("shout"))))
                prev = l
            if phrases:
                out.append(Utterance(u["speaker"].strip() or "화자1", bool(u["creator"]), phrases,
                                     (u.get("label") or "").strip()))
    return out


def _plain(words, sentences, a, b) -> list[Utterance]:
    """AI가 실패한 구간은 음성 인식 문장 그대로 쓴다."""
    from .captions import fallback_utterances
    lo, hi = words[a].start, words[b].end
    sub = [s for s in sentences if lo - 0.05 <= (s.start + s.end) / 2 <= hi + 0.05]
    return fallback_utterances(words, sub)


# ------------------------------------------------------------ ② PD 기획

PD_SYSTEM = """너는 리즈 채주부 PD이자 크리에이터·기획자다. 조회수와 시청 지속 시간을 올리는 편집안을 짠다.
출력은 프리미어 편집 패키지에 그대로 들어간다. 근거는 오늘의가족 쇼츠 534개(터진 쇼츠 22개 프레임 분석)와 채주부 가이드 v2.

[쇼츠 표준 흐름 30~45초]
0~1초 상황 한가운데(인사·설명 없이 이미 진행 중) / 1~4초 규칙을 하면서 보여 줌 / 4~5초 끝까지 볼 이유(보상을 손에 들고 한마디, 없으면 반전 예고·시청자만 아는 타이머)
/ 5~7초 난이도 리액션 / 7~30초 시도 약 3회 매번 상승(참가자 교체·도구 상승·확률 자막), 대기 구간은 ▶▶ 압축 + 괄호 자막
/ 30~40초 "어?!" 깨닫는 순간 클로즈업, 가장 큰 사람(아내)을 마지막에 / 마지막 1~3초 반전 + 펀치 자막 → 바로 컷.
우리 가족 순서: 딸1 → 딸2 → 딸3 → 아내 리액션 → 아내 반전.
후킹 유형: 발생(콜드오픈) / 암시(가장 많이 쓰임: 본드 바른 뚜껑, 부풀어 오르는 봉투) / 진입(선언: "~하면 어떤 반응일까요?").
첫 문장을 듣고 "그래서 어떻게 됐는데?"가 떠오르는지가 기준.

[자막 3층]
- 괄호 자막(흰색): 상황·속마음·편집자 코멘트. 대기 구간을 메운다. 예: [당황] (몰래 넣는 중) [곧 터질 때가 됐는데..]. 말자막을 대신하지 않고 위에 얹는다.
- 펀치 자막(노랑): 펀치라인·핵심 숫자만. 영상당 4개 이하. 예: "이제 확률은 50%" "가오 죽나 ㅋㅋㅋ"
- 화면 가득 ㅋㅋㅋ: 엔딩 웃음 확정용, 영상당 1회까지 (필요할 때만).
- 쇼츠 상단 제목 박스(0~6초, 2줄): 1줄 흰색=대상·상황, 2줄 빨강=궁금증·사건 암시. 줄당 16자 이내.
  예: "매번 당하는 여동생 / 과연 대놓고 장난쳐도 또 속을까?" "젤리 빨리 먹기 대결 중.. / (반전주의)"
  제목 박스에 난이도 단어(10명 중 9명, 99%, 절대) 금지 → 난이도는 대사로.

[크롭 = 고정 확대(클로즈업), 줌 애니메이션 금지]
- 할 때: 말하는 인물, 표정(억울함, 혼자 깔깔, 째려보기), 행동(때리는 손, 떠는 다리, 웃긴 춤, 먹는 모습), 사물(음식, 가위바위보 결과, 제품).
- 표정·행동이 시작되는 시각(start)을 적는다(프로그램이 0.5초 앞당김). 길이 최대 10초, 확대 최대 2배.
- 쇼츠 2~4개, 롱폼 2분에 5~10개(고정 카메라 토크는 2분에 20개까지, 한 화면 15초 이하).
- 금지: 같은 인물 연속 크롭, 한 인물 크롭 직후 다른 인물 바로 크롭, 이미 클로즈업된 장면 다시 크롭, 흔들리는 화면.
- box: 사진 속에서 확대해서 보여 줄 영역(0~1 비율, x·y는 왼쪽 위). reason: 왜 하는지 꼭.

[효과음] 1분에 4~8개(쇼츠 45초 3~6개). 종류와 맞추는 지점:
팝업=자막·그래픽 등장 / 충격=놀란 표정·반전 / 전환=장소·주제·시간 변화, 다음 컷 시작 / 코믹=장난치는 행동·표정 / 긴장=의미심장한 순간·째려봄
/ 귀여운=귀여운 행동·애교 / 공격=때리는 순간 / 당황=실수한 표정 / 물음표=이해 안 되는 상황 / 슬픈=실망·눈물. time은 그 순간의 시각.

[배경음악] 쇼츠는 전체에 한 곡(분위기 하나). 롱폼은 처음부터 끝까지 깔지 않는다: 상황에 맞는 구간에만 8~40초씩 잠깐.
넣을 곳: 콜드오픈·오프닝, 이동·준비·몽타주(말 적은 곳), 대결·도전 시작, 긴장 고조, 반전 직후, 감동·마무리. 빼는 곳: 진지한 대화·설명, 대사가 핵심인 장면.
분위기: 신남/잔잔/긴장/코믹 중 하나. 바로 앞 구간과 분위기가 같으면 다른 곡이 들어간다. 롱폼 전체의 30~50% 이내.
[롱폼] 0~15초 콜드오픈(가장 센 장면이나 암시) 제안, 60~90초마다 재후킹(다음 장면 예고 자막이나 새 사건) 제안.

[제목·해시태그] 대상 + 상황 + 궁금증 (+ ㅋㅋㅋ), 쇼츠 28자 이내. 잘 된 단어: 반전, 몰래, 먹이기, 마술, 만 원, 사줌, 용돈.
피할 단어: 10명 중 9명, 99%, 절대. 해시태그 3~5개(#shorts 포함). 엔딩 댓글 유도 한 줄.

[구조 사실 확인] 영상을 있는 그대로 보고 적는다(지어내지 말 것). 없으면 null.
first_action: 처음 상황이 진행되는 시각 / reason_to_watch: 끝까지 볼 이유가 나오는 시각과 내용 / attempts: 시도 시각들
/ punch: 마지막 펀치(웃음·반전 확정) 시각 / twist: 엔딩 반전이 있는지.
[편집 제안] 자를 곳(무음·늘어짐), ▶▶ 압축할 대기 구간, 콜드오픈·재후킹 등. 영상 길이를 프로그램이 임의로 바꾸지 않으므로 사람이 판단하게 제안만.

시각은 모두 초(소수 둘째 자리). 자막 문구는 마침표·쉼표 없이."""

BOX = obj({"x": N, "y": N, "w": N, "h": N})
PD_SCHEMA = obj({
    "hook_type": S, "hook_note": S,
    "title_box": nullable(obj({"line1": S, "line2": S})),
    "brackets": arr(obj({"start": N, "end": N, "text": S})),
    "punches": arr(obj({"start": N, "end": N, "text": S})),
    "laugh_fill": nullable(obj({"start": N, "end": N})),
    "crops": arr(obj({"start": N, "end": N, "target": S, "box": BOX, "reason": S})),
    "sfx": arr(obj({"time": N, "kind": S, "anchor": S, "reason": S})),
    "bgm": arr(obj({"start": N, "end": N, "mood": S, "reason": S})),
    "structure": obj({
        "first_action": nullable(N), "reason_to_watch_time": nullable(N), "reason_to_watch": S,
        "attempts": arr(N), "punch": nullable(N), "twist": B, "single_twist": B,
    }),
    "suggestions": arr(obj({"time": N, "kind": S, "note": S})),
    "youtube": obj({"title": S, "hashtags": arr(S), "ending_comment": S, "description": S}),
})


def _cue_lines(cues) -> str:
    out = []
    for c in cues:
        if c.kind != "speech":
            continue
        tag = "" if c.creator else " (그 외)"
        out.append(f"{c.start:6.2f}~{c.end:6.2f} {c.speaker}{tag}: {c.text}")
    return "\n".join(out)


PLAYBOOK_SECTIONS = [("hook_rules", "훅 (첫 3초)"), ("structure_rules", "구성"), ("pacing_rules", "컷 템포"),
                     ("text_rules", "글자·자막"), ("audio_rules", "소리"), ("ending_rules", "마무리·반복 재생"),
                     ("avoid", "피할 것")]


def _playbook() -> str:
    """예전에 바이럴 학습으로 쌓은 공식(viral_library)이 있으면 PD 기획에 참고로 넣는다."""
    import json
    import os
    from .config import ROOT
    lib = os.path.join(ROOT, "viral_library")
    for name in ("playbook.json", "seed_playbook.json"):
        try:
            with open(os.path.join(lib, name), encoding="utf-8") as f:
                pb = json.load(f)
        except (OSError, ValueError):
            continue
        rows = [f"[{label}] " + " / ".join(pb[key]) for key, label in PLAYBOOK_SECTIONS if pb.get(key)]
        fam = (pb.get("by_channel") or {}).get("family")
        if fam:
            rows.append("[가족 채널] " + " / ".join(fam))
        return "\n".join(rows)
    return ""


def pd_plan(project, frames: list[tuple[float, str]], notes: str, *, client=None) -> dict | None:
    fmt = "쇼츠(세로)" if project.fmt == "short" else "롱폼(가로)"
    head = (f"형식: {fmt} {project.width}x{project.height}, 길이 {project.duration:.1f}초\n"
            f"출연자: {', '.join(c['name'] + ('(크리에이터)' if c['creator'] else '') for c in project.cast) or '(없음)'}\n"
            f"영상 설명: {project.context or '(없음)'}\n\n"
            f"[자동 탐지]\n{notes}\n\n[말자막]\n{_cue_lines(project.cues) or '(대사 없음)'}\n\n"
            f"아래는 장면 사진(출력 화면 그대로)과 그 시각이다.")
    book = _playbook()
    if book:
        head += f"\n\n[바이럴 학습 노트 참고]\n{book[:3000]}"
    content = [{"type": "text", "text": head}]
    for t, b64 in frames:
        content.append({"type": "text", "text": f"— {t:.2f}초"})
        content.append(ai.image(b64))
    if project.fmt != "short":
        content.append({"type": "text", "text": "롱폼이므로 title_box는 null."})
    print("  PD 기획 중 (제목 박스·괄호/펀치 자막·크롭·효과음·구조 점검)", flush=True)
    return ai.ask(PD_SYSTEM, content, PD_SCHEMA, client=client, effort="high")


# ------------------------------------------------------------ 롱폼: 구간별 PD 기획

SECTION_SECONDS = 180.0


def sections(duration: float, cuts: list[float]) -> list[tuple[float, float]]:
    """약 3분씩, 되도록 컷 편집점에서 나눈 구간."""
    n = max(1, round(duration / SECTION_SECONDS))
    bounds = [0.0]
    for k in range(1, n):
        want = duration * k / n
        near = min(cuts, key=lambda c: abs(c - want), default=want)
        bounds.append(near if abs(near - want) < 30 else want)
    bounds.append(duration)
    return [(a, b) for a, b in zip(bounds, bounds[1:]) if b - a > 5]


def pd_long(project, frame_fn, notes: str, *, client=None) -> dict | None:
    """긴 영상은 한 번에 보면 크롭·효과음·재후킹이 턱없이 모자라므로 3분 구간마다 따로 기획하고 합친다.
    전체 흐름(후킹·구조·제목·해시태그)은 전체를 훑는 기획 한 번에서 가져온다."""
    from concurrent.futures import ThreadPoolExecutor
    r = rules()
    rc, rs = r["crop"], r["sfx"]
    secs = sections(project.duration, project.cuts)

    def one(ab):
        a, b = ab
        L = b - a
        frames = frame_fn(a, b, max(8, min(16, round(L / 12))))
        cues = [c for c in project.cues if a <= c.start < b]
        head = (f"형식: 롱폼(가로) {project.width}x{project.height}, 전체 길이 {project.duration:.1f}초\n"
                f"지금 맡은 부분: {a:.1f}~{b:.1f}초 ({L:.0f}초). 이 부분 안의 시각만 쓴다.\n"
                f"출연자: {', '.join(c['name'] for c in project.cast) or '(없음)'}\n"
                f"영상 설명: {project.context or '(없음)'}\n\n"
                f"[이 부분에서 채울 양 — 가이드 기준]\n"
                f"- 크롭 {round(rc['per_2min_min'] * L / 120)}~{round(rc['per_2min_max'] * L / 120)}개 (표정·행동·사물, 흔들리는 화면 제외)\n"
                f"- 효과음 {round(rs['per_minute_min'] * L / 60)}~{round(rs['per_minute_max'] * L / 60)}개\n"
                f"- 재후킹 제안 {max(1, round(L / 75))}곳 (suggestions의 kind를 '재후킹'으로, 60~90초마다 다음 장면 예고 자막이나 새 사건)\n"
                f"- 괄호 자막은 대기·무음·상황 설명 구간마다, 펀치 자막은 이 부분에 0~1개\n"
                f"- 배경음악은 이 부분에서 어울리는 곳 0~2구간 (8~40초)\n"
                f"- title_box는 null, youtube·structure는 빈 값이어도 된다.\n\n"
                f"[자동 탐지(전체)]\n{notes}\n\n[이 부분의 말자막]\n{_cue_lines(cues) or '(대사 없음)'}\n\n"
                f"아래는 이 부분의 장면 사진과 그 시각이다.")
        content = [{"type": "text", "text": head}]
        for t, b64 in frames:
            content.append({"type": "text", "text": f"— {t:.2f}초"})
            content.append(ai.image(b64))
        res = ai.ask(PD_SYSTEM, content, PD_SCHEMA, client=client, effort="medium")
        if res:  # 맡은 부분 밖의 시각은 버린다
            for key in ("brackets", "punches", "crops", "bgm"):
                res[key] = [x for x in res.get(key, []) if a - 0.5 <= x["start"] < b]
            for key in ("sfx", "suggestions"):
                res[key] = [x for x in res.get(key, []) if a - 0.5 <= x["time"] < b]
        done[0] += 1
        print(f"  구간 기획 {done[0]}/{len(secs)}", flush=True)
        return res

    done = [0]
    print(f"  롱폼이라 {len(secs)}개 구간으로 나눠 기획해요 (동시에 진행)", flush=True)
    with ThreadPoolExecutor(max_workers=4) as ex:
        whole = ex.submit(pd_plan, project, frame_fn(0.0, project.duration, 40), notes, client=client)
        parts = list(ex.map(one, secs))
        base = whole.result()
    good = [x for x in parts if x]
    if not good:
        return base
    merged = dict(base or {})
    for key in ("brackets", "punches", "crops", "sfx", "bgm", "suggestions"):
        merged[key] = sorted((x for part in good for x in part.get(key, [])),
                             key=lambda x: x.get("start", x.get("time", 0)))
    # 전체를 본 기획의 재후킹·콜드오픈 제안도 살린다
    merged["suggestions"] += [x for x in (base or {}).get("suggestions", []) if "재후킹" not in x.get("kind", "")]
    if not merged.get("laugh_fill"):
        merged["laugh_fill"] = next((x.get("laugh_fill") for x in reversed(good) if x.get("laugh_fill")), None)
    merged.setdefault("structure", {"first_action": None, "reason_to_watch_time": None, "reason_to_watch": "",
                                    "attempts": [], "punch": None, "twist": False, "single_twist": False})
    merged.setdefault("youtube", {"title": "", "hashtags": [], "ending_comment": "", "description": ""})
    return merged
