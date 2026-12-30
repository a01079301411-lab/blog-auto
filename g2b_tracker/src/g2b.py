"""조달청 나라장터 OpenAPI(공공데이터포털) 호출.

쓰는 서비스 (공공데이터포털에서 각각 '활용신청' 필요, 키는 하나로 같음)
- 조달청_나라장터 입찰공고정보서비스   (bid)   : 지금 나와 있는 입찰·견적 공고
- 조달청_나라장터 사전규격정보서비스   (pre)   : 공고 전 사전규격 (공고보다 1~3주 빠름)
- 조달청_나라장터 발주계획현황서비스   (plan)  : 올해·내년 발주 예정 (가장 빠른 신호)
- 조달청_나라장터 낙찰정보서비스       (award) : 낙찰업체 = 원도급사 영업 대상
"""
import logging
import re
import time
from datetime import datetime, timedelta

import requests

from config import BASES, DATA_GO_KR_KEY

log = logging.getLogger(__name__)

KINDS = {"용역": "Servc", "공사": "Cnstwk", "물품": "Thng"}

# 소스별 목록 오퍼레이션 이름 ({k} 자리에 Servc/Cnstwk/Thng)
OPS = {
    "bid": "getBidPblancListInfo{k}",
    "bid_search": "getBidPblancListInfo{k}PPSSrch",
    "pre": "getPublicPrcureThngInfo{k}",
    "plan": "getOrderPlanSttusList{k}",
    "award": "getScsbidListSttus{k}",
    "award_search": "getScsbidListSttus{k}PPSSrch",
    "license": "getBidPblancListInfoLicenseLimit",
    "region": "getBidPblancListInfoPrtcptPsblRgn",
    "contract": "getCntrctInfoList{k}",
    "contract_search": "getCntrctInfoList{k}PPSSrch",
}

ROWS = 500          # 한 번에 받는 건수
MAX_PAGES = 40      # 한 구간 최대 페이지 (하루 호출 한도 보호)
WINDOW_DAYS = 7     # 기간을 7일씩 잘라서 조회 (기간 제한 대비)


class ApiError(Exception):
    pass


def _fmt(dt, with_time=True):
    return dt.strftime("%Y%m%d%H%M") if with_time else dt.strftime("%Y%m%d")


def _items(payload):
    """data.go.kr 응답에서 item 목록과 전체 건수를 꺼낸다."""
    err_key = next((k for k in payload if "ResponseError" in k), None)  # 나라장터 오류 모양 (HTTP 200)
    if err_key:
        h = (payload[err_key] or {}).get("header", {}) or {}
        raise ApiError(f"{h.get('resultCode', '')} {h.get('resultMsg', '')}".strip())
    resp = payload.get("response", payload)
    header = resp.get("header", {}) or {}
    code = str(header.get("resultCode", "00"))
    if code not in ("00", "0", "INFO-000"):
        raise ApiError(f"{code} {header.get('resultMsg', '')}".strip())
    body = resp.get("body", {}) or {}
    items = body.get("items") or []
    if isinstance(items, dict):
        items = items.get("item") or []
    if isinstance(items, dict):
        items = [items]
    return items, int(body.get("totalCount") or 0)


def _xml_error(text):
    for tag in ("returnAuthMsg", "errMsg", "resultMsg", "returnReasonCode"):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", text)
        if m:
            return m.group(1)
    return text[:200]


