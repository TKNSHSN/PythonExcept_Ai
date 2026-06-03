"""Core decision loop: receives an exception, decides what to do, returns a value.

Flow on each exception at call-site fingerprint ``fp``:

1. If a cached prehandler exists for ``fp`` → run it.
   - Success → return its result (no AI call).
   - Failure → fall through to the AI step, including the prehandler error
     as additional context so the model can refine.
2. If ``site.ai_calls >= MAX_AI_CALLS_PER_SITE`` → abort with a log noting
   that the site has exhausted AI attempts and needs developer attention.
3. Otherwise call the LLM with traceback + locals + log excerpt.
4. Dispatch on ``action``:
   - ``continue``        → return ``patched_value`` (or the user's fallback).
   - ``retry_with_patch``→ same as continue for now (single-shot retry).
   - ``write_prehandler``→ save the snippet, run it once, return its result.
   - ``abort``           → write a markdown log, re-raise the original.

The module also exposes ``@ai_guard`` and ``install_hook`` for users who
don't want to sprinkle ``except AIException`` everywhere.
"""

from __future__ import annotations

import functools
import sys
import time
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Optional, TypeVar

from .client import LLMError, build_messages, chat_json
from .config import get_config
from .context import extract_frame_info, get_tracker
from .exception import AIException
from .patcher import (
    PrehandlerResult,
    has_prehandler,
    run_prehandler,
    save_prehandler,
)

_F = TypeVar("_F", bound=Callable[..., Any])


@dataclass
class AIHandlerResult:
    action: str
    value: Any = None
    reasoning: str = ""
    log_message: str = ""
    fingerprint: Optional[str] = None


def _format_traceback(exc: BaseException) -> str:
    return "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    )[-4000:]


def _format_locals(d: dict) -> str:
    return "\n".join(f"{k} = {v}" for k, v in d.items())


def _write_log(message: str, *, exc: BaseException, reasoning: str) -> str:
    cfg = get_config()
    ts = time.strftime("%Y%m%dT%H%M%S")
    path = cfg.log_dir / f"{ts}_{type(exc).__name__}.md"
    body = (
        f"# {type(exc).__name__}\n\n"
        f"_AI reasoning: {reasoning}_\n\n"
        f"{message}\n\n"
        "## Traceback\n\n```\n"
        f"{_format_traceback(exc)}\n```\n"
    )
    path.write_text(body, encoding="utf-8")
    return str(path)


def _wrap(exc: BaseException) -> AIException:
    if isinstance(exc, AIException):
        return exc
    frame_info = extract_frame_info(exc.__traceback__)
    return AIException(exc, frame_info=frame_info)


