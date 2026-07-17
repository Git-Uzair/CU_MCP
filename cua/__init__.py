"""CU-MCP v2 — a computer-use MCP server attachable to any VLLM.

Perception is accessibility-first (Windows UI Automation → exact clickable
rectangles as text) with a classical-CV Set-of-Marks gap-filler and a geometric
zoom/saccade precision ladder; no server-side ML models (axiom A1). See
FINDINGS.md for the full research + design rationale.

Importing this package first latches Per-Monitor-v2 DPI awareness (see
``_bootstrap``) before any submodule can pull in pyautogui/uiautomation/mss.
"""
from __future__ import annotations

# MUST be the first import: sets DPI awareness before anything else can.
from . import _bootstrap  # noqa: F401  (side-effecting import, keep first)

__all__ = ["_bootstrap"]
__version__ = "0.2.0"
