"""공사 계약 추적 → 준공 전에 이사 일감을 먼저 잡는다.
대구·경북 기관의 리모델링·환경개선·공간재구조화·석면·내진 등 '건물 공사' 계약이 체결되면
 1) 그 기관을 '이전예정' 편지 대상에 넣고 (공사 전 집기 반출 → 보관 → 준공 후 재배치)
 2) 준공 45일 전에 텔레그램으로 '지금 전화' 알림
 3) 공사를 딴 시공사(원도급사) 목록을 엑셀로 → 이사·보관 협력업체로 인사
기록: data/projects.json, 처음 한 번은 지난 6개월을 2개월씩 나눠 받음(data/projects_backfill.json)."""
import logging
import re
from datetime import date, datetime, timedelta

import g2b
import rules as R
import store
from config import DATA, OUTPUT

log = logging.getLogger(__name__)
STORE = DATA / "projects.json"
BACKFILL = DATA / "projects_backfill.json"
KWS = ["리모델링", "환경개선", "공간재구조화", "공간혁신", "그린스마트", "석면", "내진보강", "증축", "개보수"]
BUILDING = re.compile(r"학교|초등|중학|고등|유치원|청사|센터|도서관|병원|의료원|회관|관사|사무실|사무소|본관|별관|교사|강당|"
                      r"기숙사|행정|복지관|박물관|보건소|주민|연구원|소방서|경찰|교육청|대학|캠퍼스|건물|동\b|실\b|층")
NOT_BUILDING = re.compile(r"하천|도로|상수도|하수|교량|산림|임도|농로|배수로|저수지|소하천|가로|공원|정비사업|관로|"
                          r"제방|양수장|배수장|어항|항만|철도|터널|가로등|보도|주차장 조성|운동장 인조|태양광")
MINE = ("로젠", "티에이치에스", "THS")
DATE_RE = re.compile(r"(20\d\d)[-./]?(\d\d)[-./]?(\d\d)")
REMIND_DAYS = 45


def _date(v):
    m = DATE_RE.search(str(v or ""))
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def finish_date(item, signed):
    """준공(완료) 예정일. 필드 이름이 서비스마다 달라서 'cmplt·end·fnsh' 들어간 날짜 칸을 찾는다.
    없으면 계약일 + 4개월 (추정)."""
    best = None
    for k, v in item.items():
        if re.search(r"cmplt|cmpl|fnsh|EndDate|endDate|EndDt|prdEnd", str(k), re.I):
            d = _date(v)
            if d and (not signed or d > signed) and (not best or d > best):
                best = d
    if best:
        return best, False
    return (signed or date.today()) + timedelta(days=120), True


def is_building_work(title):
    t = title or ""
    return bool(BUILDING.search(t)) and not NOT_BUILDING.search(t)


def load():
    return store.load_json(STORE, {})[0]


def fetch(start, end, rules):
    """기간 안 대구·경북 건물 공사 계약."""
    items, errors = g2b.collect_contracts(start, end, KWS, kinds=("공사",))
    if items:
        log.info("공사 계약 필드: %s", ", ".join(sorted(k for k in items[0] if not str(k).startswith("_"))))
    out, keys = [], set()
    for it in items:
        c = R.normalize(it)
        c["지역"] = c["_region"] = R.region_of(c, rules)
        if not c["_region"] or c["_key"] in keys or not is_building_work(c["제목"]):
            continue
        keys.add(c["_key"])
        signed = _date(c.get("공고일"))
        fin, guess = finish_date(it, signed)
        c["_signed"], c["_finish"], c["_guess"] = signed, fin, guess
        out.append(c)
    return out, errors


def update(found):
    """반환: 새 공사 목록(dict)."""
    db = load()
    today = date.today()
    new = []
    for c in found:
        if c["_finish"] < today:
            continue  # 이미 끝난 공사
        if c["_key"] in db:
            continue
        org = (c.get("수요기관") or c.get("공고기관") or "").strip()
        builder = (c.get("계약업체") or "").strip()
        if not org or any(x in builder for x in MINE):
            continue
        amt = c.get("낙찰금액") or c.get("금액") or 0
        rec = {"기관": org, "공사명": (c.get("제목") or "")[:80], "계약일": (c["_signed"] or today).isoformat(),
               "준공": c["_finish"].isoformat(), "준공추정": c["_guess"], "금액": f"{round(amt / 10000):,}만원" if amt else "",
               "시공사": builder, "지역": c.get("지역", ""), "담당": c.get("담당자", ""), "부서": c.get("담당부서", ""),
               "전화": "" if "*" in (c.get("담당전화") or "") else c.get("담당전화", ""), "링크": c.get("링크", ""),
               "알림": "", "첫발견": today.isoformat()}
        db[c["_key"]] = rec
        new.append(rec)
    cut = (today - timedelta(days=60)).isoformat()
    db = {k: v for k, v in db.items() if v.get("준공", "") >= cut}
    store.save_json(STORE, db, indent=0)
    return new


def reminders():
    """준공 45일 이내로 들어온 공사 (한 번만). 반환: 목록."""
    db = load()
    today = date.today()
    due = []
    for v in db.values():
        fin = _date(v.get("준공"))
        if fin and 0 <= (fin - today).days <= REMIND_DAYS and not v.get("알림"):
            v["알림"] = today.isoformat()
            due.append(v)
    if due:
        store.save_json(STORE, db, indent=0)
    return sorted(due, key=lambda v: v["준공"])


