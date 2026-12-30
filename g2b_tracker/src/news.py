"""이전·공사 계획 뉴스 감시 (구글 뉴스 RSS, 키 필요 없음).
교육청 공간재구조화·그린스마트 대상학교 선정, 청사·센터 이전, 공공기관 지방이전 같은 기사를
하루 한 번 모아 새 기사만 텔레그램으로. 기록: data/news_seen.json"""
import logging
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

import store
from config import DATA

log = logging.getLogger(__name__)
SEEN = DATA / "news_seen.json"
QUERIES = [
    "공간재구조화 대상학교 대구", "공간재구조화 대상학교 경북", "그린스마트 미래학교 선정 대구", "그린스마트 미래학교 선정 경북",
    "교육환경개선 대상 학교 대구", "교육환경개선 학교 경북교육청", "청사 이전 대구", "청사 이전 경북",
    "신청사 입주 대구", "신청사 입주 경북", "공공기관 이전 대구 2027", "사무실 이전 대구 개청", "리모델링 휴관 대구 도서관",
    "리모델링 임시청사 경북",
]
MUST = re.compile(r"대구|경북|경상북도|포항|경주|구미|경산|칠곡|안동|김천|영천|상주|문경|영주|고령|성주|청도|의성|군위|달성")
WANT = re.compile(r"이전|이사|입주|개청|개관|개소|리모델링|공간재구조화|공간혁신|그린스마트|환경개선|신축|증축|임시청사|휴관|선정")
DROP = re.compile(r"아파트|분양|주가|증시|부동산 시세|이전투구|정권 이전|이전 정부|대표이사|이사회")


def _rss(q):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q + " when:14d", "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
    r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            when = None
        out.append({"제목": title, "링크": link, "날짜": when})
    return out


def run(limit=8):
    """반환: 텔레그램 줄 목록. 하루 한 번만 (같은 날 두 번 돌리면 빈 목록)."""
    seen, _ = store.load_json(SEEN, {"links": [], "titles": [], "day": ""})
    today = datetime.now().strftime("%Y-%m-%d")
    if seen.get("day") == today:
        return []
    links, titles = set(seen.get("links", [])), set(seen.get("titles", []))
    cut = datetime.now(timezone.utc) - timedelta(days=14)
    new = []
    for q in QUERIES:
        try:
            items = _rss(q)
        except Exception as e:  # 뉴스가 안 돼도 추적은 계속
            log.warning("뉴스 %s: %s", q, e)
            continue
        for it in items:
            t = re.sub(r"\s+-\s+[^-]+$", "", it["제목"])  # ' - 언론사' 떼기
            key = re.sub(r"\W", "", t)[:40]
            if it["링크"] in links or key in titles:
                continue
            links.add(it["링크"])
            titles.add(key)
            if it["날짜"] and it["날짜"] < cut:
                continue
            if MUST.search(t) and WANT.search(t) and not DROP.search(t):
                new.append((it["날짜"] or datetime.now(timezone.utc), t, it["링크"]))
    store.save_json(SEEN, {"links": sorted(links)[-3000:], "titles": sorted(titles)[-3000:], "day": today})
    if not new:
        return []
    new.sort(reverse=True)
    msg = [f"\n📰 이전·공사 계획 기사 새로 {len(new)}건 (기관 이름이 나오면 그 기관이 다음 영업 대상)"]
    for d, t, link in new[:limit]:
        msg.append(f"  · {d:%m-%d} {t[:60]}\n    {link}")
    return msg
