"""Anthropic API로 블로그 글을 만든다.

보내는 것: prompts/moving_post.md + data/company_facts.md + samples/sample_storage_post.md
          (매번 같은 부분이라 프롬프트 캐싱으로 비용을 줄인다)
          + 이번 주제 + 사진 목록 + 내부링크 후보 + 최근 글 목록
받는 것:   {"title", "body", "photo_captions", "tags", "used_facts"} JSON
"""
import json
import logging

import anthropic

import autofix
import formatter
import hooks
import history
import links
import photos
import season
from config import COMPANY_PHONE, DATA_DIR, MODEL, PROMPTS_DIR, SAMPLES_DIR

log = logging.getLogger(__name__)

# AI가 반드시 이 모양의 JSON으로만 답하게 한다
POST_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "quote": {"type": "string"},
        "body": {"type": "string"},
        "photo_captions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"file": {"type": "string"}, "caption": {"type": "string"}},
                "required": ["file", "caption"],
                "additionalProperties": False,
            },
        },
        "tags": {"type": "array", "items": {"type": "string"}},
        "used_facts": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "quote", "body", "photo_captions", "tags", "used_facts"],
    "additionalProperties": False,
}


def _read(path):
    return path.read_text(encoding="utf-8").replace("{{전화번호}}", COMPANY_PHONE)


def system_prompt():
    """매번 똑같은 부분. 글자가 하나도 안 바뀌어야 캐싱이 된다."""
    return (
        _read(PROMPTS_DIR / "moving_post.md")
        + "\n\n---\n\n# company_facts (회사 팩트 모음)\n\n"
        + _read(DATA_DIR / "company_facts.md")
        + "\n\n---\n\n# sample (기준 샘플 글)\n\n"
        + _read(SAMPLES_DIR / "sample_storage_post.md")
    )


def recent_headings(limit=5):
    """최근 미리보기 파일(output/*.md)에서 소제목을 모은다. 글이 매번 같은 모양이 되지 않게 AI에게 보여 준다."""
    from config import OUTPUT_DIR
    found = []
    for md in sorted(OUTPUT_DIR.glob("20*_*.md"), reverse=True)[:limit]:
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        found += [l[len("[소제목] "):].strip() for l in text.splitlines()
                  if l.startswith("[소제목] ") and "자주 묻는" not in l]
    return list(dict.fromkeys(found))[:25]


def recent_posts_text(limit=10):
    """최근 글의 제목과 첫 문장. AI가 이것과 다르게 쓰도록 보여준다."""
    records = history.load()[-limit:]
    if not records:
        return "(아직 없음)"
    lines = [f"- 제목: {r['title']} / 첫 문장: {r.get('opening', '')}" for r in reversed(records)]
    headings = recent_headings()
    if headings:
        lines.append("최근 5개 글의 소제목 (같은 질문, 같은 각도로 쓰지 않는다): " + " / ".join(headings))
    facts = [f for r in records[-3:] for f in r.get("facts", [])]
    if facts:
        lines.append("최근 3개 글에서 이미 쓴 회사 팩트 (이번 주제에 꼭 필요한 게 아니면 다른 팩트를 쓴다): "
                     + " / ".join(dict.fromkeys(facts)))
    return "\n".join(lines)


# 발행 전 검토에서 자주 걸린 것들. 프롬프트 파일을 사장님이 고쳐 써도 항상 지키게 여기에 둔다.
def forbidden_rule():
    """금지 표현 목록을 AI에게 미리 보여 준다. (모르고 쓰면 검사에서 글 전체가 막힌다)"""
    import checker
    _, phrases = checker.load_forbidden()
    words = [p for p in phrases if not any(c in p for c in "{}[]")]
    return ("- 아래 금지 표현은 제목, 인용구, 본문, 사진 캡션, 태그 어디에도 쓰지 않는다. "
            "부정문이나 인용(예: '무조건 싼 곳은 아닙니다')으로도 쓰지 않는다: " + ", ".join(words))


