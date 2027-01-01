"""나라장터 추적 실행.

  python src/main.py              매일 추적 (입찰공고·사전규격·낙찰·발주계획) → 엑셀·브리핑·텔레그램
  python src/main.py --check      키·활용신청 점검
  python src/main.py --history 36 지난 36개월 이사·이전 공고를 낸 기관 리스트 만들기
  python src/main.py --selftest   인터넷 없이 점수 규칙만 시험
"""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import contacts  # noqa: E402
import calllist  # noqa: E402
import g2b  # noqa: E402
import notifier  # noqa: E402
import report  # noqa: E402
import rules as R  # noqa: E402
import store  # noqa: E402

for _s in (sys.stdout, sys.stderr):  # 자동 실행 로그(cp949)에 이모지를 못 써서 멈추는 일 방지
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(errors="replace")

SEEN = config.DATA / "seen.json"


QUIET = False


def setup_log(quiet):
    handlers = [logging.FileHandler(config.LOGS / "tracker.log", encoding="utf-8")]
    if not quiet:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)


def load_seen():
    return set(store.load_json(SEEN, [])[0])


STATE = config.DATA / "state.json"


def lookback_days():
    """마지막으로 끝까지 받은 날부터 오늘까지 빠짐없이 (PC 가 며칠 꺼져 있었어도). 최대 30일."""
    from datetime import date, datetime
    state = store.load_json(STATE, {})[0]
    try:
        last = date.fromisoformat(state["last_daily"])
    except (KeyError, ValueError):
        last = datetime.fromtimestamp(SEEN.stat().st_mtime).date() if SEEN.exists() else date.today()
    return min(30, max(config.LOOKBACK_DAYS, (date.today() - last).days + 1))


def mark_daily_done():
    state = store.load_json(STATE, {})[0]
    state["last_daily"] = R.today()
    store.save_json(STATE, state)


def find_new(recs, seen):
    """새로 뜬 것. 발주계획·사전규격 때 이미 본 사업이라도 실제 입찰공고가 처음 뜨면 새 것으로 알린다."""
    new = set()
    for r in recs:
        keys = {r["_key"], *r.get("_dupkeys", [])}
        if r.get("출처") == "입찰공고":
            keys = {k for k in keys if k.startswith("bid:")}
        if not keys & seen:
            new.add(r["_key"])
    return new


LIC_CACHE = config.DATA / "license_cache.json"


