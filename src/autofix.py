"""AI가 자주 틀리는 것 중 프로그램이 확실하게 고칠 수 있는 것은 다시 쓰게 하지 않고 바로 고친다.

- 목록에 없는 사진 이름 → 이름이 가장 비슷한 안 쓴 사진으로 바꾸거나, 없으면 뺀다
- 지금 계절과 안 맞는 말(10월의 장마 등) → 계절 없는 말로 바꾼다
- 마무리에 전화번호가 없으면 → 마지막 줄에 회사 이름과 전화번호를 붙인다
- 본문 가운데에 연락 유도가 없으면 → 두 번째 소제목의 첫 문단 뒤에 넣는다
- 과장 금지 표현(무조건, 100% 보장 등) → 뜻이 같은 순한 말로 바꾼다 (이것 하나 때문에 발행이 멈추지 않게)
"""
import difflib
import re

import checker
import season
from config import COMPANY_PHONE

# 계절 말 → 계절과 상관없는 말
SEASON_SWAP = {
    "장마철": "습한 날", "장마": "습한 날씨", "폭염": "더위", "무더위": "더위", "열대야": "더운 밤",
    "한여름": "여름", "한파": "추위", "한겨울": "겨울", "폭설": "눈 오는 날", "혹한": "추위",
    "동파": "배관 얼음", "벚꽃": "봄꽃", "황사": "미세먼지",
}
# 과장 금지 표현 → 바꿀 말 (긴 말부터 바꾼다. data/forbidden.md 의 과장·단정 표현과 맞춘다)
EXAGGERATION_SWAP = {
    "무조건적으로": "덮어놓고", "무조건적인": "덮어놓은", "무조건": "꼭",
    "100% 보장": "확실한 약속", "100%보장": "확실한 약속",
    "절대 안전": "안전하게", "곰팡이 절대": "곰팡이 걱정",
    "최저가 보장": "합리적인 가격", "지금 바로 전화": "편하게 전화",
}
COMPANY_LINE = "대구토탈홈서비스 로젠이사 전화 상담 {phone}"
MIDDLE_CTA = "방문견적은 무료이고 보통 10분에서 15분이면 끝납니다.\n전화 상담 {phone}"


def _fix_photos(post, photo_set, notes):
    allowed = [p.name for p in photo_set["files"]] if photo_set else []
    used = set(checker.PHOTO_RE.findall(post["body"])) & set(allowed)

    def swap(match):
        name = match.group(1).strip()
        if name in allowed:
            return match.group(0)
        spare = [a for a in allowed if a not in used]
        best = difflib.get_close_matches(name, spare, n=1, cutoff=0.6)
        if best:
            used.add(best[0])
            notes.append(f"목록에 없는 사진 {name} → {best[0]}")
            return f"[사진:{best[0]}]"
        notes.append(f"목록에 없는 사진 {name} 을 뺐어요")
        return ""

    post["body"] = checker.PHOTO_RE.sub(swap, post["body"])


def _fix_exaggeration(post, notes):
    found = []
    for word in sorted(EXAGGERATION_SWAP, key=len, reverse=True):
        new = EXAGGERATION_SWAP[word]
        hit = False
        for key in ("title", "quote", "body"):
            if word in post.get(key, ""):
                post[key] = post[key].replace(word, new)
                hit = True
        captions = post.get("photo_captions") or {}
        if any(word in c for c in captions.values()):
            post["photo_captions"] = {f: c.replace(word, new) for f, c in captions.items()}
            hit = True
        if any(word in t for t in post.get("tags", [])):
            post["tags"] = [t for t in post["tags"] if word not in t]
            hit = True
        if hit:
            found.append(f"{word} → {new}")
    if found:
        notes.append("과장 표현 바꿈: " + ", ".join(found))


def _fix_season(post, notes):
    words = season.out_of_season(" ".join([post["title"], post.get("quote", ""), post["body"], " ".join(post["tags"])]))
    if not words:
        return
    for word in sorted(words, key=len, reverse=True):
        for w in sorted((k for k in SEASON_SWAP if word in k or k in word), key=len, reverse=True):
            for key in ("title", "quote", "body"):
                post[key] = post.get(key, "").replace(w, SEASON_SWAP[w])
            post["photo_captions"] = {f: c.replace(w, SEASON_SWAP[w]) for f, c in post["photo_captions"].items()}
    post["tags"] = [t for t in post["tags"] if not season.out_of_season(t)]
    notes.append("계절 안 맞는 말 바꿈: " + ", ".join(words))


def _fix_phone(post, notes):
    if not COMPANY_PHONE:
        return
    lines = checker._text_lines(post["body"])
    if COMPANY_PHONE not in "\n".join(lines[-15:]):
        post["body"] = post["body"].rstrip() + "\n\n" + COMPANY_LINE.format(phone=COMPANY_PHONE)
        notes.append("마무리에 전화번호를 붙였어요")
    if checker._has_middle_cta(post["body"], None):
        return
    body = post["body"].splitlines()
    headings = [i for i, l in enumerate(body) if l.strip().startswith("#")]
    start = headings[1] if len(headings) > 1 else len(body) // 2
    at = next((i for i in range(start + 1, len(body)) if not body[i].strip() and body[i - 1].strip()
               and not body[i - 1].strip().startswith(("#", "["))), None)
    if at is None:
        return
    body[at:at] = ["", *MIDDLE_CTA.format(phone=COMPANY_PHONE).splitlines()]
    post["body"] = "\n".join(body)
    notes.append("본문 가운데에 연락 유도를 넣었어요")


WINTER_PRICE_RE = re.compile(r"140\s*만\s*원?")
WINTER_PRICE_LINE = "겨울 성수기(12월에서 2월)에는 기본 금액이 따로 적용되지 않아서, 날짜와 층수, 짐 양을 보고 방문견적으로 정확한 금액을 안내합니다."


def _fix_winter_price(post, notes):
    """겨울 성수기에는 140만 원을 쓰면 발행이 막힌다 → 그 줄을 겨울 견적 안내로 바꾼다 (다시 쓰게 하지 않고)."""
    from datetime import date
    if season.season_of(date.today().month) != "겨울":
        return
    changed = False
    lines, replaced = [], False
    for line in post["body"].splitlines():
        if WINTER_PRICE_RE.search(line) and not line.strip().startswith(("#", "[")):
            changed = True
            if not replaced:  # 첫 줄만 안내 문장으로, 나머지 줄은 지운다 (같은 말 반복 방지)
                lines.append(WINTER_PRICE_LINE)
                replaced = True
            continue
        if WINTER_PRICE_RE.search(line):  # 소제목 등: 금액만 빼기
            line = WINTER_PRICE_RE.sub("견적 금액", line)
            changed = True
        lines.append(line)
    post["body"] = "\n".join(lines)
    for key in ("title", "quote"):
        if WINTER_PRICE_RE.search(post.get(key) or ""):
            post[key] = WINTER_PRICE_RE.sub("겨울 견적", post[key])
            changed = True
    before = len(post["tags"])
    post["tags"] = [t for t in post["tags"] if not WINTER_PRICE_RE.search(t)]
    changed = changed or len(post["tags"]) != before
    if changed:
        notes.append("겨울 성수기라 140만 원을 겨울 견적 안내로 바꿨어요")


def fix(post, photo_set):
    """고친 내용 목록을 돌려준다. post는 그 자리에서 고친다."""
    notes = []
    _fix_photos(post, photo_set, notes)
    _fix_season(post, notes)
    _fix_winter_price(post, notes)
    _fix_exaggeration(post, notes)
    _fix_phone(post, notes)
    return notes
