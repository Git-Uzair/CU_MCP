"""Closed-loop verification (hypothesis H4).

Replaces the POC's mandatory ~1,590-token screenshot after every action with an
~80-token narrated result (FINDINGS §8, L11): a content-hash staleness gate before
acting, and an image-diff change summary after. Frames dominate token cost, so the
biggest win is not re-shipping them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None

from .capture import hamming

# Staleness threshold: idle drift measured 0-6/256 bits (3 masked); a real UI
# change flips >=10-16 bits. tau=8 sits ~2.7x above masked noise (FINDINGS §7).
STALENESS_TAU = 8


def is_stale(stored_dhash: bytes, current_dhash: bytes, tau: int = STALENESS_TAU) -> tuple[bool, int]:
    """Return (stale?, hamming). stale when content drifted beyond tau bits."""
    dist = hamming(stored_dhash, current_dhash)
    return (dist > tau, dist)


def diff_regions(before_rgb: np.ndarray, after_rgb: np.ndarray,
                 pixel_thresh: int = 25, min_area: int = 40) -> dict:
    """Changed-region summary between two RAW frames. Bboxes in frame-pixel coords.

    Returns {pct_changed, regions, bboxes:[(x,y,w,h)...], largest_bbox, summary}.
    """
    if before_rgb.shape != after_rgb.shape:
        h, w = after_rgb.shape[:2]
        return {"pct_changed": 100.0, "regions": 1, "bboxes": [(0, 0, w, h)],
                "largest_bbox": (0, 0, w, h),
                "summary": "frame geometry changed (resize/monitor switch)"}
    if cv2 is None:
        raise RuntimeError("opencv is required for diff_regions")

    a = cv2.cvtColor(before_rgb, cv2.COLOR_RGB2GRAY)
    b = cv2.cvtColor(after_rgb, cv2.COLOR_RGB2GRAY)
    delta = cv2.absdiff(a, b)
    _, mask = cv2.threshold(delta, pixel_thresh, 255, cv2.THRESH_BINARY)
    changed = int(np.count_nonzero(mask))
    total = mask.size
    pct = 100.0 * changed / total if total else 0.0

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    n, _labels, stats, _cent = cv2.connectedComponentsWithStats(closed, connectivity=8)
    bboxes = []
    for i in range(1, n):  # skip background label 0
        x, y, w, h, area = stats[i]
        if area >= min_area:
            bboxes.append((int(x), int(y), int(w), int(h)))
    bboxes.sort(key=lambda b: b[2] * b[3], reverse=True)
    largest = bboxes[0] if bboxes else None

    if not bboxes:
        summary = "no visible change"
    else:
        lx, ly, lw, lh = largest
        summary = (f"{pct:.1f}% of frame changed; {len(bboxes)} region(s); "
                   f"largest {lw}x{lh} at ({lx},{ly})")
    return {"pct_changed": round(pct, 3), "regions": len(bboxes), "bboxes": bboxes,
            "largest_bbox": largest, "summary": summary}


def window_diff(before: list, after: list,
                fg_before: int | None = None, fg_after: int | None = None) -> dict:
    """Diff two window lists (from uia_worker.list_windows) by hwnd/title.

    Retitles are reported as 'retitled', not add+remove (Agent 4 fix). Foreground
    change MUST be supplied via fg_before/fg_after (from GetForegroundWindow) — it
    is NOT inferred from list position, because UIA root-children order puts the
    taskbar first, not the foreground window.
    """
    b = {w.hwnd: w.title for w in before}
    a = {w.hwnd: w.title for w in after}
    added = [a[h] for h in a if h not in b]
    removed = [b[h] for h in b if h not in a]
    retitled = [(b[h], a[h]) for h in a if h in b and a[h] != b[h]]
    return {"added": added, "removed": removed, "retitled": retitled,
            "foreground_changed": (fg_before != fg_after)
            if (fg_before is not None or fg_after is not None) else None}


@dataclass
class ActionResult:
    """~80-token narrated result of an action (FINDINGS §8)."""
    ok: bool
    seq: int
    action: str
    method: str = ""               # 'synthetic' | 'uia_pattern' | 'dry_run'
    latency_ms: int = 0
    cursor: dict = field(default_factory=dict)
    foreground: dict = field(default_factory=dict)
    windows: dict = field(default_factory=dict)
    frame: dict = field(default_factory=dict)
    error: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        d = {"ok": self.ok, "seq": self.seq, "action": self.action}
        if self.method:
            d["method"] = self.method
        if self.latency_ms:
            d["latency_ms"] = self.latency_ms
        if self.cursor:
            d["cursor"] = self.cursor
        if self.foreground:
            d["foreground"] = self.foreground
        if self.windows:
            d["windows"] = self.windows
        if self.frame:
            d["frame"] = self.frame
        if self.error:
            d["error"] = self.error
        if self.note:
            d["note"] = self.note
        return d


def _selftest() -> None:
    import numpy as np
    a = np.zeros((300, 400, 3), dtype=np.uint8)
    b = a.copy()
    b[50:90, 100:260] = 255  # a "dialog" appears
    r = diff_regions(a, b)
    print("diff:", r["summary"], "| bboxes:", r["bboxes"])
    same = diff_regions(a, a.copy())
    print("identical frames pct:", same["pct_changed"], "regions:", same["regions"])
    # staleness
    from .capture import compute_dhash
    h1 = compute_dhash(a)
    h2 = compute_dhash(b)
    print("stale(a vs b):", is_stale(h1, h2), "| stale(a vs a):", is_stale(h1, h1))


if __name__ == "__main__":
    _selftest()
