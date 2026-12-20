"""규칙(rules.json)과 사용자 설정(settings.ini의 [studio])을 읽는다."""
from __future__ import annotations

import configparser
import copy
import functools
import json
import os

PKG = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG)
RULES_FILE = os.path.join(PKG, "rules.json")
# 사용자가 기준을 바꾸고 싶으면 프로그램 폴더에 my_rules.json을 두면 된다 (업데이트로 덮어쓰지 않음)
USER_RULES = os.path.join(ROOT, "my_rules.json")
SETTINGS = os.path.join(ROOT, "settings.ini")


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


@functools.cache
def rules() -> dict:
    with open(RULES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    if os.path.exists(USER_RULES):
        try:
            with open(USER_RULES, encoding="utf-8") as f:
                data = _merge(data, json.load(f))
        except (OSError, ValueError) as e:
            print(f"  (my_rules.json을 읽지 못해 기본 기준을 씁니다: {e})")
    return data


DEFAULTS = {
    "format": "auto",
    "cast": "아빠=크리에이터, 첫째=크리에이터, 둘째=크리에이터, 셋째=크리에이터, 아내=크리에이터",
    "context": "",
    "model": "large-v3-turbo",
    "preview": "yes",
    "sfx": "yes",
    "bgm": "yes",
    "ai": "yes",
    "output": "",
}


def settings() -> dict:
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None)
    try:
        cp.read(SETTINGS, encoding="utf-8-sig")
    except (configparser.Error, OSError):
        pass
    out = dict(DEFAULTS)
    if cp.has_section("studio"):
        for k in DEFAULTS:
            if cp.has_option("studio", k):
                out[k] = cp.get("studio", k).strip()
    return out


def save_settings(values: dict) -> None:
    """settings.ini의 [studio] 줄 값만 바꾼다 (주석과 다른 줄은 그대로)."""
    try:
        with open(SETTINGS, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    if "[studio]" not in [l.strip() for l in lines]:
        lines = ["[studio]"] + lines
    section, seen = None, set()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
            continue
        if section == "studio" and "=" in s and not s.startswith("#"):
            key = s.split("=", 1)[0].strip()
            if key in values:
                lines[i] = f"{key} = {values[key]}"
                seen.add(key)
    idx = [l.strip() for l in lines].index("[studio]") + 1
    for k, v in values.items():
        if k not in seen and k in DEFAULTS:
            lines.insert(idx, f"{k} = {v}")
    with open(SETTINGS, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def parse_cast(text: str) -> list[dict]:
    """'아빠=크리에이터, 알바생' → [{'name':'아빠','creator':True}, {'name':'알바생','creator':False}]"""
    cast = []
    for part in (text or "").replace("\n", ",").split(","):
        part = part.strip()
        if not part:
            continue
        name, _, role = part.partition("=")
        name = name.strip()
        role = role.strip()
        creator = role.startswith("크리에이터") or role.lower() in ("creator", "c", "yes", "본인", "가족")
        cast.append({"name": name, "creator": creator, "role": role})
    return cast
