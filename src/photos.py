"""사진 폴더에서 이번 글에 맞는 사진을 고르고, 다 쓴 폴더는 '사용완료'로 옮긴다.

폴더 규칙 (사장님이 지킬 것):
  PHOTO_DIR/
  ├─ 2026-10-01_수성구_보관이사/   ← 날짜_지역_작업종류 (폴더 이름만 규칙대로)
  │   ├─ IMG_1234.jpg             ← 사진 파일 이름은 아무거나 괜찮다. AI가 사진을 보고 무슨 사진인지 알아낸다.
  │   └─ ...
  ├─ 공용/                         ← 맞는 현장 폴더가 없을 때 쓰는 회사 사진
  │   ├─ 보관이사/  포장이사/  사무실관공서/  이전설치/   ← 글 종류별로 나눈 사진 (먼저 여기서 고름)
  │   └─ (공용 폴더 바로 안의 사진)                       ← 종류별 폴더가 비었을 때 사용
  └─ 사용완료/                     ← 다 쓴 폴더는 프로그램이 여기로 옮긴다
"""
import base64
import io
import json
import logging
import random
import shutil

from PIL import Image, ImageOps

try:  # 아이폰 사진(.heic)도 열 수 있게
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

from config import MODEL, OUTPUT_DIR, PHOTO_DIR

log = logging.getLogger(__name__)

USED_DIR_NAME = "사용완료"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
MAX_PHOTOS = 10
MAX_WIDTH = 1600
DESC_FILE = "_사진설명.json"  # AI가 본 사진 설명을 폴더 안에 저장해 두고 다시 쓴다 (비용 절약)
DESC_SCHEMA = {
    "type": "object",
    "properties": {
        "photos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "description": {"type": "string"},
                    "usable": {"type": "boolean"},
                },
                "required": ["file", "description", "usable"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["photos"],
    "additionalProperties": False,
}


def _folder_info(folder):
    parts = folder.name.split("_")
    return {
        "folder": folder,
        "region": parts[1] if len(parts) >= 3 else "",
        "kind": parts[2] if len(parts) >= 3 else "",
    }


# 폴더 작업종류 이름이 어느 서비스 묶음인지 알아보는 말들 (topics.md 섹션 이름 맨 앞 단어와 같다)
SERVICE_WORDS = {
    "보관이사": ["보관", "창고"],
    "포장이사": ["포장", "가정", "일반이사", "원룸", "아파트", "반포장", "소형", "용달", "오피스텔", "장거리"],
    "기업이사": ["사무실", "관공서", "공공기관", "청사", "기관", "기업", "학원", "병원", "학교", "회사"],
    "이전설치": ["이전설치", "침대", "에어컨", "가구", "헹거", "행거", "분해", "조립"],
}
SHARED_DIR_NAME = "공용"  # 어느 글에나 쓸 수 있는 회사 사진 (창고 전경, 차량, 작업 모습)
SHARED_COUNT = 6  # 공용 사진은 한 글에 이만큼
# 공용 폴더 안에 글 종류별로 나눈 폴더. 폴더 이름 -> 서비스 묶음은 SERVICE_WORDS 로 알아본다
SHARED_SECTORS = ["보관이사", "포장이사", "사무실관공서", "이전설치"]
DESCRIBE_BATCH = 10  # AI에게 한 번에 보여주는 사진 수


def _group(text):
    for group, words in SERVICE_WORDS.items():
        if any(w in text for w in words):
            return group
    return None


def _matches(kind, topic):
    """폴더 작업종류(보관이사, 사무실이사, 관공서이전 ...)가 주제와 맞는지."""
    if not kind:
        return False
    text = topic["topic"] + topic["keyword"] + topic["section"]
    short = kind.replace("이사", "")  # '보관이사' 폴더는 '실내보관' 주제와도 맞게
    if kind in text or (len(short) >= 2 and short in text):
        return True
    # 서비스 묶음으로 비교: '관공서이전' 폴더는 '기업이사' 주제와 맞는다
    topic_group = topic["section"].split(" ")[0] if topic.get("section") else None
    return topic_group in SERVICE_WORDS and _group(kind) == topic_group


def _images(folder):
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS)