def backfill(rules, months=6, step=2):
    """처음 한 번: 지난 6개월 공사 계약 (아직 준공 전인 것). 한도에 걸리면 다음 실행 때 이어서."""
    st = store.load_json(BACKFILL, {"done": 0})[0]
    found, errs = [], []
    while st["done"] < months:
        now = datetime.now()
        end = now - timedelta(days=30 * st["done"])
        start = now - timedelta(days=30 * min(st["done"] + step, months))
        try:
            got, e = fetch(start, end, rules)
        except g2b.ApiError as ex:
            got, e = [], [str(ex)]
        if any("LIMITED" in x.upper() or "429" in x for x in e):
            errs += e
            break
        found += got
        st["done"] = min(st["done"] + step, months)
        store.save_json(BACKFILL, st)
    return found, st["done"], errs


FACILITY = re.compile(r"((?:[가-힣A-Za-z0-9]+동\s)?[가-힣A-Za-z0-9]{2,}(?:초등학교|중학교|고등학교|학교|도서관|복지관|행정복지센터|센터|보건소|박물관|회관|유치원|의료원))")


def facility(org, title):
    """'경상북도 구미시' + '구미시립도서관 석면 해체' → '구미시립도서관' (편지는 공사하는 그 시설로)."""
    m = FACILITY.search(title or "")
    if m and "".join(m[1].split()) not in "".join((org or "").split()):
        return m[1]
    return org


def to_prospects(new):
    """새 공사 기관을 '이전예정' 편지 대상으로."""
    import prospects
    recs = [{"출처": "공사계약", "점수": 60, "지역": n["지역"], "수요기관": facility(n["기관"], n["공사명"]),
             "제목": f'{n["공사명"]} (준공 {n["준공"][:7]}{" 추정" if n["준공추정"] else ""})',
             "담당자": n["담당"], "담당전화": n["전화"], "이유": "이전 공사계약"} for n in new]
    return prospects.update(recs)


def write_excel():
    from openpyxl import Workbook
    from report import _sheet
    rows = sorted(load().values(), key=lambda v: v.get("준공", ""))
    wb = Workbook()
    wb.active.title = "진행중 공사(준공순)"
    _sheet(wb.active, rows, ["준공", "준공추정", "기관", "공사명", "금액", "시공사", "지역", "부서", "담당", "전화", "계약일", "알림", "링크"])
    by = {}
    for v in rows:
        b = v.get("시공사") or "(업체명 없음)"
        g = by.setdefault(b, {"시공사": b, "공사 수": 0, "지역": set(), "공사": []})
        g["공사 수"] += 1
        g["지역"].add(v.get("지역", ""))
        g["공사"].append(f'{v["기관"]} {v["공사명"][:20]}(준공 {v["준공"][:7]})')
    brows = [{"시공사": g["시공사"], "공사 수": g["공사 수"], "지역": ", ".join(sorted(x for x in g["지역"] if x)),
              "진행 공사": " / ".join(g["공사"][:5])} for g in sorted(by.values(), key=lambda g: -g["공사 수"])]
    _sheet(wb.create_sheet("원도급사(협력 영업)"), brows, ["시공사", "공사 수", "지역", "진행 공사"])
    path = OUTPUT / "공사추적.xlsx"
    wb.save(path)
    return path


def run(rules, days):
    """매일 추적에서 호출. 반환: (텔레그램 줄 목록, 새 이전예정 기관 수)."""
    msg = []
    found, errs = [], []
    try:
        got, e = fetch(datetime.now() - timedelta(days=max(days, 2)), datetime.now(), rules)
        found += got
        errs += e
    except g2b.ApiError as ex:
        errs.append(str(ex))
    b_found, b_done, b_err = backfill(rules)
    found += b_found
    new = update(found)
    pro = to_prospects(new) if new else 0
    if new:
        msg.append(f"\n🏗 건물 공사 계약 새로 {len(new)}건 → 준공 전 이사 대상, '이전예정' 편지 {pro}곳 준비")
        for n in sorted(new, key=lambda v: v["준공"])[:6]:
            msg.append(f'  · {n["기관"]} {n["공사명"][:28]} / 준공 {n["준공"]}{"(추정)" if n["준공추정"] else ""}'
                       f'{" / 시공 " + n["시공사"] if n["시공사"] else ""}')
    if b_done < 6:
        msg.append(f"  (지난 6개월 공사 계약 받는 중: {b_done}/6개월 → 내일 이어서)")
    for v in reminders():
        msg.append(f'\n📞 준공 {v["준공"]} D-{(_date(v["준공"]) - date.today()).days}: {v["기관"]} {v["공사명"][:28]}'
                   f'\n  → 지금 전화: {v["부서"]} {v["담당"]} {v["전화"] or "(전화 없음: 기관 대표번호)"}'
                   f'\n  "준공 뒤 집기 재배치·이사 견적 업체로 불러 주세요"'
                   + (f' / 시공사 {v["시공사"]}에도 협력 인사' if v.get("시공사") else ""))
    try:
        write_excel()
    except Exception as ex:
        log.warning("공사추적 엑셀 건너뜀: %s", ex)
    return msg, pro, errs
