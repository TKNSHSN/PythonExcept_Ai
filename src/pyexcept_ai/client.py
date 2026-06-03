"""Minimal OpenAI-compatible chat-completions client.

Kept deliberately tiny — one POST to ``{base_url}/chat/completions`` — so the
library stays usable against OpenAI, Azure OpenAI, DeepSeek, Together, vLLM,
Ollama (with ``/v1``), and any other compatible endpoint without dragging in
a vendor SDK.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import httpx

from .config import get_config


class LLMError(RuntimeError):
    pass


SYSTEM_PROMPT = """You are an exception-handling assistant embedded inside a running Python program.

For each invocation you receive:
- The exception type, message, and traceback.
- The source line that raised, plus a window of surrounding code.
- A snapshot of local variables at the failing frame (truncated).
- A repeat counter for this exact call-site and any prior attempts' outcomes.
- The user's program log so far (truncated).

Your job is to return a single JSON object — no prose, no markdown — with this exact shape:

{
  "action": "continue" | "retry_with_patch" | "write_prehandler" | "abort",
  "patched_value": <any JSON value, optional>,
  "prehandler_code": "<python source, optional>",
  "log_message": "<one-paragraph human log>",
  "reasoning": "<one short sentence>"
}

Guidelines:
- Prefer `write_prehandler` when the same exception is likely to recur (e.g. inside a loop).
  The prehandler should be a small pure Python snippet that, when executed before the failing
  statement, normalises the inputs so the statement succeeds. It will be cached and re-run
  automatically on future exceptions at the same call-site, saving tokens.
- Use `continue` with `patched_value` for one-off recoverable errors (e.g. fall back to {}).
- Use `abort` only when the program cannot reasonably continue. Always provide a clear log_message
  explaining the root cause and what the developer should investigate.
- Never include shell commands, network calls, or filesystem mutations in prehandler_code
  unless absolutely required — the executor sandboxes them by default.
"""


def chat_json(messages: List[Dict[str, str]], *, temperature: float = 0.1) -> Dict[str, Any]:
    """Send `messages` to the configured endpoint and parse the JSON response.

    Returns the parsed object. Raises ``LLMError`` on transport, HTTP, or JSON
    failures so the handler can fall back to a safe-abort path.
    """
    cfg = get_config()
    payload: Dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    url = f"{cfg.base_url}/chat/completions"
    try:
        with httpx.Client(timeout=cfg.request_timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed: {exc}") from exc

    if resp.status_code >= 400:
        raise LLMError(f"LLM HTTP {resp.status_code}: {resp.text[:500]}")

    try:
        body = resp.json()
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as exc:
        raise LLMError(f"Malformed LLM response: {resp.text[:500]}") from exc

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # Some endpoints ignore response_format; try to salvage a JSON object.
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(content[start : end + 1])
            except json.JSONDecodeError as exc:
                raise LLMError(
                    f"Could not parse LLM JSON: {content[:500]}"
                ) from exc
        raise LLMError(f"LLM did not return JSON: {content[:500]}")


def build_messages(
    *,
    exception_type: str,
    exception_message: str,
    traceback_text: str,
    source_window: str,
    locals_snapshot: str,
    repeat_count: int,
    log_excerpt: Optional[str],
) -> List[Dict[str, str]]:
    user_payload = {
        "exception_type": exception_type,
        "exception_message": exception_message,
        "traceback": traceback_text,
        "source_window": source_window,
        "locals": locals_snapshot,
        "repeat_count": repeat_count,
        "log_excerpt": log_excerpt or "",
    }
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]