MEMO_NAMES = ("메모.txt", "현장메모.txt", "memo.txt")  # 현장 폴더 안 사장님 메모 (있으면 후기형으로 쓴다)


def _memo(folder):
    for name in MEMO_NAMES:
        path = folder / name
        if path.exists():
            for enc in ("utf-8-sig", "cp949"):  # 메모장 저장 방식이 달라도 읽게
                try:
                    return path.read_text(encoding=enc).strip()
                except UnicodeDecodeError:
                    continue
    return ""


def _used_photo_names():
    """지금까지 발행한 글에 들어간 사진 이름. 같은 사진을 여러 글에 다시 쓰면 중복 이미지로 보일 수 있다."""
    import history
    return {name for r in history.load() for name in r.get("photos", [])}


def _bigrams(text):
    t = "".join(ch for ch in (text or "") if ch.isalnum())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def relevance(description, text):
    """사진 설명과 글(주제·소제목) 글자가 얼마나 겹치나 (두 글자 조각 기준, 0~1)."""
    a, b = _bigrams(description), _bigrams(text)
    return len(a & b) / (len(a) or 1)


def _by_relevance(folder, files, topic):
    """이미 본 사진 설명(_사진설명.json)으로 주제에 맞는 사진을 앞에, 쓰면 안 되는 사진은 뺀다. 나머지는 섞는다."""
    try:
        cache = json.loads((folder / DESC_FILE).read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    text = " ".join([topic.get("topic", ""), topic.get("keyword", ""), topic.get("question", ""),
                     " ".join(topic.get("sub_keywords") or [])])
    files = [f for f in files if cache.get(f.name, {}).get("usable", True)]
    random.shuffle(files)
    return sorted(files, key=lambda f: -relevance(cache.get(f.name, {}).get("description", ""), text))


def stock():
    """남은 사진: (안 쓴 현장 폴더 수, 아직 안 쓴 공용 사진 장수)."""
    if not PHOTO_DIR.is_dir():
        return 0, 0
    folders = [f for f in PHOTO_DIR.iterdir() if f.is_dir() and f.name not in (USED_DIR_NAME, SHARED_DIR_NAME) and _images(f)]
    shared = PHOTO_DIR / SHARED_DIR_NAME
    used = _used_photo_names()
    fresh = 0
    if shared.is_dir():
        for sub in [shared] + [p for p in shared.iterdir() if p.is_dir()]:
            fresh += len([f for f in _images(sub) if f.name not in used])
    return len(folders), fresh


def pick(topic):
    """주제에 맞는 안 쓴 현장 폴더를 고른다.
    없으면 '공용' 폴더에서 몇 장을 고른다. 그것도 없으면 None (아무 사진이나 넣지 않음)."""
    if not PHOTO_DIR.is_dir():
        log.info("사진 폴더를 찾지 못했어요: %s (.env의 PHOTO_DIR 확인)", PHOTO_DIR)
        return None
    folders = sorted(
        f for f in PHOTO_DIR.iterdir()
        if f.is_dir() and f.name not in (USED_DIR_NAME, SHARED_DIR_NAME)
    )
    for folder in folders:  # 날짜가 이름 앞에 있어서 오래된 폴더부터
        info = _folder_info(folder)
        if not _matches(info["kind"], topic):
            continue
        files = _images(folder)
        if files:  # 몇 장까지 쓸지는 add_descriptions 가 쓸 수 있는 사진만 세어서 정한다
            memo = _memo(folder)
            if memo:
                log.info("현장 메모가 있어서 현장 후기 글로 씁니다.")
            return {**info, "files": files, "memo": memo}

    names = ", ".join(f.name for f in folders) or "없음"
    log.info("이번 주제(%s)에 맞는 현장 사진 폴더가 없어요. 지금 있는 폴더: %s", topic["topic"], names)
    shared = PHOTO_DIR / SHARED_DIR_NAME
    if not shared.is_dir():
        return None
    for name in SHARED_SECTORS:  # 종류별 폴더가 없으면 만들어 둔다 (사장님이 사진만 넣으면 되게)
        (shared / name).mkdir(exist_ok=True)
    topic_group = topic["section"].split(" ")[0] if topic.get("section") else None
    topic_group = {"장거리이사": "포장이사"}.get(topic_group, topic_group)  # 장거리 이사는 포장이사 사진을 쓴다
    used = _used_photo_names()

    def fresh(files):
        """이미 다른 글에 쓴 공용 사진은 빼고 고른다."""
        new = [f for f in files if f.name not in used]
        if files and not new:
            log.info("이 공용 폴더 사진은 모두 한 번씩 썼어요. 새 사진을 넣어 주세요.")
        return new

    for sector in sorted(f for f in shared.iterdir() if f.is_dir()):
        files = fresh(_images(sector))
        if files and _group(sector.name) == topic_group:
            log.info("공용/%s 폴더(%s장)에서 최대 %s장을 골라 씁니다.", sector.name, len(files), SHARED_COUNT)
            return {"folder": sector, "region": "", "kind": sector.name,
                    "files": _by_relevance(sector, files, topic), "shared": True}  # 주제에 맞는 사진 먼저 (같은 점수끼리는 섞는다)
    files = fresh(_images(shared))
    if files:
        log.info("공용 안에 이 주제 종류 폴더 사진이 없어서, 공용 폴더(%s장)에서 최대 %s장을 골라 씁니다.",
                 len(files), SHARED_COUNT)
        return {"folder": shared, "region": "", "kind": "회사 사진",
                "files": _by_relevance(shared, files, topic), "shared": True}
    return None


def _thumbnail_b64(path, width=800):
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")  # 휴대폰 사진 회전 정보 반영
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)))
        buffer = io.BytesIO()
        img.save(buffer, "JPEG", quality=80)
    return base64.standard_b64encode(buffer.getvalue()).decode()