EXTRA_RULES = """추가 규칙 (꼭 지킨다)
- 제목의 끝맺는 말(마지막 두 어절, 예: '손해 봅니다')과 시작하는 틀(예: '아직도 ~하세요?')이 recent_posts 제목과 겹치지 않게 쓴다. 같은 틀이 이어지면 독자가 광고로 보고 넘긴다.
- 제목에 'N가지'를 쓰면 소제목도 '## 1. ~'부터 '## N. ~'까지 번호를 붙여 정확히 N개로 쓴다. 각 소제목이 그 기준 하나다. 자주 묻는 질문, 마무리 소제목은 번호 없이.
- 한 소제목에는 그 소제목이 묻는 이야기만 쓴다. 다른 소제목이 맡은 이야기(예: 보관 환경 소제목 안의 포장 이야기)는 그 소제목으로 옮긴다.
- 사진은 사진 설명이 그 소제목 내용과 맞는 곳에만 넣는다. 가격 이야기 소제목에 정리 모습 사진처럼 상관없는 사진은 넣지 않는다.
- 다른 업체나 컨테이너와 가격을 비교할 때는 회사 팩트의 숫자로 근거를 든다. 숫자가 없으면 '어느 쪽이 싸다'고 단정하지 말고 판단 기준만 알려 준다.
- 다른 업체나 보관 방식을 단정적으로 깎아내리지 않는다. ('~할 수 있습니다'처럼 쓴다)
- 같은 숫자 사실(예: 제습기 24시간, 바닥 20cm)은 글 전체에서 2번까지만 쓴다. FAQ 답이 본문 문장을 되풀이하지 않는다.
"""


def request_text(topic, photo_set, related=None, feedback=None):
    """이번 글마다 달라지는 부분."""
    text = (
        "이번 글 정보\n"
        f"- topic: {topic['topic']}\n"
        f"- keyword: {topic['keyword']}\n"
        f"- 서브 키워드: {', '.join(topic.get('sub_keywords') or []) or '없음'}\n"
        f"- 이 글이 답하는 단 하나의 질문: {topic['question']}\n"
        f"- title_type: {topic['title_type']}\n"
        f"- hook_type: {topic['hook_type']}\n"
        f"- 첫 3초 유형 (제목·첫 문장·대표 사진 문구): {hooks.line(topic)}\n"
        f"- 이번 글의 독자(reader): {topic.get('reader', '')} — 도입 장면·예시·계산·자주 묻는 질문을 이 사람의 상황으로\n"
        f"- variant: {topic['variant']}\n"
        f"- 회사 전화번호: {COMPANY_PHONE}\n"
        f"- 오늘: {season.describe()}\n"
        f"{winter_price_rule()}\n"
        f"{EXTRA_RULES}\n{hooks.VIEW_RULES}\n{forbidden_rule()}\n"
        f"photos\n{photos.describe(photo_set)}\n\n"
        f"related_posts\n{links.describe(related)}\n\n"
        f"recent_posts (이 제목, 첫 문장과 다르게 쓴다)\n{recent_posts_text()}\n"
    )
    if topic.get("briefing"):
        text += ("\n네이버 AI 브리핑 (이 키워드 통합검색 맨 위 요약과 그 출처 글 제목 — 네이버가 이 질문의 답으로 뽑은 항목)\n"
                 + topic["briefing"] + "\n"
                 "- 이 요약이 다루는 핵심 항목과, 출처 글 제목들에 공통으로 나오는 항목(예: 준비할 것·고르는 기준·계약 전 확인할 것)을 "
                 "이 글의 소제목과 본문에서 빠짐없이 다룬다. 소제목은 그 항목을 독자 질문 그대로, 소제목 바로 아래 첫 문장은 그 답.\n"
                 "- 브리핑·출처 글의 문장을 베끼지 않는다. 금액·숫자는 company_facts 에 있는 것만 쓴다 (다른 업체·평균 금액을 옮겨 오지 않는다).\n"
                 "- 각 항목에 우리 회사가 실제로 하는 방식(company_facts)과 현장 경험 문장을 붙여서, 출처 글보다 더 구체적인 답이 되게 한다.\n")
    if feedback:
        text += (
            "\n지난번에 쓴 글이 품질 검사에서 아래 이유로 떨어졌다. "
            "이 문제를 모두 고쳐서 처음부터 다시 써라.\n"
            + "\n".join(f"- {f}" for f in feedback)
        )
    return text


