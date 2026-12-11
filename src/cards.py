"""사진이 다 떨어졌을 때 쓰는 '회사 안내 카드' (AI 비용 0원).

현장·공용 사진이 하나도 없으면 사진 없는 글이 올라갔다 (2026-12-11 확인).
그때는 회사 팩트(data/company_facts.md 에 있는 숫자만)로 카드 3장을 그려서 사진 자리에 쓴다.
- 1장: 이번 글의 제목 카드 (키워드 + 회사 이름)
- 2~3장: 이번 주제에 맞는 회사 팩트 카드
글마다 색·배치·글자가 달라서 다른 글의 카드와 같은 그림이 되지 않는다.
진짜 현장 사진이 훨씬 좋다 — 카드를 쓴 날은 텔레그램으로 사진을 넣어 달라고 알린다.
"""
import random
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS_BOLD = [r"C:\Windows\Fonts\malgunbd.ttf", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
              "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]
FONTS = [r"C:\Windows\Fonts\malgun.ttf", "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
         "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"]
COMPANY = "대구토탈홈서비스 로젠이사"
PALETTES = [((31, 58, 95), (224, 102, 43)), ((24, 74, 69), (233, 179, 60)), ((60, 45, 90), (230, 120, 90)),
            ((40, 40, 48), (90, 170, 220)), ((70, 50, 35), (210, 160, 80))]

# company_facts.md 에서 옮긴 숫자 (바뀌면 같이 고친다). 가격은 계절 규칙이 있어 보관료만 쓴다.
FACTS = {
    "보관이사": [("하루 7,000원", "직영 실내창고 보관료 (5톤 기준, 정찰제)"), ("24시간 제습", "제습기 24시간 가동, 바닥에서 약 20cm 띄워 보관"),
             ("짐 빼기·넣기 한 회사", "출고와 입고를 같은 회사가 해서 책임이 분명")],
    "포장이사": [("남자 4명 + 여자 1명", "5톤 기준 기본 투입 (여자 직원은 주방 담당)"), ("6~7시간", "5톤 기준 이사 시간 (짐 양·층수에 따라 다름)"),
             ("추가비용 없음", "방문견적 때 본 내용은 이삿날 추가비용 없음")],
    "기업이사": [("주말·야간 작업", "평일 업무를 멈추지 않고 이전"), ("확인서 3종", "여성기업·소기업·장애인기업 확인서 발급 업체"),
             ("사전 현장 실사", "인원과 일정은 현장을 보고 정함")],
    "이전설치": [("5,200벌 이상", "침대 이전설치 누적 경험"), ("분해·조립", "시스템행거·2층침대·책상세트 (붙박이장 제외)")],
    "공통": [("11년째", "대구에서 이사업 운영"), ("연 500~600건", "이사 진행 가능 규모"), ("10~15분", "무료 방문견적 소요 시간"),
           ("정직원 팀", "외주·일용 인력이 아닌 회사 정직원 중심")],
}


def _font(size, bold=True):
    for path in (FONTS_BOLD if bold else FONTS):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _wrap(d, text, font, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if d.textlength(trial, font=font) <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _group(topic):
    first = (topic.get("section") or "").split(" ")[0]
    return {"장거리이사": "포장이사"}.get(first, first)


def _card(target, big, small, palette, rng, tag=""):
    W, H = 1080, 1080
    bg, accent = palette
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    # 글마다 다른 무늬 (같은 그림이 되지 않게)
    for _ in range(rng.randint(3, 6)):
        r = rng.randint(80, 260)
        x, y = rng.randint(-100, W), rng.randint(-100, H)
        d.ellipse([x - r, y - r, x + r, y + r], outline=tuple(min(255, c + 25) for c in bg), width=rng.randint(2, 6))
    top = rng.randint(330, 420)
    d.rectangle([90, top - 40, 190, top - 28], fill=accent)
    f_big = _font(104)
    for ln in _wrap(d, big, f_big, 900)[:3]:
        d.text((90, top), ln, font=f_big, fill="white")
        top += 128
    f_small = _font(44, bold=False)
    for ln in _wrap(d, small, f_small, 900)[:3]:
        d.text((90, top + 20), ln, font=f_small, fill=(225, 232, 240))
        top += 62
    if tag:
        d.text((90, 120), tag, font=_font(38), fill=accent)
    d.text((90, H - 110), COMPANY, font=_font(40), fill="white")
    img.save(target, "JPEG", quality=92)
    return target


def make(topic, folder):
    """photos.pick 과 같은 모양의 사진 묶음 (설명 포함). 실패하면 None."""
    try:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        rng = random.Random(f"{topic.get('keyword')}{datetime.now():%Y%m%d%H%M}")
        palette = rng.choice(PALETTES)
        stamp = datetime.now().strftime("%m%d%H%M")
        group = _group(topic)
        facts = rng.sample(FACTS.get(group, []), min(2, len(FACTS.get(group, [])))) or []
        facts += rng.sample(FACTS["공통"], 3 - len(facts))
        files, desc = [], {}
        title = _card(folder / f"card_title_{stamp}.jpg", topic.get("keyword", ""), "현장에서 직접 하는 사람이 정리했어요",
                      palette, rng, tag=datetime.now().strftime("%Y년 %m월"))
        files.append(title)
        desc[title.name] = f"[안내 카드] 이번 글 제목 카드: {topic.get('keyword', '')}"
        for i, (big, small) in enumerate(facts[:2], 1):
            card = _card(folder / f"card_fact{i}_{stamp}.jpg", big, small, palette, rng, tag=topic.get("keyword", "")[:20])
            files.append(card)
            desc[card.name] = f"[안내 카드] 회사 팩트: {big} — {small} (이 팩트를 말하는 문단 바로 옆에 둔다)"
        return {"folder": folder, "region": "", "kind": "회사 안내 카드", "files": files, "shared": True,
                "descriptions": desc, "cards": True}
    except Exception:
        return None