def call(base_key, op, params, page=1, rows=None):
    if not DATA_GO_KR_KEY:
        raise ApiError("DATA_GO_KR_KEY 가 비어 있어요. 0_처음설치.bat 을 다시 실행해서 키를 넣어 주세요.")
    url = f"{BASES[base_key]}/{op}"
    q = {"serviceKey": DATA_GO_KR_KEY, "pageNo": page, "numOfRows": rows or ROWS, "type": "json", **params}
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=q, timeout=40)
            text = r.text.strip()
            if text.startswith("<") and r.status_code < 500:
                raise ApiError(_xml_error(text))
            if r.status_code >= 500 and attempt < 2:  # 서버가 잠깐 바쁨
                last = f"HTTP {r.status_code}"
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code != 200:
                raise ApiError(f"HTTP {r.status_code} {text[:150]}")
            return _items(r.json())
        except requests.exceptions.SSLError as e:  # 일부 PC 에서 https 가 막히면 http 로 한 번 더
            last = e
            url = url.replace("https://", "http://")
        except (requests.RequestException, ValueError) as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise ApiError("연결 실패: " + re.sub(r"(serviceKey=)[^&\s]+", r"\1(숨김)", str(last)))


MIN_WINDOW = timedelta(hours=6)   # 07(입력범위 초과)이 나면 이 크기까지 반씩 줄여 본다


def _is_range_error(e):
    return str(e).startswith("07") or "입력범위" in str(e)


def _fetch_window(base_key, op, cur, nxt, extra, with_time, date_keys, rows=None):
    """한 구간을 끝까지 받는다. 07 오류면 ApiError 그대로 올려 보낸다."""
    params = {"inqryDiv": 1, date_keys[0]: _fmt(cur, with_time), date_keys[1]: _fmt(nxt, with_time)}
    params.update(extra or {})
    out, page = [], 1
    while True:
        items, total = call(base_key, op, params, page, rows)
        out.extend(items)
        size = rows or ROWS
        if page * size >= total or not items or page >= MAX_PAGES:
            if page >= MAX_PAGES and page * size < total:
                log.warning("%s %s: %d건 중 일부만 받음 (한도)", op, params[date_keys[0]], total)
            return out
        page += 1


def _fetch_split(base_key, op, cur, nxt, extra, with_time, date_keys, fails):
    """07(입력범위값 초과)이면 기간을 반으로 나눠 다시. 최소 크기에서도 안 되면 건수를 줄여 한 번 더."""
    try:
        return _fetch_window(base_key, op, cur, nxt, extra, with_time, date_keys)
    except ApiError as e:
        if not _is_range_error(e):
            raise
        if len(fails) >= 3:  # 잘게 나눠도 계속 실패 → 기간 문제가 아님. 호출 한도 아끼려고 더 안 나눔
            fails.append(f"{_fmt(cur)}~{_fmt(nxt)} {e}")
            return []
        span = nxt - cur
        if span > MIN_WINDOW and (with_time or span > timedelta(days=1)):
            mid = cur + span / 2
            if not with_time:  # 날짜만 쓰는 API 는 하루 단위로 자른다
                mid = datetime(mid.year, mid.month, mid.day)
                if mid <= cur:
                    mid = cur + timedelta(days=1)
            log.info("%s: 기간이 넓어 반으로 나눔 %s~%s", op, _fmt(cur), _fmt(nxt))
            return (_fetch_split(base_key, op, cur, mid, extra, with_time, date_keys, fails)
                    + _fetch_split(base_key, op, mid, nxt, extra, with_time, date_keys, fails))
        try:
            return _fetch_window(base_key, op, cur, nxt, extra, with_time, date_keys, rows=100)
        except ApiError as e2:
            fails.append(f"{_fmt(cur)}~{_fmt(nxt)} {e2}")
            log.warning("%s %s~%s 구간 건너뜀: %s", op, _fmt(cur), _fmt(nxt), e2)
            return []


