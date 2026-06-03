"""pyexcept_ai — AI-powered drop-in exception handler.

Public API:
    AIException     — catch-all exception (works with ``except AIException:``)
    ai_guard        — decorator that routes any raised exception to the AI handler
    install_hook    — global ``sys.excepthook`` installer
    AIHandlerResult — dataclass returned by the handler for advanced uses

Configure via environment variables before importing:
    PYEXCEPT_AI_BASE_URL, PYEXCEPT_AI_MODEL, PYEXCEPT_AI_API_KEY
"""

from .exception import AIException
from .handler import AIHandlerResult, ai_guard, install_hook

__all__ = ["AIException", "ai_guard", "install_hook", "AIHandlerResult"]
__version__ = "0.1.0"
