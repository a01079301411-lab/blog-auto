"""기록 파일(JSON)을 안전하게 읽고 쓴다.
- 쓰기: 임시 파일에 다 쓴 뒤 한 번에 바꿔치기 → 도중에 꺼져도 기존 파일이 깨지지 않는다.
- 읽기: 파일이 깨졌으면 백업에서 가장 최근의 멀쩡한 것을 찾아 쓴다."""
import json
import logging
import os
import re
import time

from config import ROOT

log = logging.getLogger(__name__)


class BrokenFile(RuntimeError):
    """기록이 깨졌는데 되살릴 백업도 없음."""


def _swap(tmp, path):
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # 백신·백업 프로그램이 잠깐 잡고 있는 경우
            if attempt == 4:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.3 * (attempt + 1))


def save_json(path, data, indent=None):
    tmp = path.with_name(f"~{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
    _swap(tmp, path)


def _from_backup(path):
    import backup
    rel = path.relative_to(ROOT)
    days = sorted((d for h in backup.homes() if h.exists() for d in h.iterdir()
                   if d.is_dir() and re.fullmatch(r"\d{4}-\d\d-\d\d", d.name)), key=lambda d: d.name, reverse=True)
    for d in days:
        try:
            return json.loads((d / rel).read_text(encoding="utf-8")), d
        except (OSError, ValueError):
            continue
    return None, None


def load_json(path, default, strict=False, recover_missing=False):
    """반환 (자료, 되살렸는지). 깨졌고 백업도 없으면: strict 면 BrokenFile, 아니면 default."""
    broken = True
    try:
        return json.loads(path.read_text(encoding="utf-8")), False
    except FileNotFoundError:
        if not recover_missing:
            return default, False
        broken = False
    except ValueError:
        pass
    data, src = _from_backup(path)
    if broken:
        try:
            path.with_name(path.name + ".손상").write_bytes(path.read_bytes())
        except OSError:
            pass
    if data is not None:
        log.warning("%s 을(를) 백업 %s 에서 되살림", path.name, src)
        return data, True
    if broken and strict:
        raise BrokenFile(f"{path.name} 이 깨졌고 되살릴 백업이 없어요.")
    return default, False


def save_book(wb, path, fallback=True):
    """엑셀 저장. 그 파일이 엑셀에 열려 있으면 '이름_시각.xlsx' 로 따로 저장한다. 반환: 실제 저장한 경로."""
    tmp = path.with_name(f"~tmp{os.getpid()}_{path.name}")
    wb.save(tmp)
    try:
        os.replace(tmp, path)
        return path
    except PermissionError:
        if not fallback:
            tmp.unlink(missing_ok=True)
            raise
        alt = path.with_name(f"{path.stem}_{time.strftime('%H%M%S')}{path.suffix}")
        os.replace(tmp, alt)
        print(f"{path.name} 이(가) 엑셀에 열려 있어서 {alt.name} 로 저장했어요.")
        return alt