def fetch_range(base_key, op, start, end, extra=None, with_time=True, window_days=WINDOW_DAYS,
                date_keys=("inqryBgnDt", "inqryEndDt"), split=True):
    """start~end 기간을 잘라서 전부 받아 온다. 행마다 _src(출처), _op 를 붙인다.
    07(입력범위 초과)이 나면 그 구간만 자동으로 잘게 나눠 다시 받고, 끝내 안 되는 구간만 건너뛴다."""
    out, fails, windows = [], [], 0
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=window_days), end)
        if split:
            out.extend(_fetch_split(base_key, op, cur, nxt, extra, with_time, date_keys, fails))
        else:
            out.extend(_fetch_window(base_key, op, cur, nxt, extra, with_time, date_keys))
        windows += 1
        cur = nxt
    for it in out:
        it["_src"], it["_op"] = base_key, op
    if fails and not out:
        raise ApiError(f"07 입력범위값 초과 (전 구간 실패: {fails[0]})")
    if fails:
        log.warning("%s: %d개 구간 실패, 나머지는 받음", op, len(fails))
    return out


def collect_bids(days):
    """입찰공고만 (용역·공사·물품) 최근 N일."""
    end = datetime.now()
    start = end - timedelta(days=days)
    rows, errors = [], []
    for kind, k in KINDS.items():
        op = OPS["bid"].format(k=k)
        try:
            got = fetch_range("bid", op, start, end, window_days=3)
            for it in got:
                it["_kind"] = kind
            rows += got
            log.info("%-6s %-38s %5d건", "bid", op, len(got))
        except ApiError as e:
            errors.append(f"{op}: {e}")
    return rows, errors


def _fetch_plan(op, end, days):
    """발주계획. 발주월 범위가 넓으면 07 이 나므로 범위를 줄여 가며 시도한다."""
    start = end - timedelta(days=max(days, 30))
    ym = lambda d: d.strftime("%Y%m")
    variants = [
        {"orderBgnYm": ym(end), "orderEndYm": ym(end + timedelta(days=330))},  # 약 12개월
        {"orderBgnYm": ym(end), "orderEndYm": ym(end + timedelta(days=150))},  # 약 6개월
        {"orderBgnYm": ym(end), "orderEndYm": ym(end)},                         # 이번 달
        {},                                                                       # 발주월 없이
    ]
    last = None
    for extra in variants:
        try:
            return fetch_range("plan", op, start, end, extra=extra, window_days=7, split=False)
        except ApiError as e:
            if not _is_range_error(e):
                raise
            last = e
            log.info("%s: 발주월 범위 %s 거절(07) → 좁혀서 다시", op, extra or "없음")
    raise last


def collect_daily(days):
    """매일 추적: 입찰공고·사전규격·낙찰 (용역·공사·물품) + 발주계획."""
    end = datetime.now()
    start = end - timedelta(days=days)
    rows, errors = [], []
    jobs = []
    for kind, k in KINDS.items():
        jobs += [("bid", OPS["bid"].format(k=k), kind), ("pre", OPS["pre"].format(k=k), kind)]  # 낙찰은 추적하지 않음
    for src, op, kind in jobs:
        try:
            got = fetch_range(src, op, start, end)
            for it in got:
                it["_kind"] = kind
            rows += got
            log.info("%-6s %-38s %5d건", src, op, len(got))
        except ApiError as e:
            errors.append(f"{op}: {e}")
            log.warning("%s 실패: %s", op, e)
    # 발주계획: 게시일 기준 최근 30일 (자주 안 바뀌므로 넓게)
    for kind, k in KINDS.items():
        op = OPS["plan"].format(k=k)
        try:
            got = _fetch_plan(op, end, days)
            for it in got:
                it["_kind"] = kind
            rows += got
            log.info("%-6s %-38s %5d건", "plan", op, len(got))
        except ApiError as e:
            errors.append(f"{op}: {e}")
            log.warning("%s 실패: %s", op, e)
    return rows, errors


