"""지자체 예산 감시 (지방재정365 '세부사업별 세출현황' QWGJK).
대구·경북 시·군·구 예산에 '청사 이전·리모델링·환경개선·센터 건립' 같은 세부사업이 새로 잡히면
그 기관이 6~12개월 안에 이사·집기 이전을 한다 → 텔레그램 + output/예산_이전사업.xlsx.
키: www.lofin365.go.kr 회원가입 → 마이페이지 → 인증키 발급 → .env 의 LOFIN_KEY (19_예산키넣기.bat)
한 달에 한 번만 조회 (data/budget_seen.json)."""
import logging
import os
import re
import ssl
import time
from datetime import date, timedelta

import requests
from requests.adapters import HTTPAdapter

import store
from config import DATA, OUTPUT

log = logging.getLogger(__name__)
URL = "https://www.lofin365.go.kr/lf/hub/QWGJK"
SEEN = DATA / "budget_seen.json"
# 자치단체 코드 (지방재정365 laf_cd). 시·도 본청 + 대구 9개 구·군 + 경북 22개 시·군
UNITS = {  # 지방재정365 laf_cd (공개 프로젝트 local-council-mcp 의 지역표 기준)
    "대구광역시": "2700000", "대구 중구": "2711000", "대구 동구": "2712000", "대구 서구": "2713000", "대구 남구": "2714000",
    "대구 북구": "2715000", "대구 수성구": "2716000", "대구 달서구": "2717000", "대구 달성군": "2771000", "대구 군위군": "2772000",
    "경상북도": "4700000", "포항시": "4711000", "경주시": "4712000", "김천시": "4713000", "안동시": "4714000", "구미시": "4715000",
    "영주시": "4716000", "영천시": "4717000", "상주시": "4718000", "문경시": "4719000", "경산시": "4720000", "의성군": "4772000",
    "청송군": "4773000", "영양군": "4774000", "영덕군": "4775000", "청도군": "4776000", "고령군": "4777000", "성주군": "4778000",
    "칠곡군": "4779000", "예천군": "4780000", "봉화군": "4781000", "울진군": "4782000", "울릉군": "4783000",
}
WANT = re.compile(r"청사.*(이전|신축|리모델링|증축|환경개선|개선)|이전\s*(설치|비|사업|추진)|사무실\s*(이전|재배치|환경개선)|"
                  r"리모델링|공간재구조화|환경개선|재배치|임시청사|센터\s*(건립|신축|조성)|도서관\s*(건립|신축|리모델링)|"
                  r"복지관\s*(건립|신축|리모델링)|행정복지센터\s*(신축|건립|이전)|신청사")
DROP = re.compile(r"하천|도로|상수도|하수|교량|산림|임도|농로|배수|저수지|어항|항만|주거환경|경관|가로|공원|축산|농업기반|"
                  r"환경개선부담금|예치금|기금|적립금|이자|상환|노후\s*주택|주택|빈집|슬레이트|간판|전통시장|시장\s*환경|관광지|해수욕장|생태")


# 기존 짐이 실제로 옮겨 가는 사업 (이사 일감) vs 새로 짓기만 하는 사업 (옮길 짐이 적음)
MOVE = re.compile(r"이전|재배치|리모델링|환경개선|공간재구조화|임시청사|신청사|청사.*(신축|건립|증축)|"
                  r"행정복지센터.*(신축|건립)|(보건소|소방서|파출소|지구대|도서관|복지관).*(신축|이전|증축)")


def org_name(unit):
    """'대구 중구' → '대구광역시 중구', '포항시' → '경상북도 포항시' (편지 주소 찾기용)."""
    if unit in ("대구광역시", "경상북도"):
        return unit
    if unit.startswith("대구 "):
        return "대구광역시 " + unit[3:]
    return "경상북도 " + unit


def to_prospects(found):
    """이사 일감이 될 예산 사업의 지자체를 '이전예정' 편지 대상으로 (기관당 1통, 가장 큰 사업 기준)."""
    import prospects
    best = {}
    for f in found:
        if f["종류"].startswith("이사") and not f["단계"].startswith("거의 끝"):
            if f["예산"] >= best.get(f["_unit"], {}).get("예산", -1):
                best[f["_unit"]] = f
    recs = [{"출처": "예산", "점수": 60, "지역": "대구" if u.startswith("대구") else "경북", "수요기관": org_name(u),
             "제목": f'{f["사업"][:40]} ({f["연도"]}년 예산)', "이유": "이전 예산"} for u, f in best.items()]
    return prospects.update(recs)


def kind(name):
    return "이사 일감(기존 짐 이동)" if MOVE.search(name or "") else "신축(옮길 짐 적음)"