MAX_TOKENS = 64000  # 생각 + 글 전체 한도. 규칙이 많아 생각이 길어져도 끊기지 않게 넉넉히 준다


def _call(client, topic, photo_set, related, feedback, effort=None):
    output_config = {"format": {"type": "json_schema", "schema": POST_SCHEMA}}
    if effort:
        output_config["effort"] = effort
    # 오래 걸려도 끊기지 않게 스트리밍으로 받는다.
    with client.messages.stream(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": request_text(topic, photo_set, related, feedback)}],
        output_config=output_config,
    ) as stream:
        response = stream.get_final_message()
    usage = response.usage
    log.info(
        "AI 사용량: 입력 %s, 캐시 읽음 %s, 캐시 저장 %s, 출력 %s",
        usage.input_tokens, usage.cache_read_input_tokens,
        usage.cache_creation_input_tokens, usage.output_tokens,
    )
    return response


def generate(topic, photo_set, related=None, feedback=None):
    client = anthropic.Anthropic(max_retries=3)  # .env의 ANTHROPIC_API_KEY 사용, 오류 시 3회 재시도
    if "briefing" not in topic:  # 네이버 AI 브리핑 역설계 (AI 비용 없음, 글마다 한 번)
        import briefing
        topic["briefing"] = briefing.for_topic(topic)
    response = _call(client, topic, photo_set, related, feedback)
    if response.stop_reason == "max_tokens":
        # AI가 쓰기 전에 생각을 너무 길게 해서 한도를 다 쓴 경우. 생각을 줄이게 하고 한 번 더 쓴다.
        log.info("AI가 생각을 너무 길게 해서 글이 끊겼어요. 생각을 줄여서 다시 씁니다.")
        response = _call(client, topic, photo_set, related, feedback, effort="medium")
    if response.stop_reason == "refusal":
        raise RuntimeError("AI가 글쓰기를 거절했어요.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("AI가 생각과 글쓰기에 글자 한도를 다 써서 글이 중간에 끊겼어요.")

    text = next(b.text for b in response.content if b.type == "text")
    post = json.loads(text)
    post["title"] = formatter.sanitize(post["title"])
    post["quote"] = formatter.sanitize(post.get("quote", ""))
    post["photo_captions"] = {c["file"]: formatter.sanitize(c["caption"]) for c in post["photo_captions"]}
    post["tags"] = [t.replace(" ", "").lstrip("#") for t in post["tags"] if t.strip()]
    for note in autofix.fix(post, photo_set):
        log.info("자동 수정: %s", note)
    return post


REVISE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "제목을 바꿔야 하면 새 제목, 아니면 빈 글자"},
        "edits": {"type": "array", "items": {"type": "object", "properties": {
            "find": {"type": "string", "description": "본문에 있는 그대로의 글자 (한 문장~한 문단, 정확히 복사)"},
            "replace": {"type": "string", "description": "바꿀 글자 (지우려면 빈 글자)"}},
            "required": ["find", "replace"], "additionalProperties": False}},
    },
    "required": ["title", "edits"],
    "additionalProperties": False,
}


