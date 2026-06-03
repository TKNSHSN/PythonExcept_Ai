"""Environment-variable configuration loader.

All runtime knobs are read once on first access and cached. Users must export
the required vars *before* importing the library:

    export PYEXCEPT_AI_BASE_URL=https://api.openai.com/v1
    export PYEXCEPT_AI_MODEL=gpt-4o-mini
    export PYEXCEPT_AI_API_KEY=sk-...
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    base_url: str
    model: str
    api_key: str
    max_calls_per_site: int
    cache_dir: Path
    log_dir: Path
    allow_unsafe: bool
    request_timeout: float


_cached: Optional[Config] = None


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(
            f"Environment variable {name!r} is required by pyexcept_ai. "
            f"Set it before importing the library."
        )
    return value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _path(name: str, default: str) -> Path:
    raw = os.environ.get(name) or default
    p = Path(raw).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_config(*, refresh: bool = False) -> Config:
    global _cached
    if _cached is not None and not refresh:
        return _cached
    cfg = Config(
        base_url=_required("PYEXCEPT_AI_BASE_URL").rstrip("/"),
        model=_required("PYEXCEPT_AI_MODEL"),
        api_key=_required("PYEXCEPT_AI_API_KEY"),
        max_calls_per_site=_int("PYEXCEPT_AI_MAX_CALLS_PER_SITE", 3),
        cache_dir=_path("PYEXCEPT_AI_CACHE_DIR", "./.pyexcept_ai/cache"),
        log_dir=_path("PYEXCEPT_AI_LOG_DIR", "./.pyexcept_ai/logs"),
        allow_unsafe=_bool("PYEXCEPT_AI_ALLOW_UNSAFE", False),
        request_timeout=float(os.environ.get("PYEXCEPT_AI_TIMEOUT", "30")),
    )
    _cached = cfg
    return cfg
