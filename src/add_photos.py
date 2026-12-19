"""사진 없이 올라간 글에 사진 넣기 (글은 지우지도 다시 올리지도 않는다 — 네이버 '수정'으로 사진만 넣는다).

1. 최근 30일에 발행한 글을 하나씩 열어 본문 사진이 0장인 글을 찾는다.
2. 그 글의 주제에 맞는 회사 사진(현장·공용 폴더, 아직 다른 글에 안 쓴 사진, 개인정보 사진 제외)을 고른다.
3. 글 수정 화면에서 사진 설명과 가장 잘 맞는 문단 바로 아래에 사진을 넣는다 (최대 4장, 아래 문단부터).
4. 저장하고, 넣은 사진은 기록에 남겨 다른 글에 다시 쓰지 않는다. 결과는 텔레그램으로 알린다.
사용: python src\\add_photos.py   (9_사진없는글고치기.bat)  /  --dry-run 이면 찾기만 한다
"""
import argparse
import logging
import re
import sys

import history
import notifier
import photos
import publisher
from config import BLOG_ID

log = logging.getLogger("add_photos")
WANT = 4
DAYS = 30


def _number(url):
    m = re.search(r"logNo=(\d{9,})|/(\d{9,})", url or "")
    return (m.group(1) or m.group(2)) if m else ""