def collect_history(months, keywords):
    """과거 N개월 동안 '이사·이전·운반·보관' 이 공고명에 들어간 공고 = 이사를 실제로 발주한 기관."""
    end = datetime.now()
    start = end - timedelta(days=30 * months)
    rows, errors = [], []
    for kind in ("용역", "물품"):
        op = OPS["bid_search"].format(k=KINDS[kind])
        for kw in keywords:
            try:
                got = fetch_range("bid", op, start, end, extra={"bidNtceNm": kw}, window_days=30)
                for it in got:
                    it["_kind"], it["_kw"] = kind, kw
                rows += got
                log.info("과거공고 %s '%s' %d건", kind, kw, len(got))
            except ApiError as e:
                errors.append(f"{op} '{kw}': {e}")
                log.warning("%s '%s' 실패: %s", op, kw, e)
                if "LIMITED" in str(e).upper() or "한도" in str(e):
                    return rows, errors
    return rows, errors


def collect_awards(months, keywords):
    """같은 기간 같은 단어로 낙찰 결과 = 실제 계약 금액·낙찰업체(경쟁사)·참가업체 수."""
    end = datetime.now()
    start = end - timedelta(days=30 * months)
    rows, errors = [], []
    for kind in ("용역", "물품"):
        op = OPS["award_search"].format(k=KINDS[kind])
        for kw in keywords:
            try:
                got = fetch_range("award", op, start, end, extra={"bidNtceNm": kw}, window_days=30)
                for it in got:
                    it["_kind"], it["_kw"] = kind, kw
                rows += got
                log.info("과거낙찰 %s '%s' %d건", kind, kw, len(got))
            except ApiError as e:
                errors.append(f"{op} '{kw}': {e}")
                log.warning("%s '%s' 실패: %s", op, kw, e)
                if "LIMITED" in str(e).upper() or "한도" in str(e):
                    return rows, errors
    return rows, errors


# 계약정보서비스는 날짜 파라미터 이름이 다른 서비스와 다를 수 있어서 두 방식을 시험해 보고 기억한다
CONTRACT_STYLES = [(("inqryBgnDate", "inqryEndDate"), False), (("inqryBgnDt", "inqryEndDt"), True)]


