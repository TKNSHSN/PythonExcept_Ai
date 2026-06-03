"""Cache and execute per-call-site prehandler scripts.

When the AI decides ``write_prehandler``, the snippet is stored at
``<cache_dir>/<fingerprint>.py``. On the next exception with the same
fingerprint, the handler runs that snippet *before* re-asking the AI — if the
snippet succeeds, the AI is never called and the original statement is
re-attempted with the patched locals.

The snippet receives a dict-like ``ctx`` containing:

- ``ctx['locals']``    — the failing frame's locals (mutable; changes flow back)
- ``ctx['exception']`` — the exception instance
- ``ctx['result']``    — set this to short-circuit and return a value

It must define no top-level imports beyond the safe-list when
``PYEXCEPT_AI_ALLOW_UNSAFE`` is false.
"""

from __future__ import annotations

import builtins
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from .config import get_config

_SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in (
        "abs", "all", "any", "bool", "bytes", "dict", "enumerate", "filter",
        "float", "int", "isinstance", "issubclass", "len", "list", "map",
        "max", "min", "range", "repr", "reversed", "round", "set", "sorted",
        "str", "sum", "tuple", "type", "zip", "print",
    )
}
_SAFE_MODULES = {"json", "re", "math", "datetime", "itertools", "functools", "collections"}


@dataclass
class PrehandlerResult:
    ran: bool
    succeeded: bool
    result: Any = None
    error: Optional[str] = None
    mutated_locals: Dict[str, Any] = field(default_factory=dict)


def _cache_path(fingerprint: str) -> Path:
    cfg = get_config()
    return cfg.cache_dir / f"{fingerprint}.py"


def _meta_path(fingerprint: str) -> Path:
    cfg = get_config()
    return cfg.cache_dir / f"{fingerprint}.json"


def save_prehandler(
    fingerprint: str,
    source: str,
    *,
    reasoning: str,
    exc_type: str,
) -> Path:
    path = _cache_path(fingerprint)
    path.write_text(source, encoding="utf-8")
    meta = {
        "fingerprint": fingerprint,
        "exc_type": exc_type,
        "reasoning": reasoning,
        "saved_at": time.time(),
        "runs": 0,
        "successes": 0,
    }
    _meta_path(fingerprint).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return path


def has_prehandler(fingerprint: str) -> bool:
    return _cache_path(fingerprint).exists()


def _load_source(fingerprint: str) -> Optional[str]:
    path = _cache_path(fingerprint)
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8")


def _update_meta(fingerprint: str, *, success: bool) -> None:
    p = _meta_path(fingerprint)
    if not p.exists():
        return
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    meta["runs"] = int(meta.get("runs", 0)) + 1
    if success:
        meta["successes"] = int(meta.get("successes", 0)) + 1
    p.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def _build_namespace(ctx: Dict[str, Any]) -> Dict[str, Any]:
    cfg = get_config()
    if cfg.allow_unsafe:
        return {"__builtins__": builtins.__dict__, "ctx": ctx}
    safe_ns: Dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "ctx": ctx,
    }
    for mod_name in _SAFE_MODULES:
        try:
            safe_ns[mod_name] = __import__(mod_name)
        except ImportError:
            pass
    return safe_ns


def run_prehandler(
    fingerprint: str,
    *,
    frame_locals: Dict[str, Any],
    exception: BaseException,
) -> PrehandlerResult:
    source = _load_source(fingerprint)
    if source is None:
        return PrehandlerResult(ran=False, succeeded=False)

    ctx: Dict[str, Any] = {
        "locals": dict(frame_locals),
        "exception": exception,
        "result": _NoResult,
    }
    ns = _build_namespace(ctx)
    try:
        exec(compile(source, f"<prehandler:{fingerprint}>", "exec"), ns, ns)
    except Exception as exc:
        _update_meta(fingerprint, success=False)
        return PrehandlerResult(
            ran=True, succeeded=False, error=f"{type(exc).__name__}: {exc}"
        )

    _update_meta(fingerprint, success=True)
    return PrehandlerResult(
        ran=True,
        succeeded=True,
        result=None if ctx["result"] is _NoResult else ctx["result"],
        mutated_locals=ctx["locals"],
    )


class _NoResultSentinel:
    def __repr__(self) -> str:
        return "<no result>"


_NoResult = _NoResultSentinel()
