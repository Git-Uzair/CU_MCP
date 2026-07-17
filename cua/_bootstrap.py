"""Process bootstrap — MUST run before pyautogui / uiautomation / mss import.

The DPI-awareness of a Windows process is latched by the *first* component that
sets it, and it cannot be changed afterward. Research (FINDINGS.md L13, Agent 1)
found the trap: importing ``pyautogui`` silently sets SYSTEM-aware and importing
``uiautomation`` sets PER-MONITOR-v1 — whichever imports first wins, corrupting
every coordinate on a mixed-DPI setup. We force PER-MONITOR-v2 explicitly here,
and ``cua/__init__`` imports this module as its very first statement so it always
wins the race.

Per-Monitor-v2 is the only mode under which UIA BoundingRectangles, mss monitor
rects, and SetCursorPos all agree in physical pixels across monitors with
different scale factors (the canonical space, FINDINGS.md §12/A4).
"""
from __future__ import annotations

import ctypes
import sys

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
_PMV2 = ctypes.c_void_p(-4)
# PROCESS_PER_MONITOR_DPI_AWARE (shcore fallback, Win 8.1+)
_PER_MONITOR = 2

_result: dict[str, object] = {"applied": None, "method": None, "error": None}


def apply() -> dict[str, object]:
    """Idempotent: set the strongest available DPI awareness. Returns a report.

    Safe to call more than once; the OS ignores later calls once latched, and we
    only report the outcome of our first successful setter.
    """
    if _result["applied"] is not None:
        return _result

    if not sys.platform.startswith("win"):
        _result.update(applied=False, method="noop-non-windows")
        return _result

    # 1) Best: Per-Monitor-v2 (Win10 1703+)
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(_PMV2):
            _result.update(applied=True, method="SetProcessDpiAwarenessContext(PMv2)")
            return _result
    except (AttributeError, OSError) as e:
        _result["error"] = f"PMv2: {e!r}"

    # 2) Per-Monitor v1 (Win8.1+)
    try:
        # S_OK == 0; E_ACCESSDENIED means already set by someone else.
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(_PER_MONITOR)
        if hr in (0, -2147024891):  # S_OK or E_ACCESSDENIED
            _result.update(applied=True, method="SetProcessDpiAwareness(PerMonitor)")
            return _result
    except (AttributeError, OSError) as e:
        _result["error"] = f"{_result['error']}; PMv1: {e!r}"

    # 3) Legacy system-aware
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        _result.update(applied=True, method="SetProcessDPIAware(system)")
        return _result
    except (AttributeError, OSError) as e:
        _result.update(applied=False, method="none", error=f"{_result['error']}; legacy: {e!r}")
        return _result


def current_awareness() -> int | None:
    """Read the process DPI-awareness context (best-effort, for assertions)."""
    if not sys.platform.startswith("win"):
        return None
    try:
        ctx = ctypes.windll.user32.GetThreadDpiAwarenessContext()
        # GetAwarenessFromDpiAwarenessContext -> DPI_AWARENESS enum (0/1/2)
        return int(ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext(ctx))
    except (AttributeError, OSError):
        try:
            aware = ctypes.c_int()
            ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(aware))
            return int(aware.value)
        except (AttributeError, OSError):
            return None


# Apply immediately on import — this is the whole point of the module.
REPORT = apply()
