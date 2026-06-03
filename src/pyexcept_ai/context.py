"""Per-call-site context tracking.

The handler keys every exception by a stable fingerprint derived from
(file, line, exception type, normalized message). The tracker records:

- repeat count within the process
- last AI decision (so we can stop calling the model after MAX_AI_CALLS_PER_SITE)
- a small ring buffer of recent program-log lines, used as additional context
  for the LLM so it can reason about the surrounding execution.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Deque, Dict, Optional

_NORMALIZE_RE = re.compile(r"0x[0-9a-fA-F]+|\d+")


def _normalize_message(msg: str) -> str:
    """Strip volatile tokens (memory addresses, integers) so the same logical
    error in a loop produces the same fingerprint across iterations.
    """
    return _NORMALIZE_RE.sub("<N>", msg or "")[:240]


def fingerprint(
    filename: str,
    lineno: int,
    exc_type: str,
    exc_message: str,
) -> str:
    payload = f"{filename}|{lineno}|{exc_type}|{_normalize_message(exc_message)}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class SiteRecord:
    fingerprint: str
    filename: str
    lineno: int
    exc_type: str
    repeat_count: int = 0
    ai_calls: int = 0
    last_action: Optional[str] = None
    last_reasoning: Optional[str] = None
    prehandler_runs: int = 0
    prehandler_successes: int = 0


@dataclass
class ContextTracker:
    _sites: Dict[str, SiteRecord] = field(default_factory=dict)
    _log_ring: Deque[str] = field(default_factory=lambda: deque(maxlen=80))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record_exception(
        self,
        filename: str,
        lineno: int,
        exc_type: str,
        exc_message: str,
    ) -> SiteRecord:
        fp = fingerprint(filename, lineno, exc_type, exc_message)
        with self._lock:
            rec = self._sites.get(fp)
            if rec is None:
                rec = SiteRecord(
                    fingerprint=fp,
                    filename=filename,
                    lineno=lineno,
                    exc_type=exc_type,
                )
                self._sites[fp] = rec
            rec.repeat_count += 1
            return rec

    def log(self, line: str) -> None:
        with self._lock:
            self._log_ring.append(line)

    def log_excerpt(self) -> str:
        with self._lock:
            return "\n".join(self._log_ring)

    def reset(self) -> None:
        with self._lock:
            self._sites.clear()
            self._log_ring.clear()


_tracker = ContextTracker()


def get_tracker() -> ContextTracker:
    return _tracker


def extract_frame_info(
    tb: Optional[TracebackType],
) -> Dict[str, Any]:
    """Walk to the deepest user frame and snapshot filename, line number,
    source window, and a truncated locals dict.
    """
    if tb is None:
        return {"filename": "<unknown>", "lineno": 0, "source_window": "", "locals": {}}
    while tb.tb_next is not None:
        tb = tb.tb_next
    frame = tb.tb_frame
    filename = frame.f_code.co_filename
    lineno = tb.tb_lineno
    source_window = _read_source_window(filename, lineno)
    locals_snapshot = _truncate_locals(frame.f_locals)
    return {
        "filename": filename,
        "lineno": lineno,
        "source_window": source_window,
        "locals": locals_snapshot,
    }


def _read_source_window(filename: str, lineno: int, *, radius: int = 4) -> str:
    try:
        with open(filename, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return ""
    start = max(0, lineno - 1 - radius)
    end = min(len(lines), lineno + radius)
    out = []
    for i in range(start, end):
        marker = ">>" if (i + 1) == lineno else "  "
        out.append(f"{marker} {i + 1:5d}  {lines[i].rstrip()}")
    return "\n".join(out)


def _truncate_locals(
    locals_dict: Dict[str, Any], *, max_repr: int = 200, max_items: int = 20
) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for i, (key, value) in enumerate(locals_dict.items()):
        if i >= max_items:
            out["..."] = f"({len(locals_dict) - max_items} more omitted)"
            break
        try:
            r = repr(value)
        except Exception as exc:
            r = f"<unreprable: {exc}>"
        if len(r) > max_repr:
            r = r[: max_repr - 3] + "..."
        out[key] = r
    return out
