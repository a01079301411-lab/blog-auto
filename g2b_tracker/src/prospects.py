"""이전 예정 기관 목록 (data/prospects.json).
매일 추적에서 '앞으로 이사·집기 이전이 생길' 대구·경북 기관을 모은다:
발주계획·사전규격·입찰공고·학교장터 중 이사 직접 발주, 이전·개청, 리모델링·공간재구조화 등 선행공사.
이 기관들은 우편 DM '이전예정' 묶음으로 가장 먼저, 전용 편지(우편DM_이전예정_*.pdf)로 보낸다.
+ 다른 업체와 이사·이전 계약을 맺은 대구·경북 기관(공고 없는 수의 포함)은 종류='계약' →
  '계약기관' 묶음, 전용 편지(우편DM_계약기관_*.pdf: 다음 견적 때 불러 달라). 새 계약이 또 잡히면 다시 보낸다."""
import re
from datetime import date, timedelta

import store
from config import DATA

STORE = DATA / "prospects.json"
KEEP_DAYS = 365
SRC = ("발주계획", "사전규격", "입찰공고", "학교장터", "공사계약", "예산")


def _name(n):
    return "".join((n or "").split())


def load():
    db = store.load_json(STORE, {})[0]
    return {k: v for k, v in db.items() if v.get("종류") != "계약" or real_job(v.get("기관"), v.get("사업"))}


# '이사·이전'이라는 글자만 겹치고 실제 이사 일감이 아닌 계약 (편지를 보내지 않는다)
NOT_JOB = re.compile(r"대표이사|이사회|이사장(?!비)|이사리(?!모델링)|기술지도|건축기획|택배함|기념식|석축|경영실적|사격장|공청방송"
                     r"|영덕동|거제 상주사무실")  # 뒤의 둘은 다른 지역 일인데 지명이 겹친 것


def real_job(org, title):
    return _name(org) != "조달청" and not NOT_JOB.search(title or "")  # 조달청은 대신 계약해 준 곳이라 이사한 기관이 아님


MINE = ("로젠", "티에이치에스", "THS")


def update_contracts(moves):
    """이사·이전 계약 체결 기관(다른 업체가 따 간 곳). 반환: 새로 들어온(또는 새 계약이 생긴) 기관 수."""
    db = load()
    today = date.today().isoformat()
    new = 0
    for m in moves:
        if any(x in (m.get("계약업체") or "") for x in MINE):
            continue  # 우리가 딴 건
        org = (m.get("수요기관") or m.get("공고기관") or "").strip()
        region = m.get("지역", "")
        if not org or not region or region in ("타지역", "전국 공고") or not real_job(org, m.get("제목")):
            continue
        key = _name(org)
        cur = db.get(key)
        if cur and cur.get("종류", "예정") != "계약":
            continue  # 이전 예정 기관이면 그쪽 편지가 우선
        day = (m.get("공고일") or "")[:10] or today
        fresh = (date.today() - timedelta(days=60)).isoformat()
        if not cur:
            new += 1
            cur = db[key] = {"기관": org, "첫발견": today, "종류": "계약", "계약일": ""}
        elif day > cur.get("계약일", "") and day >= fresh:
            new += 1  # 예전에 한 기관이 최근 또 계약 → 다시 보낼 대상
        if day > cur.get("계약일", ""):
            amt = m.get("낙찰금액") or m.get("금액") or 0
            cur.update({"사업": (m.get("제목") or "")[:80], "계약일": day, "업체": (m.get("계약업체") or "")[:30],
                        "금액": f"{round(amt / 10000):,}만원" if amt else "", "방법": m.get("계약방법", "")})
        cur.update({"출처": "계약", "최근": today, "지역": region, "점수": cur.get("점수", 0),
                    "담당": m.get("담당자", "") or cur.get("담당", ""),
                    "부서": m.get("담당부서", "") or cur.get("부서", ""),
                    "전화": (m.get("담당전화", "") if "*" not in (m.get("담당전화") or "") else "") or cur.get("전화", "")})
    store.save_json(STORE, db, indent=0)
    return new