def count_photos(page, number):
    """발행된 글 화면에서 본문 사진 수 (못 열면 None)."""
    try:
        page.goto(f"https://blog.naver.com/PostView.naver?blogId={BLOG_ID}&logNo={number}",
                  wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
        return page.evaluate("""() => document.querySelectorAll(
            '.se-main-container .se-image img, .se-main-container img.se-image-resource, #postViewArea img').length""")
    except Exception:
        return None


def topic_of(record):
    return {"topic": record.get("topic", ""), "keyword": record.get("keyword", ""),
            "question": record.get("question", ""), "section": record.get("section", "") or record.get("topic", ""),
            "sub_keywords": []}


def _places(editor, descriptions, files):
    """사진마다 넣을 문단 번호 (설명과 가장 잘 맞는 문단, 서로 다른 문단). [(문단 번호, 파일)]"""
    paragraphs = editor.locator(publisher.BODY_PARAGRAPH)
    texts = []
    for i in range(paragraphs.count()):
        try:
            texts.append(paragraphs.nth(i).inner_text().strip())
        except Exception:
            texts.append("")
    candidates = [i for i, t in enumerate(texts) if len(t) >= 15 and "010" not in t]  # 전화번호 줄·짧은 줄 제외
    if not candidates:
        return []
    chosen, taken = [], set()
    for f in files:
        desc = descriptions.get(f.name, "")
        best = max(((photos.relevance(desc, texts[i]), i) for i in candidates if i not in taken), default=(0, None))
        if best[1] is not None and best[0] >= 0.1:
            chosen.append((best[1], f))
            taken.add(best[1])
        if len(chosen) >= WANT:
            break
    if len(chosen) < 3:  # 잘 맞는 문단이 적으면 남은 사진을 글 전체에 고르게 (문단 사이 간격을 띄워서)
        rest = [f for f in files if f not in [c[1] for c in chosen]]
        free = [i for i in candidates if i not in taken]
        step = max(1, len(free) // (3 - len(chosen) + 1))
        for k, i in enumerate(free[step::step]):
            if len(chosen) >= 3 or k >= len(rest):
                break
            chosen.append((i, rest[k]))
    return sorted(chosen, key=lambda c: -c[0])  # 아래 문단부터 넣어야 위 문단 번호가 안 밀린다


def fix_post(page, record):
    number = _number(record.get("url"))
    topic = topic_of(record)
    photo_set = photos.add_descriptions(photos.pick(topic))
    if not photo_set:
        return f"사진 폴더에서 이 주제에 맞는 안 쓴 사진을 못 찾았어요: {record.get('title')}"
    descriptions = photo_set.get("descriptions") or {}
    editor = None
    for url in (f"https://blog.naver.com/{BLOG_ID}/{number}?Redirect=Update",
                f"https://blog.naver.com/PostUpdateForm.naver?blogId={BLOG_ID}&logNo={number}"):
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        editor = publisher.find_editor(page, seconds=20)
        if editor:
            break
    if editor is None:
        return f"글 수정 화면을 못 열었어요 ({record.get('title')}). 화면: {publisher.screenshot(page, 'addphoto_open')}"
    publisher.pause(page)
    for selector in publisher.POPUP_CLOSE:
        publisher.click_first(editor, [selector], timeout=1500)
    if editor.locator(publisher.IMAGE_COMPONENT).count():
        return f"이미 사진이 있어서 건너뛰었어요: {record.get('title')}"
    plan = _places(editor, descriptions, photo_set["files"])
    if not plan:
        return f"사진을 넣을 문단을 못 찾았어요: {record.get('title')}. 화면: {publisher.screenshot(page, 'addphoto_noplace')}"
    spare = [f for f in photo_set["files"] if f not in [p for _, p in plan]]
    added, why = [], []
    for index, path in plan:
        local = photos.prepare_upload(path)
        while local is None and spare:  # 구글 드라이브에서 못 읽은 사진이면 다음 사진으로
            why.append(f"{path.name} 파일을 못 읽음")
            path = spare.pop(0)
            local = photos.prepare_upload(path)
        if local is None:
            why.append(f"{path.name} 파일을 못 읽음")
            continue
        paragraph = editor.locator(publisher.BODY_PARAGRAPH).nth(index)
        if not publisher.click_text(paragraph):
            why.append("문단을 못 누름")
            continue
        page.keyboard.press("End")
        if publisher.insert_photo(page, editor, local, descriptions.get(path.name, "")):
            added.append(path.name)
        else:
            why.append(publisher.LAST_PHOTO_ERROR.get("why") or "사진 넣기 실패")
    if not added:
        reason = " / ".join(dict.fromkeys(why)) or "이유 모름"
        return (f"사진을 넣지 못했어요: {record.get('title')} — 이유: {reason}. "
                f"화면: {publisher.screenshot(page, 'addphoto_fail')}")
    publisher.open_publish_layer(page, editor)
    if not publisher.click_first(editor, publisher.CONFIRM_BUTTON, pick_last=True):
        return f"사진 {len(added)}장을 넣었지만 저장 버튼을 못 찾았어요: {record.get('title')}. 화면: {publisher.screenshot(page, 'addphoto_save')}"
    for _ in range(60):
        page.wait_for_timeout(1000)
        if not publisher.still_writing(page):
            break
    record["photos"] = list(record.get("photos") or []) + added  # 다른 글에 같은 사진을 다시 쓰지 않게
    return f"사진 {len(added)}장 넣음: {record.get('title')}"


def run(dry_run=False):
    records = history.load()
    recent = [r for r in history.within_days(records, DAYS)
              if r.get("result") == "published" and _number(r.get("url"))]
    results, todo = [], []
    with publisher.open_browser() as page:
        page.on("dialog", lambda d: d.accept())  # 수정 화면을 떠날 때 뜨는 확인 창
        for r in recent:
            n = count_photos(page, _number(r["url"]))
            log.info("%s → 사진 %s장", r.get("title"), "?" if n is None else n)
            if n == 0:
                todo.append(r)
        if dry_run:
            print("사진 없는 글:", [r.get("title") for r in todo])
            return
        for r in todo:
            try:
                results.append(fix_post(page, r))
            except Exception as e:
                results.append(f"오류 ({r.get('title')}): {e.__class__.__name__}")
            history.save(records)  # 넣은 사진 기록 (한 편 끝날 때마다)
    message = ("[이사 블로그] 사진 없는 글 고치기\n" + ("\n".join(f"- {x}" for x in results) if results
                                                 else f"최근 {DAYS}일 글 {len(recent)}편 중 사진 없는 글이 없어요."))
    print(message)
    notifier.notify(message)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(sys.stdout)])
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    run(ap.parse_args().dry_run)