def filter_license(items, days, rules):
    """두 갈래로 남긴다.
    ① 전국 입찰공고 중 참가업종에 화물자동차운송주선사업(7605)이 있는 것
    ② 대구·경북 기관의 이사·집기 이전 공고 (업종 제한이 없거나 다른 업종이어도) — 입찰·견적공고·사전규격·발주계획
       → 학교·소방 등이 업종 제한 없이 내는 '집기 이전 용역' 견적공고를 놓치지 않기 위해"""
    from datetime import datetime, timedelta
    code, name = config.LICENSE_CODE, config.LICENSE_NAME
    bids = [it for it in items if it.get("_src") == "bid"]
    end = datetime.now()
    by_range = g2b.licenses_by_range(end - timedelta(days=days), end)
    try:
        cache = json.loads(LIC_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    if by_range is not None:
        for (no, od), names in by_range.items():
            cache[f"{no}-{od}"] = names
    asked = 0
    keep = []
    for it in bids:
        no = str(it.get("bidNtceNo", "")).strip()
        od = str(it.get("bidNtceOrd") or "000").zfill(3)
        key = f"{no}-{od}"
        if key not in cache:
            if by_range is not None:
                cache[key] = []  # 기간조회에 없음 = 업종 제한 없음
            else:
                # 기간조회가 안 되면 대구·경북 공고만 하나씩 물어본다 (하루 호출 한도 보호)
                rec = R.normalize(it)
                if not R.region_of(rec, rules) or asked >= 400:
                    continue
                try:
                    cache[key] = g2b.licenses_for(no, od)
                    asked += 1
                except g2b.ApiError as e:
                    logging.warning("면허제한 %s 실패: %s", key, e)
                    continue
        names = cache.get(key, [])
        hit = [n for n in names if code in n or name in n.replace(" ", "")]
        if hit:
            it["_license_ok"] = True
            it["_license"] = ", ".join(dict.fromkeys(hit))
            keep.append(it)
        elif _local_move(it, rules):
            it["_license"] = ", ".join(names) if names else "업종 제한 없음"
            keep.append(it)
    # ② 사전규격·발주계획: 업종 정보가 없으니 대구·경북 이사·이전 건만
    early = [it for it in items if it.get("_src") in ("pre", "plan") and _local_move(it, rules)]
    # 참가가능지역: 기관 위치가 아니라 '우리(경북 칠곡)가 참가할 수 있는지'로 판단
    ok, out_of_area, daegu_n = [], 0, 0
    for it in keep:
        no = str(it.get("bidNtceNo", "")).strip()
        od = str(it.get("bidNtceOrd") or "000").zfill(3)
        rkey = f"rgn:{no}-{od}"
        if rkey not in cache:
            try:
                cache[rkey] = g2b.regions_for(no, od)
            except g2b.ApiError as e:
                logging.warning("참가가능지역 %s 실패: %s", rkey, e)
                cache[rkey] = None  # 이번만: 아래에서 저장하지 않으므로 다음에 다시 물어본다
        rg = cache[rkey]
        names = " · ".join(rg or [])
        rec = R.normalize(it)
        home = R.region_of(rec, rules)  # 일하는 곳(수요기관)이 대구·경북인지
        local_rg = bool(rg) and all(any(k in n for k in ("대구", "경상북도", "경북")) for n in rg)
        can_bid = (not rg) or any(k in names for k in ("경상북도", "경북", "칠곡"))  # 본사 칠곡(경북)
        # 참가 가능: 지역 제한이 없거나(전국 공고) 참가지역에 경북(본사 칠곡)이 들어 있어야 함
        # SCOPE=대경 이면 여기에 더해 일하는 곳이 대구·경북인 것만
        daegu_only = bool(rg) and all("대구" in n for n in rg)
        if not can_bid and daegu_only:
            # 대구 한정 입찰은 우리(칠곡 본점)가 투찰은 못 하지만, 수의계약·지역제한 없는 견적으로 바뀔 수 있어 띄운다
            it["_daegu_only"] = True
            daegu_n += 1
        elif not can_bid or (config.SCOPE == "대경" and not (home or local_rg)):
            out_of_area += 1
            continue
        it["_eligible_rgn"] = home or ("대구경북(참가지역)" if local_rg else "전국 공고")
        it["_rgn_names"] = names or ("확인 실패(공고문 확인)" if rg is None else "제한 없음")
        ok.append(it)
    store.save_json(LIC_CACHE, {k: v for k, v in cache.items() if v is not None})
    n7605 = sum(1 for it in keep if it.get("_license_ok"))
    note = (f"업종 필터({name}/{code}): 전국 입찰공고 {len(bids)}건 중 7605 업종 {n7605}건 + 대구·경북 이사·이전 공고 "
            f"{len(keep) - n7605}건 → 경북 업체(우리) 참가 가능 {len(ok)}건 (그중 대구 한정 {daegu_n}건은 수의 문의용으로 표시 · 다른 시·도로 묶인 {out_of_area}건 제외)"
            f" / 사전규격·발주계획 대구·경북 이사·이전 {len(early)}건")
    return ok + early, note


def _local_move(it, rules):
    """대구·경북 기관이 내는 진짜 이사·집기 이전 건인지 (업종 제한과 상관없이)."""
    rec = R.normalize(it)
    return bool(R.region_of(rec, rules)) and R.is_history_hit(rec, rules)


def run_scan(days):
    """지금 열려 있는 7605 공고 다시 뽑기: 최근 N일 입찰공고 전부 → 7605 + 참가 가능 + 마감 전."""
    rules = R.load_rules()
    print(f"최근 {days}일 전국 입찰공고에서 7605 업종 공고를 다시 뽑는 중... (몇 분 걸려요)")
    items, errors = g2b.collect_bids(days)
    items, note = filter_license(items, days, rules)
    print(note)
    recs = R.evaluate(items, rules)
    recs = [r for r in recs if r["등급"] != "마감"]
    order = {"대구근교": 0, "경북": 1, "대구경북(주소)": 1, "대구경북(참가지역)": 1}
    recs.sort(key=lambda r: (order.get(r["지역"], 2), r["마감일"] or "9999"))
    for r in recs:
        r["신규"] = ""
    day = f"{R.today()}_전국7605"
    xlsx = report.write_daily(recs, errors, day)
    page = report.write_html(recs, errors, day, set())
    print(f"\n열려 있는 7605 공고 {len(recs)}건 (대구·경북 {sum(1 for r in recs if r['지역'] in order)}건 · 전국 공고 {sum(1 for r in recs if r['지역'] not in order)}건)")
    for r in recs[:30]:
        print(f"  · [{r['지역'] or '전국'}] {r['제목'][:40]} | {r['수요기관'] or r['공고기관']} | 마감 {r['마감일'] or '-'} | 참가지역 {r.get('참가가능지역') or '-'}")
    if not QUIET:
        import webbrowser
        webbrowser.open(page.resolve().as_uri())
    print(f"\n저장: {xlsx}\n      {page}")
    notifier.notify(f"[나라장터] 열려 있는 7605 공고 {len(recs)}건 다시 뽑음 → {page.name}")


CONTRACT_KWS = ["이사", "이전", "이삿짐", "재배치", "문서고", "이송", "보관"]
BACKFILL = config.DATA / "contract_backfill.json"


def contract_moves(start, end, rules):
    """기간 안 대구·경북 이사·이전 계약 체결 (수의 포함)."""
    citems, cerr = g2b.collect_contracts(start, end, CONTRACT_KWS)
    moves, keys = [], set()
    for it in citems:
        c = R.normalize(it)
        c["지역"] = c["_region"] = R.region_of(c, rules)
        if c["_region"] and R.is_history_hit(c, rules) and c["_key"] not in keys:
            c["출처"] = "계약"
            keys.add(c["_key"])
            moves.append(c)
    return moves, cerr


def backfill_contracts(rules, months=36, step=6):
    """지난 3년 이사·이전 계약 기관을 6개월씩 거꾸로 받아 '계약기관' 편지 대상으로.
    하루 조회 한도에 걸리면 거기서 멈추고 다음 실행 때 이어서. 반환 (새 기관 수, 받은 개월, 오류)."""
    from datetime import datetime, timedelta
    import prospects
    try:
        st = json.loads(BACKFILL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {"done": 0}
    new, errs = 0, []
    while st["done"] < months:
        now = datetime.now()
        end = now - timedelta(days=30 * st["done"])
        start = now - timedelta(days=30 * min(st["done"] + step, months))
        try:
            moves, e = contract_moves(start, end, rules)
        except g2b.ApiError as ex:
            moves, e = [], [str(ex)]
        if e:  # 한도 초과든 연결 실패든 일부라도 못 받았으면 이 구간은 다음에 다시 (빠진 채로 넘어가지 않게)
            errs += e
            contacts.update(moves, move_contract=True)
            new += prospects.update_contracts(moves)
            break
        contacts.update(moves, move_contract=True)
        new += prospects.update_contracts(moves)
        st["done"] = min(st["done"] + step, months)
        st["날짜"] = R.today()
        store.save_json(BACKFILL, st)
        print(f"  지난 계약 {st['done']}개월치 받음 (이 구간 이사·이전 계약 {len(moves)}건)")
    return new, st["done"], errs


def contract_report():
    """계약기관 편지 대상 현황 → output/계약기관_목록_날짜.xlsx, 요약 문자열."""
    import csv
    import dm
    import prospects
    from openpyxl import Workbook
    from report import _sheet
    pros = [v for v in prospects.load().values() if v.get("종류") == "계약"]
    rows = [r for r in dm.build(cache_only=True) if r["구분"] == "계약기관"]
    ready = [r for r in rows if r["그룹"] == "계약기관"]
    need = [r for r in rows if r["그룹"] == "주소필요"]
    sent = set()
    try:
        with (config.DATA / "dm_sent.csv").open(encoding="utf-8-sig") as fh:
            sent = {r["받는분"] for r in csv.DictReader(fh) if (r.get("차수") or "").startswith("계약기관")}
    except OSError:
        pass
    by = {}
    for v in pros:
        by[v.get("지역", "기타")] = by.get(v.get("지역", "기타"), 0) + 1
    cols = ["기관", "지역", "계약일", "사업", "업체", "금액", "방법", "부서", "담당", "전화"]
    wb = Workbook()
    wb.active.title = "계약기관 전체"
    _sheet(wb.active, sorted(pros, key=lambda v: v.get("계약일", ""), reverse=True), cols)
    _sheet(wb.create_sheet("우편 준비됨"), ready, ["묶음", "받는분", "기본주소", "전화번호", "주소확인"])
    _sheet(wb.create_sheet("주소필요"), need, ["받는분", "전화번호", "지역"])
    path = config.OUTPUT / f"계약기관_목록_{R.today()}.xlsx"
    path = store.save_book(wb, path)
    days = sorted(v.get("계약일", "") for v in pros if v.get("계약일"))
    span = f"{days[0]}~{days[-1]}" if days else "-"
    text = (f"계약기관 {len(pros)}곳 ({', '.join(f'{k} {n}' for k, n in by.items())}) · 계약일 {span}\n"
            f"  우편 준비됨 {len(ready)}곳 · 주소필요 {len(need)}곳 · 이미 보냄 {len(sent)}곳 → {path.name}")
    return text, path


def run_daily():
    try:  # 자료가 빠졌으면 백업에서 되살리고, 오늘 백업 (프로그램 폴더 밖 '문서\\나라장터_백업'에도)
        import backup
        backup.restore_if_missing()
        backup.backup()
    except Exception as e:
        logging.warning("백업 건너뜀: %s", e)
    rules = R.load_rules()
    seen = load_seen()
    first_run = not seen
    days = 30 if first_run else lookback_days()
    print(f"나라장터 최근 {days}일치를 훑는 중... (처음엔 몇 분 걸려요)")
    items, errors = g2b.collect_daily(days)
    if config.LICENSE_CODE:
        items, note = filter_license(items, days, rules)
        logging.info(note)
    recs = R.evaluate(items, rules)
    # 낙찰된 건·마감된 공고는 빼고, 지금 참가할 수 있는 것만
    recs = [r for r in recs if r["등급"] != "마감" and not r["출처"].startswith("낙찰")]
    try:  # 학교장터(S2B) 이사·집기 이전 견적요청
        import s2b
        srows, serr = s2b.collect(days)
        recs += s2b.to_recs(srows)
        errors += serr
    except Exception as e:  # 학교장터가 막혀도 나라장터 추적은 계속
        errors.append(f"학교장터: {e}")
    moves = []
    try:
        from datetime import datetime, timedelta
        moves, cerr = contract_moves(datetime.now() - timedelta(days=days), datetime.now(), rules)
        errors += cerr
    except g2b.ApiError as e:
        errors.append(f"계약정보: {e}")
    new_keys = find_new(recs, seen)
    for r in recs:
        r["신규"] = "NEW" if r["_key"] in new_keys else ""
    day = R.today()
    xlsx = report.write_daily(recs, errors, day, moves)
    md = report.write_brief(recs, errors, day, new_keys)
    page = report.write_html(recs, errors, day, new_keys, moves)
    db = report.ensure_sales_db()
    added, total = contacts.update([r for r in recs if r["등급"] != "마감" and r["출처"] != "학교장터"
                                    and r["지역"] not in ("전국 공고", "타지역")])
    a2, total = contacts.update(moves, move_contract=True)
    added += a2
    try:
        import mailer
        if os.getenv("NAVER_APP_PW"):
            mailer.run()
    except Exception as e:  # 메일이 실패해도 추적은 계속
        logging.warning("메일 발송 건너뜀: %s", e)
    cpath, cn = calllist.write()
    all_keys = {r["_key"] for r in recs} | {k for r in recs for k in r.get("_dupkeys", [])}
    store.save_json(SEEN, sorted(seen | all_keys))

    hot = [r for r in recs if r["_key"] in new_keys and r["등급"] != "마감" and r["점수"] >= config.ALERT_MIN_SCORE]
    closed = sum(1 for r in recs if r["등급"] == "마감")
    msg = [f"[나라장터·학교장터 {day}] 받은 공고 {len(items)}건 → 우리 일감 {len(recs)}건 (새로 뜬 것 {len(new_keys)}건)"]
    for r in hot[:12]:
        who = r["담당전화"] or r["낙찰업체전화"] or ""
        msg.append(f"\n■ {r['등급']} {r['점수']}점 [{r['출처']}] {r['제목']}\n  {r['수요기관'] or r['공고기관']}"
                   f"{' · 참가지역 ' + r['참가가능지역'] if r.get('참가가능지역') else ''}"
                   f"{' · 마감 ' + r['마감일'] if r['마감일'] else ''}{' · ☎ ' + who if who else ''}\n  → {r['다음행동']}"
                   + (f"\n  🔗 {r['링크']}" if r.get("링크") else ""))
    new_moves = [m for m in moves if m["_key"] not in seen]
    if new_moves:
        msg.append(f"\n📋 이사·이전 계약 체결 {len(new_moves)}건 (공고 없이 수의로 나간 것 포함 → 이 담당자에게 '다음 견적 때 불러달라' 전화):")
        for m in new_moves[:5]:
            amt = f"{round((m['낙찰금액'] or m['금액']) / 10000):,}만원" if (m['낙찰금액'] or m['금액']) else ""
            msg.append(f"  · {m['수요기관'] or m['공고기관']} {m['제목'][:30]} {amt} {m['계약방법']}"
                       f"{' ☎ ' + m['담당부서'] + ' ' + m['담당전화'] if m['담당전화'] else ''}"
                       + (f" 🔗 {m['링크']}" if m.get("링크") else ""))
    seen |= {m["_key"] for m in moves}
    pro_new = 0
    try:  # 계약 체결 기관(다른 업체가 따 간 곳) → '다음 견적 때 불러 달라' 편지 우편 묶음 '계약기관'
        import prospects
        con_new = prospects.update_contracts(moves)
        if con_new:
            pro_new += con_new
            msg.append(f"\n✉ 이사 계약한 기관 {con_new}곳 → '다음 견적 때 저희도 불러 주세요' 전용 편지 우편 준비됨. 15_알리기_도우미.bat 1단계(로그인·결제만)")
        if not BACKFILL.exists() or json.loads(BACKFILL.read_text(encoding="utf-8")).get("done", 0) < 36:
            b_new, b_done, b_err = backfill_contracts(rules)
            pro_new += b_new
            rep, _ = contract_report()
            msg.append(f"\n📚 지난 3년 이사 계약 기관 받는 중: {b_done}/36개월 완료, 새로 {b_new}곳"
                       + (" (조회 한도·연결 실패 → 내일 이어서)" if b_err else "") + f"\n  {rep}")
    except Exception as e:
        logging.warning("계약 기관 편지 건너뜀: %s", e)
    try:  # 건물 공사 계약(리모델링·환경개선·석면 등) → 준공 전 이사 대상 + 준공 45일 전 전화 알림 + 원도급사
        import projects
        p_msg, p_pro, p_err = projects.run(rules, days)
        msg += p_msg
        pro_new += p_pro
        if p_err:
            logging.warning("공사 계약 조회 일부 실패: %s", p_err[:3])
    except Exception as e:
        logging.warning("공사 계약 추적 건너뜀: %s", e)
    try:  # 이전·공사 계획 기사 (구글 뉴스, 하루 한 번)
        import news
        msg += news.run()
    except Exception as e:
        logging.warning("뉴스 감시 건너뜀: %s", e)
    try:  # 지자체 예산의 청사 이전·리모델링 사업 (지방재정365, 한 달에 한 번, LOFIN_KEY 있을 때)
        import budget
        b_msg, b_err = budget.scan()
        msg += b_msg
        if b_err:
            msg.append(f"\n⚠ 예산(지방재정365) 조회 문제: {b_err[0]}")
    except Exception as e:
        logging.warning("예산 감시 건너뜀: %s", e)
    try:  # 이전 예정 기관 (발주계획·공사 공고가 뜬 대구·경북 기관) 쌓기 → 우편 '이전예정' 묶음으로 맨 먼저
        import prospects
        p_new = prospects.update(recs)
        pro_new += p_new
        if p_new:
            msg.append(f"\n🏢 이전 예정 기관 새로 {p_new}곳 → 전용 편지로 우편 준비됨. 15_알리기_도우미.bat 1단계(로그인·결제만)")
    except Exception as e:
        logging.warning("이전 예정 기관 건너뜀: %s", e)
    try:  # 우편 DM 주소록: 일주일에 한 번 자동으로 새로 (학교·병원·기관, 보낸 곳·메일 받은 곳 자동 제외)
        import time as _t
        import dm
        last = sorted(config.OUTPUT.glob("우편DM_주소록_*.xlsx"), key=lambda p: p.stat().st_mtime)
        if pro_new or not last or _t.time() - last[-1].stat().st_mtime > 7 * 86400:
            dpath = dm.write()
            msg.append(f"\n📮 우편 DM 주소록 새로 만듦: {dm.LAST_SUMMARY}\n  → {dpath.name} (보낼 때만 e-그린우편에 올리면 됨)")
    except Exception as e:
        logging.warning("우편 DM 주소록 건너뜀: %s", e)
    if errors:
        msg.append(f"\n⚠ 조회 실패 {len(errors)}건 → 1_연결점검.bat 실행")
    if first_run:
        msg.append("\n(첫 실행이라 최근 30일치 전체를 '새로 뜬 것'으로 셌어요. 내일부터는 진짜 새 공고만 와요.)")
    store.save_json(SEEN, sorted(seen | all_keys))
    if not any(e.startswith("getBidPblanc") for e in errors):  # 입찰공고를 다 받았을 때만 '여기까지 봤음'
        mark_daily_done()
    notifier.notify("\n".join(msg))
    print("\n".join(msg))
    if not QUIET:  # 직접 실행하면 브라우저로 바로 열기
        import webbrowser
        webbrowser.open(page.resolve().as_uri())
    print(f"\n저장: {xlsx}\n      {page}  ← 브라우저로 열림, 제목 누르면 나라장터\n      {md}" + (f"\n      {db} (영업DB 새로 만듦)" if db else ""))
    print(f"      관공서 담당자 새로 {added}명 (누적 {total}명) → 영업DB '관공서담당자' 시트")


def run_history(months):
    rules = R.load_rules()
    kws = ["이사", "이전", "이삿짐", "운반", "보관", "재배치", "문서고", "이송"]
    print(f"지난 {months}개월 동안 '{', '.join(kws)}' 공고와 낙찰 결과를 찾는 중... (20~40분 걸릴 수 있어요)")
    items, errors = g2b.collect_history(months, kws)
    awards, err2 = g2b.collect_awards(months, kws)
    errors += err2
    from datetime import datetime, timedelta
    try:
        cons, err3 = g2b.collect_contracts(datetime.now() - timedelta(days=30 * months), datetime.now(), kws)
    except g2b.ApiError as e:
        cons, err3 = [], [f"계약정보: {e}"]
    errors += err3
    recs = {}
    for it in items:
        rec = R.normalize(it)
        rec["지역"] = rec["_region"] = R.region_of(rec, rules)
        if rec["_region"] and R.is_history_hit(rec, rules):
            recs[rec["_key"]] = rec
    by_no = {}
    for r in recs.values():
        by_no.setdefault(r["공고번호"], []).append(r)
    matched = set()
    for it in awards:
        a = R.normalize(it)
        a["지역"] = a["_region"] = R.region_of(a, rules)
        targets = by_no.get(a["공고번호"])
        if targets:
            for r in targets:
                for k in ("낙찰금액", "낙찰률", "참가업체수", "낙찰업체", "낙찰업체전화", "낙찰업체대표"):
                    r[k] = a[k] or r.get(k, "")
            matched.add(a["공고번호"])
        elif a["_region"] and R.is_history_hit(a, rules):
            a["출처"] = "낙찰(공고 못 찾음)"
            recs[a["_key"]] = a
    ncon = 0
    for it in cons:
        c = R.normalize(it)
        c["지역"] = c["_region"] = R.region_of(c, rules)
        if c["_region"] and R.is_history_hit(c, rules):
            c["출처"] = "계약"
            recs[c["_key"]] = c
            ncon += 1
    path, summary = report.write_history(list(recs.values()), R.today())
    added, total = contacts.update([r for r in recs.values() if r["출처"] != "계약"])
    a2, total = contacts.update([r for r in recs.values() if r["출처"] == "계약"], move_contract=True)
    added += a2
    cpath, cn = calllist.write()
    print(f"영업 콜리스트 {cn}곳 (우선순위 순) → 영업DB 맨 앞 '콜리스트' 시트, {cpath}")
    print(f"\n이사·이전 공고 {len(recs)}건 (낙찰금액 붙은 것 {len(matched)}건), 기관 {len(summary)}곳 → {path}")
    print(f"관공서 담당자 새로 {added}명 (누적 {total}명) → 영업DB '관공서담당자' 시트")
    for s in summary[:15]:
        print(f"  {s['건수']:>2}건  {s['기관']}  (최근 {s['최근공고일']} {s['최근공고명'][:30]})")
    if errors:
        print(f"\n조회 실패 {len(errors)}건 (하루 호출 한도일 수 있어요. 내일 다시 실행하면 됩니다):")
        for e in errors[:5]:
            print("  -", e)
    notifier.notify(f"[이사 발주 기관 리스트] {len(summary)}곳 · 공고 {len(recs)}건 · 금액대 분석 포함. 파일: {path.name}")


def run_check():
    print("공공데이터포털 서비스별 연결 점검\n")
    ok_all, limited, other = True, 0, 0
    for name, ok, msg, fields in g2b.check():
        ok_all &= ok
        quota = not ok and ("429" in msg or "LIMITED_NUMBER" in msg)
        limited += quota
        other += (not ok and not quota)
        msg = "오늘 조회 한도 다 씀 → 자정 지나면 자동으로 풀림 (고칠 것 없음)" if quota else msg
        print(f"  {'O' if ok else ('-' if quota else 'X')}  {name:<22} {msg}")
        if fields:
            logging.getLogger(__name__).info("%s 필드: %s", name, ", ".join(fields))
    print()
    if ok_all:
        print("모두 정상입니다. 2_지금추적.bat 을 실행하세요.")
    elif not other:
        print(f"연결은 모두 정상입니다. '-' {limited}개는 오늘 쓸 수 있는 조회 횟수를 다 쓴 것뿐이라 내일 자동으로 풀립니다.")
    else:
        print("X 표시된 서비스는 data.go.kr 에서 '활용신청'을 해 주세요. (README 2단계)\n"
              "신청 직후 1~2시간은 'SERVICE_KEY_IS_NOT_REGISTERED' 가 뜰 수 있어요. 잠시 후 다시 점검하세요.")


def run_selftest():
    rules = R.load_rules()
    sample = [
        {"_src": "bid", "_kind": "용역", "bidNtceNm": "2026년 북구청 청사 이전 이사용역", "dminsttNm": "대구광역시 북구",
         "ntceInsttNm": "대구광역시 북구", "bidNtceNo": "R26BK0001", "bidNtceOrd": "000", "presmptPrce": "45000000",
         "cntrctCnclsMthdNm": "수의계약(소액) 여성기업", "ntceInsttOfclNm": "홍길동", "ntceInsttOfclTelNo": "053-000-0000"},
        {"_src": "award", "_kind": "공사", "bidNtceNm": "중대범죄수사청 대구청 사무환경 조성 건축공사",
         "dminsttNm": "중대범죄수사청", "ntceInsttNm": "조달청 대구지방조달청", "bidwinnrNm": "(주)예시건설",
         "bidwinnrTelNo": "053-111-1111", "bidNtceNo": "R26BK0002"},
        {"_src": "pre", "_kind": "공사", "prdctClsfcNoNm": "구미 인동생활문화센터 리모델링 공사",
         "rlDminsttNm": "경상북도 구미시", "bfSpecRgstNo": "123456"},
        {"_src": "bid", "_kind": "공사", "bidNtceNm": "달서구 도로 포장공사", "dminsttNm": "대구광역시 달서구"},
        {"_src": "bid", "_kind": "용역", "bidNtceNm": "서울시청 사무실 이전 용역", "dminsttNm": "서울특별시"},
        {"_src": "bid", "_kind": "용역", "bidNtceNm": "안동시립박물관 소장품 이전", "dminsttNm": "경상북도 안동시"},
    ]
    recs = R.evaluate(sample, rules)
    for r in recs:
        print(f"{r['점수']:>3} {r['등급']} [{r['출처']}] {r['제목']} / {r['지역']} / {r['이유']}")
    return recs


def main():
    try:  # 키 없는 복사본에서 실행했으면 진짜 폴더에서 대신 실행 (복사본은 절대 쓰지 않음)
        import backup
        real = backup.real_root()
        if real and "--selftest" not in sys.argv:
            print(f"여기는 키가 없는 복사본이에요 → 진짜 폴더({real})에서 대신 실행합니다.")
            import subprocess
            sys.exit(subprocess.call([sys.executable, str(real / "src" / "main.py")] + sys.argv[1:], cwd=str(real)))
        backup.remember_root()
    except SystemExit:
        raise
    except Exception as e:
        logging.warning("폴더 확인 건너뜀: %s", e)
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--history", type=int)
    ap.add_argument("--contracts", type=int)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--budget", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--calllist", action="store_true")
    ap.add_argument("--mail", action="store_true")
    ap.add_argument("--mailtest", action="store_true")
    ap.add_argument("--sentcheck", action="store_true")
    ap.add_argument("--dm", action="store_true")
    ap.add_argument("--scan", type=int)
    ap.add_argument("--dmdone")
    ap.add_argument("--dmundo", action="store_true")
    ap.add_argument("--s2b", type=int)
    ap.add_argument("--dmfile", nargs="?", const="auto")
    a = ap.parse_args()
    setup_log(a.quiet)
    global QUIET
    QUIET = a.quiet
    try:
        if a.selftest:
            run_selftest()
        elif a.scan:
            run_scan(a.scan)
        elif a.dm:
            import dm
            dm.write()
        elif a.s2b:
            import s2b
            import report
            srows, serr = s2b.collect(a.s2b)
            recs = s2b.to_recs(srows)
            recs.sort(key=lambda r: (-r["점수"], r["마감일"] or "9999"))
            day = f"{R.today()}_학교장터{a.s2b}일"
            page = report.write_html(recs, serr, day, {r["_key"] for r in recs})
            print(f"학교장터 이사·이전 견적요청 {len(recs)}건 (대구·경북 {sum(r['등급'] == '즉시' for r in recs)}건) → {page}")
            for r in recs:
                print(f"  [{r['등급']}] {r['제목']} / {r['수요기관']} / 마감 {r['마감일'] or '-'} / 번호 {r['번호']}")
            for e in serr:
                print("  ⚠", e)
            if not QUIET:
                import webbrowser
                webbrowser.open(page.resolve().as_uri())
        elif a.dmfile:
            import dm
            import libraries
            libraries.load()  # 도서관은 금방 받아짐 (승인 직후에도 바로 반영)
            (config.OUTPUT / "_다음묶음.txt").unlink(missing_ok=True)  # 지난번 묶음이 남아 잘못 열리지 않게
            label = dm.next_label() if a.dmfile == "auto" else a.dmfile
            path, pdf, n = dm.upload_file(label) if label else (None, "", 0)
            if not path:
                print("보낼 묶음이 없어요 (모두 보냈거나 주소록이 비어 있음).")
            else:
                (config.OUTPUT / "_다음묶음.txt").write_text(f"{label}\n{path}\n{pdf}\n{n}", encoding="utf-8")
                print(f"이번에 보낼 묶음: {label} ({n}곳)\n  올릴 주소 파일: {path}\n  올릴 PDF: docs\\우편DM\\{pdf}")
        elif a.dmundo:
            import dm
            dm.undo_last()
        elif a.dmdone:
            import dm
            dm.mark_sent(a.dmdone)
            calllist.write()
        elif a.sentcheck:
            import mailer
            mailer.check_sent_box(days=7)
            calllist.write()
        elif a.mail or a.mailtest:
            import mailer
            n = mailer.run(test=a.mailtest)
            if n and not a.mailtest:
                calllist.write()
        elif a.calllist:
            import neis
            neis.load(force=True)
            p, n = calllist.write()
            print(f"영업 콜리스트 {n}곳 → 영업DB 맨 앞 '콜리스트' 시트\n{p}")
        elif a.check:
            run_check()
        elif a.history:
            run_history(a.history)
        elif a.contracts:
            import dm
            BACKFILL.unlink(missing_ok=True)
            print(f"지난 {a.contracts}개월 이사·이전 계약 기관을 받는 중... (10~30분)")
            b_new, b_done, b_err = backfill_contracts(R.load_rules(), months=a.contracts)
            dm.write()
            rep, path = contract_report()
            print(f"\n새로 {b_new}곳 · {b_done}/{a.contracts}개월 완료" + (f" (조회 한도·연결 실패 → 내일 자동으로 이어서: {b_err[0][:80]})" if b_err else ""))
            print(rep)
            notifier.notify(f"[계약기관 편지 대상]\n{rep}")
            if not QUIET:
                os.startfile(path) if hasattr(os, "startfile") else None
        elif a.budget:
            import budget
            b_msg, b_err = budget.scan(force=True)
            print("\n".join(b_msg) or "새로 잡힌 이전·리모델링 예산 사업이 없어요. (전체 목록: output\\예산_이전사업.xlsx)")
            for e in b_err[:5]:
                print("  ⚠", e)
            if not os.getenv("LOFIN_KEY"):
                print("LOFIN_KEY 가 없어요 → 19_예산키넣기.bat")
        elif a.report:
            rep, path = contract_report()
            print(rep)
            notifier.notify(f"[계약기관 편지 대상]\n{rep}")
            if not QUIET and hasattr(os, "startfile"):
                os.startfile(path)
        else:
            run_daily()
    except Exception as e:  # 자동실행 중 멈추면 알림
        logging.exception("실행 실패")
        notifier.notify(f"[나라장터 추적] 실행 실패: {e}")
        raise


if __name__ == "__main__":
    main()