def revise(post, topic, problems):
    """글 전체를 다시 쓰지 않고 지적받은 곳만 고친다 (전체 다시 쓰기의 약 1/5 비용, 잘 된 부분은 그대로).
    돌려주는 값: (고친 글, 고친 곳 수)"""
    client = anthropic.Anthropic(max_retries=2)
    facts = _read(DATA_DIR / "company_facts.md")
    content = (
        f"제목: {post['title']}\n\n본문:\n{post['body']}\n\n회사 팩트 (숫자·사실은 이것만):\n{facts}\n\n"
        f"메인 키워드: {topic['keyword']} / 서브 키워드: {', '.join(topic.get('sub_keywords') or [])}\n\n"
        "고칠 점:\n" + "\n".join(f"- {p}" for p in problems) + "\n\n"
        "규칙: 고칠 점에 해당하는 문장만 바꾼다. 나머지 문장은 한 글자도 건드리지 않는다.\n"
        "- 분량이 모자라면 해당 소제목 끝 문장을 find 로 잡고, 그 뒤에 회사 팩트 근거가 있는 현장 이야기 1~3문장을 덧붙인다.\n"
        "- 분량이 넘치면 궁금증·의심·반박에 속하지 않는 문장을 지운다.\n"
        "- 회사 팩트에 없는 숫자·사례·서비스는 쓰지 않는다. 전화번호 줄은 지우지 않는다.\n"
        "- [사진 위치] 고칠 점: 그 [사진:파일] 줄을 사진 설명과 맞는 소제목 아래로 옮긴다 (원래 자리의 줄을 지우는 edit 하나 + 맞는 소제목 바로 아래에 넣는 edit 하나). "
        "맞는 곳이 없으면 그 줄만 지운다. 그 밖의 [사진:...] 줄은 건드리지 않는다.\n"
        "- [반복] 고칠 점: 같은 내용이 되풀이된 곳 중 덜 중요한 곳을 새 정보(회사 팩트의 다른 사실)로 바꾸거나 지운다.\n"
        "- [주제 섞임] 고칠 점: 다른 소제목 이야기를 그 소제목으로 옮기거나 지운다.\n"
        "- find 는 본문에 있는 그대로(띄어쓰기·기호 포함) 복사한다.")
    with client.messages.stream(model=MODEL, max_tokens=12000, messages=[{"role": "user", "content": content}],
                                output_config={"format": {"type": "json_schema", "schema": REVISE_SCHEMA},
                                               "effort": "medium"}) as stream:
        response = stream.get_final_message()
    data = json.loads(next(b.text for b in response.content if b.type == "text"))
    body, done = post["body"], 0
    for edit in data.get("edits", []):
        if edit["find"] and edit["find"] in body:
            body = body.replace(edit["find"], edit["replace"], 1)
            done += 1
    new = {**post, "body": body}
    if data.get("title"):
        new["title"] = formatter.sanitize(data["title"])
    for note in autofix.fix(new, None):
        log.info("자동 수정: %s", note)
    log.info("부분 수정 %s곳 (요청 %s곳)", done, len(data.get("edits", [])))
    return new, done


def winter_price_rule():
    """겨울 성수기(12~2월)에는 포장이사 기본 금액 140만 원을 쓰지 않는다 (회사 팩트·품질 검사와 같은 규칙).
    글쓰기 안내의 예시에 140만 원이 많아서, 겨울에는 미리 분명히 알려 준다."""
    from datetime import date
    if season.season_of(date.today().month) != "겨울":
        return ""
    return ("- 지금은 겨울 성수기(12월~2월)다: 포장이사 기본 금액 '140만 원'을 제목·인용구·본문·태그 어디에도 쓰지 않는다 "
            "(안내 예시에 140만 원이 있어도 이번 글에서는 쓰지 않는다). 금액이 궁금한 독자에게는 '겨울 성수기에는 날짜·층수·짐 양을 보고 "
            "방문견적(무료, 10분에서 15분)으로 정확한 금액을 안내한다'로 답하고, 금액을 정하는 기준(톤수, 층수, 엘리베이터, 짐 양, 날짜)을 "
            "숫자 대신 구체적인 예로 설명한다. 이사비용 글이면 '왜 집마다 금액이 다른지'를 기준 중심으로 쓴다.")
