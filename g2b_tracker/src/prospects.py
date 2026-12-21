"""이전 예정 기관 목록 (data/prospects.json).
매일 추적에서 '앞으로 이사·집기 이전이 생길' 대구·경북 기관을 모은다:
발주계획·사전규격·입찰공고·학교장터 중 이사 직접 발주, 이전·개청, 리모델링·공간재구조화 등 선행공사.
이 기관들은 우편 DM '이전예정' 묶음으로 가장 먼저, 전용 편지(우편DM_이전예정_*.pdf)로 보낸다."""
import json
from datetime import date, timedelta

from config import DATA

STORE = DATA / "prospects.json"
KEEP_DAYS = 365
SRC = ("발주계획", "사전규격", "입찰공고", "학교장터")


def _name(n):
    return "".join((n or "").split())


def load():
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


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
        if not region or region in ("타지역", "전국 공고"):
            continue
        org = (r.get("수요기관") or r.get("공고기관") or "").strip()
        if not org:
            continue
        key = _name(org)
        cur = db.get(key)
        if not cur:
            new += 1
            cur = db[key] = {"기관": org, "첫발견": today}
        cur.update({"사업": (r.get("제목") or "")[:80], "출처": r.get("출처", ""), "최근": today,
                    "담당": r.get("담당자", "") or cur.get("담당", ""), "전화": r.get("담당전화", "") or cur.get("전화", ""),
                    "지역": region, "점수": max(r.get("점수", 0), cur.get("점수", 0))})
    cut = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    db = {k: v for k, v in db.items() if v.get("최근", "") >= cut}
    STORE.write_text(json.dumps(db, ensure_ascii=False, indent=0), encoding="utf-8")
    return new


def _core(name):
    """'대구광역시교육청 대구고등학교' → '대구고등학교' 처럼 맨 끝 기관명."""
    parts = (name or "").split()
    return _name(parts[-1] if parts else name)


def match(addr_rows):
    """주소록 행(받는분·주소)과 이전 예정 기관을 이름으로 맞춘다. 반환 [(예정기관 dict, 주소행 or None)]."""
    index = {}
    for row in addr_rows:
        n = _name(row["받는분"])
        for suf in ("행정실", "총무과", "총무팀", "관장님", "회계과", "재무과", "총무담당", "담당"):
            n = n.replace(suf, "")
        index.setdefault(n, row)
    out = []
    for p in sorted(load().values(), key=lambda x: (-x.get("점수", 0), x.get("기관", ""))):
        core = _core(p["기관"])
        row = index.get(core) or next((v for k, v in index.items()
                                       if len(core) >= 3 and len(k) >= 3 and (core in k or k in core)), None)
        out.append((p, row))
    return out