def _ask_ai(folder, files):
    """AI가 사진을 보고 한 줄 설명과 사용 가능 여부를 돌려준다."""
    import anthropic

    content = []
    for path in files:
        content.append({"type": "text", "text": f"사진 파일: {path.name}"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": _thumbnail_b64(path)}})
    content.append({"type": "text", "text": (
        f"이사 회사 블로그에 쓸 현장 사진이다. 폴더 이름: {folder.name}\n"
        "각 사진에 무엇이 보이는지 한국어 한 문장(25자 안팎)으로 설명한다. 보이는 것만 쓰고 추측하지 않는다.\n"
        "사람 얼굴, 차량 번호판, 집 호수나 주소, 고객 이름이 알아볼 수 있게 보이거나, "
        "흔들려서 알아볼 수 없거나, 이사와 관계없는 사진이면 usable을 false로 한다."
    )})
    client = anthropic.Anthropic(max_retries=3)
    response = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        messages=[{"role": "user", "content": content}],
        output_config={"format": {"type": "json_schema", "schema": DESC_SCHEMA}},
    )
    text = next(b.text for b in response.content if b.type == "text")
    return {p["file"]: p for p in json.loads(text)["photos"]}


def add_descriptions(photo_set):
    """사진마다 AI 설명을 붙이고, 쓰면 안 되는 사진(개인정보 등)은 뺀다. 한 번 본 사진은 다시 묻지 않는다.
    뺀 사진이 있으면 다음 사진으로 채워서, 쓸 수 있는 사진을 최대 장수까지 모은다."""
    if not photo_set:
        return photo_set
    limit = SHARED_COUNT if photo_set.get("shared") else MAX_PHOTOS
    cache_path = photo_set["folder"] / DESC_FILE
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    files, skipped = [], []
    all_files = photo_set["files"]
    for start in range(0, len(all_files), DESCRIBE_BATCH):
        batch = all_files[start:start + DESCRIBE_BATCH]
        new = [p for p in batch if p.name not in cache]
        if new:
            log.info("AI가 사진 %s장을 보고 있어요...", len(new))
            try:
                cache.update(_ask_ai(photo_set["folder"], new))
                cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as e:  # 실패해도 사진 이름만으로 계속한다
                log.warning("사진 설명을 만들지 못했어요: %s", e)
        for p in batch:
            if cache.get(p.name, {}).get("usable", True):
                files.append(p)
            else:
                skipped.append(p.name)
        if len(files) >= limit:
            break
    if skipped:
        log.info("개인정보가 보이거나 쓰기 어려운 사진은 뺐어요: %s", ", ".join(skipped))
    files = files[:limit]
    if not files:
        return None
    return {**photo_set, "files": files,
            "descriptions": {name: c["description"] for name, c in cache.items()}}


def describe(photo_set):
    """AI에게 알려줄 사진 목록 글."""
    if not photo_set:
        return "(이번 글은 사진 없음. [사진:...] 표시를 쓰지 않는다.)"
    descriptions = photo_set.get("descriptions", {})
    lines = [
        f"폴더: {photo_set['folder'].name} (지역: {photo_set['region']}, 작업: {photo_set['kind']})"
    ]
    lines += [
        f"- {p.name}" + (f": {descriptions[p.name]}" if p.name in descriptions else "")
        for p in photo_set["files"]
    ]
    if photo_set.get("memo"):
        lines += ["", "현장 기록 (사장님이 직접 적은 실제 작업 내용. 사실이다. 이 내용을 글의 중심으로 쓴다)",
                  photo_set["memo"]]
    return "\n".join(lines)


READ_FAILS = []  # 읽지 못한 사진 (알림에 이유로 쓴다)


def _local_copy(path, folder):
    """구글 드라이브 '온라인 전용' 파일은 처음 읽을 때 내려받는다 → 통째로 복사하면서 최대 3번 기다려 본다."""
    import time
    target = folder / ("_raw_" + path.name)
    for wait in (0, 5, 15):
        time.sleep(wait)
        try:
            shutil.copyfile(path, target)
            if target.stat().st_size > 1000:
                return target
        except Exception as e:
            log.info("사진을 읽지 못했어요 (%s, %s초 뒤 다시): %s", path.name, wait, e.__class__.__name__)
    return None


def prepare_upload(path):
    """올릴 사진을 항상 이 컴퓨터의 output/_upload 에 복사본으로 만든다 (가로 1600px 넘으면 줄임). 원본은 건드리지 않는다.
    사진 폴더가 구글 드라이브(스트리밍)면 크롬이 원본을 직접 못 읽어 업로드가 실패한다 (2026-12-11 사진 없는 글).
    끝내 못 읽으면 None (그 사진은 건너뛴다)."""
    upload_dir = OUTPUT_DIR / "_upload"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / (path.stem + ".jpg")
    raw = _local_copy(path, upload_dir)
    if raw is None:
        READ_FAILS.append(path.name)
        return None
    try:
        with Image.open(raw) as img:
            img = ImageOps.exif_transpose(img)  # 휴대폰 사진 회전 정보 반영 (안 하면 옆으로 누워서 올라간다)
            width = min(img.width, MAX_WIDTH)
            height = round(img.height * width / img.width)
            resized = img.convert("RGB").resize((width, height), Image.LANCZOS) if width != img.width else img.convert("RGB")
            resized.save(target, "JPEG", quality=90)
        raw.unlink(missing_ok=True)
        return target
    except Exception as e:
        log.info("사진 복사본을 줄이지 못해 복사본 그대로 올려요 (%s): %s", path.name, e.__class__.__name__)
        return raw


def mark_used(photo_set):
    if not photo_set or photo_set.get("shared"):  # 공용 사진은 계속 다시 쓴다
        return
    used_dir = PHOTO_DIR / USED_DIR_NAME
    used_dir.mkdir(exist_ok=True)
    shutil.move(str(photo_set["folder"]), str(used_dir / photo_set["folder"].name))
