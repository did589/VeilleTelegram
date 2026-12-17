"""Empêche la mise en veille du poste pendant une écoute continue (Windows).
Sous Linux, désactivez la veille dans les paramètres du système."""
from __future__ import annotations

import sys

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake() -> bool:
    if not sys.platform.startswith("win"):
        return False
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    return True


def allow_sleep() -> None:
    if sys.platform.startswith("win"):
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
