from __future__ import annotations

import logging
from typing import Any

_fallback_logger = logging.getLogger("kira_plugin_music")
_sink: Any = _fallback_logger


def set_logger_sink(sink: Any) -> None:
    """Route business-core logs to the host logger when the plugin starts."""
    global _sink
    _sink = sink if sink is not None else _fallback_logger


class _LoggerProxy:
    """Small proxy so the business core never imports the host at import time."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_sink, name)


logger = _LoggerProxy()