class _Legacy(HTTPAdapter):  # 정부 사이트가 옛 암호 방식을 써서 기본 설정이면 접속을 거부
    def init_poolmanager(self, *a, **k):
        ctx = ssl.create_default_context()
        ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        k["ssl_context"] = ctx
        return super().init_poolmanager(*a, **k)


def _session():
    s = requests.Session()
    s.mount("https://", _Legacy())
    s.headers["User-Agent"] = "Mozilla/5.0"
    return s


def _result(v):
    if isinstance(v, list):
        v = v[0] if v else {}
    return (v.get("CODE"), v.get("MESSAGE", "")) if isinstance(v, dict) else (None, "")


def _parse(d):
    """→ (code, message, rows). 정상: {"QWGJK": [{"head": [{list_total_count}, {RESULT}]}, {"row": [...]}]}
    오류·자료없음: {"RESULT": {CODE, MESSAGE}} (목록일 수도 있음)."""
    if isinstance(d, dict) and "RESULT" in d:
        c, m = _result(d["RESULT"])
        return c, m, []
    code, msg, rows = "INFO-000", "", []
    for v in (d.values() if isinstance(d, dict) else []):
        if not isinstance(v, list):
            continue
        for blk in v:
            if not isinstance(blk, dict):
                continue
            if isinstance(blk.get("row"), list):
                rows = blk["row"]
            for h in blk.get("head") or []:
                if isinstance(h, dict) and "RESULT" in h:
                    code, msg = _result(h["RESULT"])
    return code, msg, rows


def _get(sess, params):
    for attempt in range(3):
        try:
            r = sess.get(URL, params=params, timeout=40)
            return _parse(r.json())
        except (requests.RequestException, ValueError) as e:
            if attempt == 2:
                raise RuntimeError(f"지방재정365 연결 실패: {e}")
            time.sleep(4 * (attempt + 1))


def _as_of(sess, key, laf_cd, fyr):
    """자료가 있는 기준일 찾기 (어제부터 10일 거슬러). 지난해는 12월 31일."""
    today = date.today()
    days = [f"{fyr}1231"] if fyr < today.year else \
        [d.strftime("%Y%m%d") for d in (today - timedelta(days=i + 1) for i in range(10)) if d.year == fyr]
    for ymd in days:
        code, msg, _ = _get(sess, {"Key": key, "Type": "json", "pIndex": 1, "pSize": 1, "fyr": fyr, "exe_ymd": ymd, "laf_cd": laf_cd})
        if code == "INFO-000":
            return ymd
        if code != "INFO-200":
            raise RuntimeError(f"{code} {msg}")
    return ""


def fetch_unit(sess, key, laf_cd, fyr, size=1000, max_pages=15):
    ymd = _as_of(sess, key, laf_cd, fyr)
    if not ymd:
        return []
    out = []
    for page in range(1, max_pages + 1):
        code, msg, rows = _get(sess, {"Key": key, "Type": "json", "pIndex": page, "pSize": size, "fyr": fyr,
                                      "exe_ymd": ymd, "laf_cd": laf_cd})
        if code not in ("INFO-000", "INFO-200"):
            raise RuntimeError(f"{code} {msg}")
        out += rows
        if len(rows) < size:
            break
    return out