def update(recs):
    """오늘 추적 결과에서 이전 예정 기관을 쌓는다. 반환: 새로 들어온 기관 수."""
    db = load()
    today = date.today().isoformat()
    new = 0
    for r in recs:
        if r.get("출처") not in SRC or r.get("점수", 0) < 40:
            continue
        if r.get("_license_ok") and "직접수요" not in r.get("이유", "") and "이전" not in r.get("이유", ""):
            continue  # 7605 일반 운송(우편·혈액 등)은 이사 아님
        region = r.get("지역", "")
        if not region or region in ("타지역", "전국 공고", "대구경북(이름일치)"):
            continue
        org = (r.get("수요기관") or r.get("공고기관") or "").strip()
        if not org:
            continue
        key = _name(org)
        cur = db.get(key)
        if not cur or cur.get("종류") == "계약":
            new += 1
            cur = db[key] = {"기관": org, "첫발견": today, "종류": "예정"}
        cur.update({"사업": (r.get("제목") or "")[:80], "출처": r.get("출처", ""), "최근": today,
                    "담당": r.get("담당자", "") or cur.get("담당", ""), "전화": r.get("담당전화", "") or cur.get("전화", ""),
                    "지역": region, "점수": max(r.get("점수", 0), cur.get("점수", 0))})
    cut = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    db = {k: v for k, v in db.items() if v.get("최근", "") >= cut}
    store.save_json(STORE, db, indent=0)
    return new


def _core(name):
    """'대구광역시교육청 대구고등학교' → '대구고등학교' 처럼 맨 끝 기관명."""
    parts = (name or "").split()
    return _name(parts[-1] if parts else name)


SUFFIX = ("행정실", "총무과", "총무팀", "총무구매팀", "관장님", "회계과", "재무과", "총무담당", "담당")


def _place(name):
    """'경상북도 구미시' → '구미시' 처럼 이름 속 시·군 (주소와 맞는지 확인용)."""
    for w in re.findall(r"[가-힣]+", name or ""):
        m = re.fullmatch(r"(?:경상북도)?([가-힣]{2,3}?)(?:시|군)?(?:교육지원청|교육청)", w) or re.fullmatch(r"([가-힣]{2,3})(?:시|군)", w)
        if m and m.group(1) not in ("광역", "대구", "경상북도", "경상북"):
            return m.group(1)
    return ""


def find_row(org, index):
    """기관 이름에 맞는 주소 행. 엉뚱한 곳에 편지가 가지 않게, 확실할 때만 돌려준다 (아니면 None → '주소필요').
    index: {다듬은 이름: [행, ...]}"""
    full = index.get("=" + _name(org))  # dm_prospect_addr.csv 의 '기관명' 과 똑같으면 그 주소
    if full:
        return full[-1]
    core, daegu = _core(org), "대구" in org
    place = _place(org)

    def ok(row):
        addr = row.get("기본주소") or ""
        if daegu and not addr.startswith("대구"):
            return False
        if "경상북도" in org and addr.startswith("대구") and "군위" not in addr:
            return False
        return not place or place in addr or not addr.startswith("경상북도")

    names = [core]
    if core.endswith(("시", "군", "구")):  # 지자체: '구미시' → '구미시청'
        names = [core + "청"] + (["대구" + core + "청"] if daegu else [])
    if daegu and not core.startswith("대구"):
        names.append("대구" + core)
    elif core.startswith("대구") and len(core) > 5:
        names.append(core[2:])
    for n in names:
        rows = [r for r in index.get(n, []) if ok(r)]
        if len({_name(r["기본주소"]) for r in rows}) == 1:
            return rows[0]
    return None


def match(addr_rows, exclude=()):
    """주소록 행(받는분·주소)과 이전 예정·계약 기관을 이름으로 맞춘다. 반환 [(기관 dict, 주소행 or None)]."""
    index = {}
    for row in addr_rows:
        n = _name(row["받는분"])
        for suf in SUFFIX:
            n = n.replace(suf, "")
        if (row.get("기본주소") or "").strip():
            index.setdefault(n, []).append(row)
            if row.get("기관명"):
                index.setdefault("=" + _name(row["기관명"]), []).append(row)
    return [(p, find_row(p["기관"], index))
            for p in sorted(load().values(), key=lambda x: (-x.get("점수", 0), x.get("기관", "")))
            if _name(p["기관"]) not in exclude]
