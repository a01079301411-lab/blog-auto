"""전화 추적: 글마다 짧은 번호(B12)를 붙이고, 전화가 오면 그 번호를 적어 어떤 글·주제가 전화를 만드는지 본다.

1. 글을 쓸 때 프로그램이 마지막 전화번호 줄 아래에 한 줄을 넣는다:
   "전화 주실 때 '블로그 B12 보고 연락드려요'라고 말씀해 주시면, 이 글에서 보신 내용 기준으로 바로 안내해 드립니다."
   (번호는 발행 기록 data/history.json 에 같이 남는다)
2. 전화를 받으면 9_전화기록.bat 을 눌러 번호를 적는다 (번호를 모르면 '모름'). 계약이 되면 같은 번호로 '계약'을 적는다.
3. 같은 창에 글별·분야별·키워드별 전화 수가 나온다. 검색 성과 확인(5번)과 텔레그램 알림에도 요약이 붙는다.

사용: python src/calls.py            → 기록하고 보고서
      python src/calls.py B12 계약  → 바로 적기
"""
import json
import re
import sys
from collections import Counter
from datetime import datetime

import history
from config import DATA_DIR

CALLS_FILE = DATA_DIR / "calls.json"
PREFIX = "B"
CODE_RE = re.compile(rf"^{PREFIX}(\d+)$")
LINE = "전화 주실 때 '블로그 {code} 보고 연락드려요'라고 말씀해 주시면, 이 글에서 보신 내용 기준으로 바로 안내해 드립니다."


def next_code():
    """다음 글 번호. 발행 기록에 남은 가장 큰 번호 + 1 (기록이 없으면 지금까지 글 수 + 1)."""
    records = history.load()
    nums = [int(m.group(1)) for r in records for m in [CODE_RE.match(r.get("code", ""))] if m]
    return f"{PREFIX}{(max(nums) if nums else len(records)) + 1}"


def add_code(post, code, phone):
    """마지막 전화번호 줄 바로 아래에 추적 문장을 넣는다 (없으면 맨 끝). 이미 있으면 그대로."""
    if f"블로그 {PREFIX}" in post["body"]:
        return post
    lines = post["body"].rstrip().split("\n")
    at = max((i for i, line in enumerate(lines) if phone and phone in line), default=len(lines) - 1)
    lines[at + 1:at + 1] = [LINE.format(code=code)]
    post["body"] = "\n".join(lines) + "\n"
    post["code"] = code
    return post


def _load():
    try:
        return json.loads(CALLS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def record(code, kind="전화", memo=""):
    code = code.strip().upper()
    if code not in ("모름",) and not CODE_RE.match(code):
        code = f"{PREFIX}{code}" if code.isdigit() else code
    calls = _load()
    calls.append({"t": datetime.now().isoformat(timespec="minutes"), "code": code, "kind": kind, "memo": memo})
    CALLS_FILE.write_text(json.dumps(calls, ensure_ascii=False, indent=1), encoding="utf-8")
    return code


def section_calls(days=60):
    """분야별 전화 수 (주제 고르기에 쓴다). 번호를 말한 전화만."""
    calls = [c for c in _load() if c["kind"] == "전화" and c["code"] != "모름"
             and datetime.fromisoformat(c["t"]).timestamp() >= datetime.now().timestamp() - days * 86400]
    posts = {r.get("code"): r for r in history.load() if r.get("code")}
    out = Counter()
    for c in calls:
        section = (posts.get(c["code"], {}).get("section") or "").split(" ")[0]
        if section:
            out[section] += 1
    return out


def summary(days=None):
    """보고서 줄 목록과 텔레그램용 한 줄."""
    calls = _load()
    if days:
        cutoff = datetime.now().timestamp() - days * 86400
        calls = [c for c in calls if datetime.fromisoformat(c["t"]).timestamp() >= cutoff]
    posts = {r.get("code"): r for r in history.load() if r.get("code")}
    phone = Counter(c["code"] for c in calls if c["kind"] == "전화")
    won = Counter(c["code"] for c in calls if c["kind"] == "계약")
    by_section, by_keyword = Counter(), Counter()
    for code, n in phone.items():
        if code == "모름":
            continue
        r = posts.get(code, {})
        by_section[(r.get("section") or "알 수 없음").split(" ")[0]] += n
        by_keyword[r.get("keyword") or "알 수 없음"] += n
    total, unknown = sum(phone.values()), phone.get("모름", 0)
    lines = [f"## 전화 추적{f' (최근 {days}일)' if days else ''}", "",
             f"블로그 보고 온 전화 {total}통 (번호를 말한 전화 {total - unknown}통, 모름 {unknown}통), 계약 {sum(won.values())}건", ""]
    if total:
        lines += ["| 글 번호 | 전화 | 계약 | 제목 |", "|---|---|---|---|"]
        lines += [f"| {c} | {n} | {won.get(c, 0)} | {posts.get(c, {}).get('title', '')} |" for c, n in phone.most_common(20)]
        lines += ["", "| 분야 | 전화 |", "|---|---|"] + [f"| {k} | {v} |" for k, v in by_section.most_common()]
        lines += ["", "| 메인 키워드 | 전화 |", "|---|---|"] + [f"| {k} | {v} |" for k, v in by_keyword.most_common(10)]
        silent = [r.get("code") for r in posts.values() if r.get("code") not in phone][:15]
        if silent:
            lines += ["", "아직 전화가 없는 글: " + ", ".join(silent)]
    short = (f"[전화 추적] 블로그 전화 {total}통, 계약 {sum(won.values())}건"
             + (f" · 가장 많은 분야: {by_section.most_common(1)[0][0]}" if by_section else ""))
    return lines, short


def main():
    args = sys.argv[1:]
    if args:
        code = record(args[0], args[1] if len(args) > 1 and args[1] in ("전화", "계약") else "전화",
                      " ".join(a for a in args[1:] if a not in ("전화", "계약")))
        print(f"적었어요: {code}")
    else:
        print("블로그 보고 온 전화를 적어요. 손님이 말한 번호(예: B12)를 넣으세요. 모르면 '모름', 그만하려면 그냥 엔터.")
        while True:
            code = input("글 번호: ").strip()
            if not code:
                break
            won = input("계약까지 됐나요? (예/아니요, 엔터=아니요): ").strip().startswith("예")
            memo = input("메모 (없으면 엔터): ").strip()
            code = record(code, "전화", memo)
            if won:
                record(code, "계약", memo)
            print(f"적었어요: {code} 전화" + (" + 계약" if won else ""))
    lines, short = summary()
    print("\n" + "\n".join(lines))


if __name__ == "__main__":
    main()