def scan(force=False):
    """반환: (텔레그램 줄 목록, 오류 목록). 키 없으면 아무것도 안 함."""
    key = (os.getenv("LOFIN_KEY") or "").strip()
    if not key:
        return [], []
    seen, _ = store.load_json(SEEN, {"keys": [], "month": "", "cur_ok": ""})
    month = date.today().strftime("%Y-%m")
    this = date.today().year
    if seen.get("month") == month and seen.get("cur_ok") == month and not force:
        return [], []
    sess = _session()
    # 1월엔 올해 예산 자료가 아직 안 올라왔을 수 있어 지난해 것도 본다. 올해 자료가 나올 때까지 매일 다시 확인.
    fyrs = [this] if date.today().month > 1 or (seen.get("month") == month and not force) else [this - 1, this]
    keys = set(seen.get("keys", []))
    found, errors, empty, cur_rows = [], [], [], 0
    for name, cd in UNITS.items():
        rows = []
        for fyr in fyrs:
            try:
                got = fetch_unit(sess, key, cd, fyr)
            except RuntimeError as e:
                errors.append(f"{name} {fyr}: {e}")
                if "ERROR-290" in str(e) or "ERROR-337" in str(e):  # 키 오류·한도면 더 해 봐야 소용없음
                    return [], errors
                continue
            rows += got
            cur_rows += len(got) if fyr == this else 0
        if not rows:
            empty.append(name)
        for r in rows:
            nm = str(r.get("dbiz_nm") or "")
            if not WANT.search(nm) or DROP.search(nm):
                continue
            k = f'{r.get("laf_cd", cd)}|{r.get("dbiz_cd") or nm}|{r.get("fyr")}'
            amt = int(float(r.get("bdg_cash_amt") or 0))
            spent = int(float(r.get("ep_amt") or 0))
            rate = spent / amt if amt else 0
            stage = ("올해 새 예산" if str(r.get("fyr")) == str(this) else
                     "시작 전·초기(집행 10% 미만)" if rate < 0.1 else
                     "진행 중" if rate < 0.7 else "거의 끝(집행 70%+)")
            found.append({"key": k, "기관": r.get("laf_hg_nm") or name, "사업": nm, "연도": r.get("fyr"),
                          "예산": amt, "집행": spent, "집행률": f"{rate:.0%}", "단계": stage, "종류": kind(nm), "분야": r.get("fld_nm", ""),
                          "부문": r.get("part_nm", ""), "새로": k not in keys, "_unit": name})
    if fyrs == [this] and not cur_rows and date.today().month == 1 and not errors:
        return [], []  # 1월 다시 확인: 올해 자료가 아직 없으면 조용히 (내일 또 확인)
    # 지난해 사업이 올해 예산에도 있으면 '계속 사업'
    cur_names = {(f["기관"], f["사업"]) for f in found if str(f["연도"]) == str(this)}
    for f in found:
        if str(f["연도"]) != str(this) and (f["기관"], f["사업"]) in cur_names:
            f["단계"] += " · 올해도 예산 있음"
    if empty:
        log.info("예산 자료 없음(코드 확인 필요): %s", ", ".join(empty))
    if found:
        _excel(found)
    try:
        pro = to_prospects(found)
    except Exception as e:
        log.warning("예산 → 편지 대상 건너뜀: %s", e)
        pro = 0
    rank = {"올해 새 예산": 0, "시작 전·초기(집행 10% 미만)": 1, "진행 중": 2, "거의 끝(집행 70%+)": 9}
    new = [f for f in found if (f["새로"] or force) and not f["단계"].startswith("거의 끝")]
    store.save_json(SEEN, {"keys": sorted(keys | {f["key"] for f in found}), "month": month,
                           "cur_ok": month if cur_rows else ""})
    msg = []
    if new:
        new.sort(key=lambda f: (f["종류"] != "이사 일감(기존 짐 이동)", rank.get(f["단계"].split(" · ")[0], 5), -f["예산"]))
        msg.append(f"\n💰 예산에 잡힌 이전·리모델링 사업 {'(직접 조회: 전체) ' if force else '새로 '}{len(new)}건 (거의 끝난 사업은 뺌) → output/예산_이전사업.xlsx")
        for f in new[:8]:
            msg.append(f'  · [{f["단계"][:6]}·{f["종류"][:5]}] {f["기관"]} {f["사업"][:28]} {f["연도"]}년 {round(f["예산"] / 1e6):,}백만원 (집행 {f["집행률"]})')
        msg.append("  → 기관 총무·회계과에 '이 사업 집기 이전·보관 견적 업체로 불러 주세요' 전화"
                   + (f"\n  ✉ 이 중 {pro}곳(시·군·구)은 '이전예정' 편지 우편 준비됨 → 15_알리기_도우미.bat" if pro else ""))
    if not cur_rows and date.today().month == 1:
        msg.append(f"  ({this}년 예산 자료는 아직 지방재정365에 안 올라왔어요 → 올라올 때까지 매일 다시 확인)")
    if len(empty) == len(UNITS):
        errors.append("지방재정365: 모든 지역 자료가 비어 있음 (키·코드 확인 필요)")
    return msg, errors


def _excel(rows):
    from openpyxl import Workbook
    from report import _sheet
    wb = Workbook()
    wb.active.title = "이전·리모델링 예산"
    order = {"올해 새 예산": 0, "시작 전·초기(집행 10% 미만)": 1, "진행 중": 2}
    rows = sorted(rows, key=lambda f: (f["종류"] != "이사 일감(기존 짐 이동)", order.get(f["단계"].split(" · ")[0], 9), -f["예산"]))
    for f in rows:
        f["예산(백만원)"] = round(f["예산"] / 1e6, 1)
        f["집행(백만원)"] = round(f["집행"] / 1e6, 1)
        f["신규"] = "NEW" if f["새로"] else ""
    _sheet(wb.active, rows, ["종류", "단계", "신규", "기관", "사업", "연도", "예산(백만원)", "집행(백만원)", "집행률", "분야", "부문"])
    wb.save(OUTPUT / "예산_이전사업.xlsx")
