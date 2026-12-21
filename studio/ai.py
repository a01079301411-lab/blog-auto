"""Claude 호출 공통 부분."""
from __future__ import annotations

import json
import os

MODEL = "claude-opus-5-5"

import threading
import time

# 동시에 너무 많이 부르면 요금제의 분당 한도(429)에 걸려 전부 실패한다 → 동시 호출은 2개까지, 걸리면 기다렸다 다시
_GATE = threading.Semaphore(2)
ERRORS: list[str] = []  # 이번 실행에서 난 AI 오류 (검수표에 이유를 적는다)


def available() -> bool:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _client(client=None):
    if client is not None:
        return client
    import anthropic
    return anthropic.Anthropic(max_retries=2)


def image(b64: str) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}}


def ask(system: str, content, schema: dict, *, client=None, effort: str = "high",
        max_tokens: int = 32000) -> dict | None:
    """JSON 스키마에 맞는 답을 받는다. 실패하면 None (프로그램은 규칙만으로 계속 진행)."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    msg = None
    for attempt in range(6):
        try:
            with _GATE, _client(client).beta.messages.stream(
                model=MODEL,
                max_tokens=max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                thinking={"type": "adaptive"},
                output_config={"effort": effort,
                               "format": {"type": "json_schema", "schema": schema}},
                system=system,
                messages=[{"role": "user", "content": content}],
            ) as stream:
                msg = stream.get_final_message()
            break
        except Exception as e:  # API 키 없음, 한도 초과, 네트워크 오류 등
            status = getattr(e, "status_code", None)
            text = f"{type(e).__name__}{f' {status}' if status else ''}: {str(e)[:200]}"
            retry = status in (408, 409, 429, 500, 502, 503, 504, 529) or type(e).__name__ in (
                "APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError", "OverloadedError")
            if not retry or attempt == 5:
                print(f"  (AI 호출 실패: {text})", flush=True)
                ERRORS.append(text)
                return None
            wait = 20.0 * (attempt + 1)
            try:
                wait = max(wait, float(e.response.headers.get("retry-after", 0)))
            except Exception:
                pass
            print(f"  (AI 한도/연결 문제로 {wait:.0f}초 기다렸다 다시 시도: {text[:80]})", flush=True)
            time.sleep(min(wait, 120))
    if msg is None:
        return None
    if msg.stop_reason not in ("end_turn", None):
        print(f"  (AI 답변이 끝나지 않음: {msg.stop_reason})", flush=True)
        return None
    text = next((b.text for b in msg.content if getattr(b, "type", "") == "text"), "")
    try:
        return json.loads(text)
    except ValueError:
        return None


def obj(props: dict, optional: tuple = ()) -> dict:
    return {"type": "object", "properties": props,
            "required": [k for k in props if k not in optional], "additionalProperties": False}


def arr(item: dict) -> dict:
    return {"type": "array", "items": item}


S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}
B = {"type": "boolean"}


def nullable(t: dict) -> dict:
    return {"anyOf": [t, {"type": "null"}]}
