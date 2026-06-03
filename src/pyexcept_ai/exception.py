"""AIException — a virtual base class that catches every exception.

The trick: a metaclass overrides ``__instancecheck__`` and ``__subclasscheck__``
so that ``except AIException`` matches any ``BaseException`` subclass without
actually being in their MRO. This lets users drop the class into existing
``try/except`` code without changing the raised exception types.
"""

from __future__ import annotations

from typing import Any, Optional


class _AIExceptionMeta(type):
    def __instancecheck__(cls, instance: Any) -> bool:
        if isinstance(instance, BaseException) and not isinstance(
            instance, _AIExceptionSentinel
        ):
            return True
        return type.__instancecheck__(cls, instance)

    def __subclasscheck__(cls, subclass: type) -> bool:
        try:
            if issubclass(subclass, BaseException):
                return True
        except TypeError:
            pass
        return type.__subclasscheck__(cls, subclass)


class _AIExceptionSentinel:
    """Marker so the metaclass can distinguish real AIException wrappers."""


class AIException(Exception, _AIExceptionSentinel, metaclass=_AIExceptionMeta):
    """Catch-all exception that routes handling through the AI decide-loop.

    Two usage patterns:

    1. ``except AIException as e:`` — thanks to the metaclass, this clause
       catches *every* exception, including ones raised before the user
       imported this library. Call ``e.handle()`` to invoke the AI handler.

    2. Internal — the ``ai_guard`` decorator and ``install_hook`` wrap real
       exceptions in an AIException instance to feed the handler.
    """

    def __init__(
        self,
        original: Optional[BaseException] = None,
        *,
        frame_info: Optional[dict] = None,
    ) -> None:
        super().__init__(str(original) if original else "")
        self.original = original
        self.frame_info = frame_info or {}
        self._handled = False
        self._result: Any = None

    def handle(self, *, fallback: Any = None) -> Any:
        """Run the AI decide-loop on this exception. Returns a value the
        caller can use to continue, or re-raises / exits on fatal errors.
        """
        from .handler import process_exception

        self._handled = True
        self._result = process_exception(self, fallback=fallback)
        return self._result

    def __repr__(self) -> str:
        return f"AIException(original={self.original!r})"
