"""네이버 AI 브리핑 역설계 (글쓰기 전, AI 비용 없음).

이번 글의 메인 키워드로 사장님 컴퓨터에서 네이버 통합검색을 한 번 열어
1. 맨 위 'AI 브리핑'이 뜨는지
2. 브리핑이 요약한 핵심 항목(본문 글자)
3. 브리핑이 출처로 인용한 글들의 제목
을 읽어 글쓰기 AI에게 넘긴다 → 그 항목을 소제목·본문에서 빠짐없이 다루게 한다 (문장은 베끼지 않는다).
AI 브리핑 인용 출처 1위가 블로그이고, 인용 글의 절반은 검색 10위 밖 글이라 '구조가 맞는 글'이 인용된다.
실패하거나 브리핑이 없으면 아무것도 넘기지 않는다 (글쓰기는 그대로).
결과는 workspace/briefing.json 에 키워드별로 남긴다 (어떤 키워드에 브리핑이 뜨는지 쌓이는 자료).
"""
import json
import logging
import re
import urllib.parse
from datetime import datetime

from config import DATA_DIR

log = logging.getLogger(__name__)
SEARCH = "https://search.naver.com/search.naver?query={q}"
STORE = DATA_DIR / "briefing.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
POST_RE = re.compile(r"blog\.naver\.com/(?:PostView\.naver\?blogId=)?([A-Za-z0-9_-]+)(?:/|&(?:amp;)?logNo=)(\d{9,})")
SKIP_KINDS = ()  # 이사 회사 블로그: 모든 주제에서 읽는다

# 'AI 브리핑' 제목에서 가장 가까운 덩어리(링크 2개 이상)를 잡고, 본문 글자와 출처 링크(주소·제목)를 돌려준다
JS = r"""() => {
  const heads = [...document.querySelectorAll('body *')].filter(el => {
    const own = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').replace(/\s+/g, '');
    return /^AI브리핑/.test(own) && el.offsetWidth > 0;
  });
  if (!heads.length) return null;
  let box = heads[0];
  for (let i = 0; i < 12 && box.parentElement; i++) {
    box = box.parentElement;
    if (box.querySelectorAll('a[href]').length >= 2 && (box.innerText || '').length > 80) break;
  }
  const more = [...box.querySelectorAll('button, a')].find(b => /더보기|펼치기|전체보기/.test(b.innerText || ''));
  const links = [...box.querySelectorAll('a[href]')]
    .map(a => ({url: a.href, title: (a.innerText || a.title || '').replace(/\s+/g, ' ').trim()}))
    .filter(l => /^https?:/.test(l.url) && l.title.length >= 6);
  return {text: (box.innerText || '').replace(/[ \t]+/g, ' ').replace(/\n{2,}/g, '\n').trim().slice(0, 2500),
          links: links.slice(0, 30), more: !!more};
}"""


def _save(keyword, found):
    try:
        data = json.loads(STORE.read_text(encoding="utf-8")) if STORE.exists() else {}
    except Exception:
        data = {}
    data[keyword] = {"date": datetime.now().isoformat(timespec="minutes"), "shown": bool(found),
                     "sources": len((found or {}).get("sources", []))}
    try:
        STORE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def fetch(keyword):
    """{'text': 브리핑 요약 글자, 'sources': [{'title', 'url', 'blog'}]} 또는 None (안 뜸·실패)."""
    from playwright.sync_api import sync_playwright
    found = None
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(user_agent=UA, locale="ko-KR")
            page.goto(SEARCH.format(q=urllib.parse.quote(keyword)), wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2500)
            text = page.inner_text("body")[:3000]
            if "자동입력 방지" in text or "보안 확인" in text or "captcha" in page.url.lower():
                log.info("네이버가 자동 검색을 잠깐 막아서 AI 브리핑을 못 읽었어요.")
                return None
            raw = page.evaluate(JS)
            if raw and raw.get("more"):  # 접혀 있으면 펼쳐서 한 번 더
                try:
                    page.get_by_text(re.compile("더보기|펼치기")).first.click(timeout=3000)
                    page.wait_for_timeout(1200)
                    raw = page.evaluate(JS) or raw
                except Exception:
                    pass
            if raw and raw.get("text"):
                sources = []
                for link in raw["links"]:
                    m = POST_RE.search(link["url"])
                    if m or "blog" in link["url"] or "cafe" in link["url"] or "kin.naver" in link["url"] or not "naver.com" in link["url"]:
                        sources.append({"title": link["title"][:80], "url": link["url"], "blog": m.group(1).lower() if m else ""})
                found = {"text": raw["text"], "sources": sources[:10]}
        finally:
            browser.close()
    return found


def for_topic(topic):
    """글쓰기 전에 부른다. topic['briefing'] 에 넣을 글자 (없으면 '')."""
    if topic.get("product") or (SKIP_KINDS and str(topic.get("section", "")).startswith(SKIP_KINDS)):
        return ""
    keyword = topic.get("keyword") or ""
    if not keyword:
        return ""
    try:
        found = fetch(keyword)
    except Exception as e:
        log.info("AI 브리핑을 읽지 못했어요 (글쓰기는 그대로): %s", e.__class__.__name__)
        return ""
    _save(keyword, found)
    if not found:
        log.info("'%s' 검색에는 AI 브리핑이 없어요.", keyword)
        return ""
    titles = [s["title"] for s in found["sources"] if s["title"]]
    log.info("AI 브리핑 읽음: 요약 %s자, 출처 글 %s개", len(found["text"]), len(titles))
    return (f"[요약 글자]\n{found['text']}\n"
            + ("[출처로 인용된 글 제목]\n" + "\n".join(f"- {t}" for t in titles[:8]) if titles else ""))