def process_exception(
    ai_exc: AIException,
    *,
    fallback: Any = None,
    prior_prehandler_error: Optional[str] = None,
) -> Any:
    cfg = get_config()
    tracker = get_tracker()
    original = ai_exc.original or ai_exc
    frame = ai_exc.frame_info or extract_frame_info(original.__traceback__)

    site = tracker.record_exception(
        filename=frame.get("filename", "<unknown>"),
        lineno=frame.get("lineno", 0),
        exc_type=type(original).__name__,
        exc_message=str(original),
    )

    # 1. Cached prehandler short-circuit.
    if has_prehandler(site.fingerprint) and prior_prehandler_error is None:
        pre: PrehandlerResult = run_prehandler(
            site.fingerprint,
            frame_locals=frame.get("locals", {}),
            exception=original,
        )
        if pre.succeeded:
            site.prehandler_runs += 1
            site.prehandler_successes += 1
            tracker.log(
                f"[prehandler-hit] {site.fingerprint} "
                f"{type(original).__name__} at {site.filename}:{site.lineno}"
            )
            return pre.result if pre.result is not None else fallback
        prior_prehandler_error = pre.error
        site.prehandler_runs += 1

    # 2. Escalation cap.
    if site.ai_calls >= cfg.max_calls_per_site:
        log_path = _write_log(
            f"Call-site {site.fingerprint} exceeded the AI call budget "
            f"({cfg.max_calls_per_site}). Last decision: {site.last_action!r}. "
            f"This needs developer attention.",
            exc=original,
            reasoning=site.last_reasoning or "",
        )
        tracker.log(f"[escalate] wrote {log_path}")
        raise original

    # 3. Ask the AI.
    messages = build_messages(
        exception_type=type(original).__name__,
        exception_message=str(original),
        traceback_text=_format_traceback(original),
        source_window=frame.get("source_window", ""),
        locals_snapshot=_format_locals(frame.get("locals", {})),
        repeat_count=site.repeat_count,
        log_excerpt=tracker.log_excerpt() + (
            f"\n[prior prehandler failed: {prior_prehandler_error}]"
            if prior_prehandler_error else ""
        ),
    )
    site.ai_calls += 1
    try:
        decision = chat_json(messages)
    except LLMError as exc:
        log_path = _write_log(
            f"AI handler itself failed: {exc}. Falling back to re-raise.",
            exc=original,
            reasoning="llm-unreachable",
        )
        tracker.log(f"[llm-error] wrote {log_path}")
        raise original from exc

    action = str(decision.get("action", "abort")).lower()
    reasoning = str(decision.get("reasoning", ""))
    log_message = str(decision.get("log_message", ""))
    site.last_action = action
    site.last_reasoning = reasoning
    tracker.log(
        f"[ai] {site.fingerprint} action={action} reason={reasoning[:120]}"
    )

    if action in ("continue", "retry_with_patch"):
        value = decision.get("patched_value", fallback)
        return value

    if action == "write_prehandler":
        snippet = decision.get("prehandler_code") or ""
        if not snippet.strip():
            tracker.log("[ai] write_prehandler with empty code — aborting")
            _write_log(
                log_message or "AI requested prehandler but returned empty code.",
                exc=original,
                reasoning=reasoning,
            )
            raise original
        save_prehandler(
            site.fingerprint,
            snippet,
            reasoning=reasoning,
            exc_type=type(original).__name__,
        )
        pre = run_prehandler(
            site.fingerprint,
            frame_locals=frame.get("locals", {}),
            exception=original,
        )
        if pre.succeeded:
            return pre.result if pre.result is not None else fallback
        # Prehandler the AI just wrote failed — fall through to one more AI turn
        # using the error as additional context, but bounded by the call budget.
        return process_exception(
            ai_exc, fallback=fallback, prior_prehandler_error=pre.error
        )

    # Default: abort.
    log_path = _write_log(log_message or str(original), exc=original, reasoning=reasoning)
    tracker.log(f"[abort] wrote {log_path}")
    raise original


def ai_guard(func: _F) -> _F:
    """Decorator: any exception raised inside ``func`` is routed through the
    AI handler. Returns either ``func``'s value, the AI's patched value, or
    re-raises if the AI decides to abort.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 — intentional broad catch
            wrapped = _wrap(exc)
            return process_exception(wrapped)

    return wrapper  # type: ignore[return-value]


_prev_excepthook: Optional[Callable[..., Any]] = None


def install_hook() -> None:
    """Replace ``sys.excepthook`` with one that runs the AI handler on any
    otherwise-uncaught exception. The handler may write a log and then
    delegate to the previous hook for the final stderr render.
    """
    global _prev_excepthook
    if _prev_excepthook is not None:
        return
    _prev_excepthook = sys.excepthook

    def hook(exc_type, exc_value, tb):
        if exc_value is None:
            exc_value = exc_type()
        if getattr(exc_value, "__traceback__", None) is None:
            try:
                exc_value.__traceback__ = tb
            except Exception:
                pass
        wrapped = _wrap(exc_value)
        try:
            process_exception(wrapped)
        except BaseException:
            assert _prev_excepthook is not None
            _prev_excepthook(exc_type, exc_value, tb)

    sys.excepthook = hook