def _contract_style():
    import json
    from config import DATA
    st = DATA / "state.json"
    try:
        state = json.loads(st.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if "contract_style" in state:
        return CONTRACT_STYLES[state["contract_style"]]
    end = datetime.now()
    last = None
    for i, (keys, with_time) in enumerate(CONTRACT_STYLES):
        params = {"inqryDiv": 1, keys[0]: _fmt(end - timedelta(days=1), with_time), keys[1]: _fmt(end, with_time)}
        try:
            call("contract", OPS["contract"].format(k="Servc"), params)
            state["contract_style"] = i
            st.write_text(json.dumps(state), encoding="utf-8")
            return keys, with_time
        except ApiError as e:
            last = e
    raise ApiError(f"계약정보서비스 조회 실패: {last}")


def collect_contracts(start, end, keywords=None, kinds=("용역", "물품")):
    """계약 체결 내역 (수의계약 포함). keywords 가 있으면 계약명 검색, 없으면 기간 전체. kinds=("공사",) 면 공사 계약."""
    keys, with_time = _contract_style()
    rows, errors = [], []
    for kind in kinds:
        if keywords:
            op = OPS["contract_search"].format(k=KINDS[kind])
            jobs = [({"cntrctNm": kw}, kw) for kw in keywords]
        else:
            op = OPS["contract"].format(k=KINDS[kind])
            jobs = [({}, "")]
        for extra, kw in jobs:
            try:
                got = fetch_range("contract", op, start, end, extra=extra, with_time=with_time,
                                  window_days=6, date_keys=keys)  # 이 서비스는 7일 넘는 기간을 거절(07)한다 → 처음부터 6일씩
                for it in got:
                    it["_kind"], it["_kw"] = kind, kw
                rows += got
                log.info("계약 %s %s %d건", kind, kw, len(got))
            except ApiError as e:
                errors.append(f"{op} {kw}: {e}")
                log.warning("%s %s 실패: %s", op, kw, e)
                if "LIMITED" in str(e).upper():
                    return rows, errors
    return rows, errors


def licenses_by_range(start, end):
    """기간 안 입찰공고의 면허(업종)제한 전부 → {(공고번호, 차수): [업종명/코드, ...]}. 안 되면 None."""
    try:
        got = fetch_range("bid", OPS["license"], start, end, window_days=3)
    except ApiError as e:
        log.warning("면허제한 기간조회 실패: %s", e)
        return None
    out = {}
    for it in got:
        key = (str(it.get("bidNtceNo", "")).strip(), str(it.get("bidNtceOrd") or "000").zfill(3))
        for f in ("lcnsLmtNm", "permsnIndstrytyList", "indstrytyMfrcFldList"):
            v = str(it.get(f) or "").strip()
            if v:
                out.setdefault(key, []).append(v)
    log.info("면허제한 %d건 (공고 %d개)", len(got), len(out))
    if not out:  # 기간조회를 지원하지 않거나 빈 응답 → 공고별 조회로
        return None
    return out


def licenses_for(no, ord_="000"):
    """공고 하나의 면허(업종)제한 (inqryDiv=2 + 공고번호 + 차수 필수)."""
    params = {"inqryDiv": 2, "bidNtceNo": no, "bidNtceOrd": str(ord_ or "000").zfill(3)}
    try:
        items, _ = call("bid", OPS["license"], params)
    except ApiError as e:
        if str(e).startswith(("03", "INFO-200")):  # 데이터 없음 = 업종 제한 없는 공고
            return []
        raise
    names = []
    for it in items:
        for f in ("lcnsLmtNm", "permsnIndstrytyList", "indstrytyMfrcFldList"):
            v = str(it.get(f) or "").strip()
            if v:
                names.append(v)
    return names


def regions_for(no, ord_="000"):
    """공고 하나의 참가가능지역 이름들. 빈 목록 = 지역 제한 없음(전국)."""
    params = {"inqryDiv": 2, "bidNtceNo": no, "bidNtceOrd": str(ord_ or "000").zfill(3)}
    try:
        items, _ = call("bid", OPS["region"], params)
    except ApiError as e:
        if str(e).startswith(("03", "INFO-200")):
            return []
        raise
    return [str(it.get("prtcptPsblRgnNm") or "").strip() for it in items if it.get("prtcptPsblRgnNm")]


def check():
    """서비스별로 1건씩 불러서 활용신청·키가 정상인지 확인."""
    end = datetime.now()
    start = end - timedelta(days=1)
    tests = [
        ("입찰공고정보서비스", "bid", OPS["bid"].format(k="Servc"), {}),
        ("입찰공고 검색(공고명)", "bid", OPS["bid_search"].format(k="Servc"), {"bidNtceNm": "이전"}),
        ("면허(업종)제한정보", "bid", OPS["license"], {}),
        ("사전규격정보서비스", "pre", OPS["pre"].format(k="Servc"), {}),
        ("낙찰정보서비스", "award", OPS["award"].format(k="Servc"), {}),
        ("낙찰 검색(공고명)", "award", OPS["award_search"].format(k="Servc"), {"bidNtceNm": "이전"}),
        ("발주계획현황서비스", "plan", OPS["plan"].format(k="Servc"),
         {"orderBgnYm": end.strftime("%Y%m"), "orderEndYm": end.strftime("%Y%m")}),
    ]
    results = []
    try:
        keys, _ = _contract_style()
        results.append(("계약정보서비스", True, f"정상 (날짜 방식 {keys[0]})", []))
    except ApiError as e:
        results.append(("계약정보서비스", False, str(e), []))
    for name, src, op, extra in tests:
        params = {"inqryDiv": 1, "inqryBgnDt": _fmt(start), "inqryEndDt": _fmt(end), **extra}
        try:
            items, total = call(src, op, params)
            sample = sorted(items[0].keys())[:60] if items else []
            results.append((name, True, f"정상 (최근 1일 {total}건)", sample))
        except ApiError as e:
            results.append((name, False, str(e), []))
    return results
