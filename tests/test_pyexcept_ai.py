"""Tests for pyexcept_ai using a mock LLM endpoint.

We monkeypatch ``pyexcept_ai.handler.chat_json`` so no network is ever called.
Each test sets the required env vars before importing the library so the
config loader passes its required-var check.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest


@pytest.fixture(autouse=True)
def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PYEXCEPT_AI_BASE_URL", "http://mock.invalid/v1")
    monkeypatch.setenv("PYEXCEPT_AI_MODEL", "mock-model")
    monkeypatch.setenv("PYEXCEPT_AI_API_KEY", "sk-mock")
    monkeypatch.setenv("PYEXCEPT_AI_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("PYEXCEPT_AI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("PYEXCEPT_AI_MAX_CALLS_PER_SITE", "3")

    # Make sure the package is re-imported fresh against this env
    for name in list(sys.modules):
        if name.startswith("pyexcept_ai"):
            del sys.modules[name]
    # Reset the cached config singleton if it was created in a prior test
    yield
    for name in list(sys.modules):
        if name.startswith("pyexcept_ai"):
            del sys.modules[name]


def _install_mock_llm(monkeypatch: pytest.MonkeyPatch, scripted: List[Dict[str, Any]]):
    """Replace ``chat_json`` with one that returns scripted decisions in order."""
    from pyexcept_ai import handler as _handler_mod

    calls: List[Dict[str, Any]] = []

    def fake_chat_json(messages, *, temperature=0.1):
        calls.append({"messages": messages, "temperature": temperature})
        idx = min(len(calls) - 1, len(scripted) - 1)
        return scripted[idx]

    monkeypatch.setattr(_handler_mod, "chat_json", fake_chat_json)
    return calls


def test_format_error_recovery(monkeypatch: pytest.MonkeyPatch):
    """AI returns ``continue`` with a patched value; caller gets it back."""
    from pyexcept_ai import ai_guard

    _install_mock_llm(
        monkeypatch,
        [
            {
                "action": "continue",
                "patched_value": {"recovered": True, "note": "trailing comma fixed"},
                "reasoning": "json had trailing comma",
                "log_message": "recovered",
            }
        ],
    )

    @ai_guard
    def parse_bad_json():
        return json.loads('{"a": 1,}')  # trailing comma -> JSONDecodeError

    result = parse_bad_json()
    assert result == {"recovered": True, "note": "trailing comma fixed"}


def test_loop_dedup_via_prehandler(monkeypatch: pytest.MonkeyPatch):
    """After the AI writes a prehandler, repeats of the same site are
    served from cache without further AI calls."""
    from pyexcept_ai import ai_guard
    from pyexcept_ai.handler import process_exception  # noqa: F401

    prehandler_src = (
        "# normalise the failure into a stable result\n"
        "ctx['result'] = {'recovered': True}\n"
    )
    calls = _install_mock_llm(
        monkeypatch,
        [
            {
                "action": "write_prehandler",
                "prehandler_code": prehandler_src,
                "reasoning": "recurrent json error",
                "log_message": "installing prehandler",
            }
        ],
    )

    @ai_guard
    def parse_one(raw: str):
        return json.loads(raw)

    results = [parse_one('{"a": 1,}') for _ in range(10)]

    assert all(r == {"recovered": True} for r in results)
    # AI should have been called at most once — the cached prehandler handles the rest.
    assert len(calls) == 1, f"AI was called {len(calls)} times, expected 1"


def test_fatal_abort_writes_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """AI returns ``abort``; handler writes a log and re-raises the original."""
    from pyexcept_ai import ai_guard
    from pyexcept_ai.config import get_config

    _install_mock_llm(
        monkeypatch,
        [
            {
                "action": "abort",
                "log_message": "disk is full, cannot continue",
                "reasoning": "fatal io",
            }
        ],
    )

    @ai_guard
    def writes_a_file():
        raise OSError(28, "No space left on device")

    with pytest.raises(OSError):
        writes_a_file()

    cfg = get_config()
    logs = list(cfg.log_dir.glob("*.md"))
    assert logs, "expected an incident log to be written on abort"
    body = logs[0].read_text(encoding="utf-8")
    assert "disk is full" in body
    assert "OSError" in body


def test_except_aiexception_catches_everything(monkeypatch: pytest.MonkeyPatch):
    """The metaclass trick lets ``except AIException`` catch arbitrary exceptions
    without changing the raised type."""
    from pyexcept_ai import AIException

    caught = None
    try:
        raise ValueError("not an AIException")
    except AIException as e:
        caught = e

    assert caught is not None
    assert isinstance(caught, ValueError)


def test_call_budget_escalates(monkeypatch: pytest.MonkeyPatch):
    """Once a call-site uses up its AI budget the handler stops asking and
    re-raises."""
    from pyexcept_ai import ai_guard

    # Always return ``continue`` with a non-fix so the same exception keeps firing.
    calls = _install_mock_llm(
        monkeypatch,
        [
            {
                "action": "continue",
                "patched_value": None,
                "reasoning": "keep going",
                "log_message": "",
            }
        ],
    )

    @ai_guard
    def always_fails():
        raise RuntimeError("boom")

    # Each call to always_fails consumes one AI call. With MAX=3, after three
    # AI-handled exceptions the next attempt should raise.
    for _ in range(3):
        assert always_fails() is None

    with pytest.raises(RuntimeError):
        always_fails()

    assert len(calls) == 3
