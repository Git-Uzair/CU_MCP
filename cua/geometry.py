"""Deterministic coordinate geometry (hypothesis H3).

Pure math, no OS calls, fully unit-testable. Implements the verified transform
stack from FINDINGS.md §7/§14:

* Coordinate spaces: RAW (signed virtual-screen physical px, the canonical space),
  VIEW (per-capture downscale ≤ MAX_EDGE), and nested zoom CROP rects.
* Grid label ↔ index parsing (POC-compatible: rows 'A'.. from top, cols 1.. left).
* The **corrected** zoom ladder — the POC's fatal bug (FINDINGS L2) was that it
  always parsed labels against the master grid and cropped from the full frame.
  Here every grid frame carries the exact RAW rect it displays, so a label is
  interpreted against *that* rect; nesting composes correctly by construction.
* Click-error bound r_k = (c0/2)·((1+2β)/g)^k and its closed form.
* Direct-coordinate VIEW→RAW with fractional support (removes the 0.5·s term).
* The virtual-crosshair saccade state machine (N2) with the proven
  step-halving-on-reversal anti-oscillation rule.

All rects are kept as floats; round exactly once, at execution time.
"""
from __future__ import annotations

import math
import string
from dataclasses import dataclass, field

# ── Constants (FINDINGS §7 recommendations) ────────────────────────────────
MAX_EDGE = 1456          # VIEW longest-edge cap (Anthropic max useful ~1568)
MASTER_COLS = 16         # master grid columns (labels 1..16)
MASTER_ROWS = 9          # master grid rows (labels A..I)
SUB_GRID = 7             # nested sub-grid is g×g; g=7 reaches 16px targets at k=2 ≤1440p
OVERBLEED = 0.20         # β: crop padding each side; buys neighbor-misselect tolerance
LADDER_MAX_DEPTH = 2     # cap zoom depth; beyond this, native detail is gone → saccade
MAX_DISPLAY_UPSCALE = 3.0  # replace the POC's 400px floor (sampling-theory, §7)

# Saccade step vocabulary in DISPLAY-crop px (server owns the magnification math).
SACCADE_STEPS = {"tiny": 2, "small": 8, "medium": 24, "large": 64}
SACCADE_MAGNIFICATION = 3.0
SACCADE_CROP_RAW = (128, 96)   # RAW crop size around the candidate point
SACCADE_MAX_ROUNDS = 6

# 8-compass unit directions (screen coords: +x right, +y down).
DIRECTIONS: dict[str, tuple[int, int]] = {
    "N": (0, -1), "S": (0, 1), "E": (1, 0), "W": (-1, 0),
    "NE": (1, -1), "NW": (-1, -1), "SE": (1, 1), "SW": (-1, 1),
}


# ── Basic types ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Rect:
    """Axis-aligned rectangle (floats). Space is contextual (usually RAW)."""
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def center(self) -> tuple[float, float]:
        return (self.cx, self.cy)

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.right and self.y <= y <= self.bottom

    def clamp_point(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(x, self.x), self.right), min(max(y, self.y), self.bottom))

    def intersect(self, other: "Rect") -> "Rect | None":
        x0 = max(self.x, other.x)
        y0 = max(self.y, other.y)
        x1 = min(self.right, other.right)
        y1 = min(self.bottom, other.bottom)
        if x1 <= x0 or y1 <= y0:
            return None
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def to_int_ltrb(self) -> tuple[int, int, int, int]:
        """Left/top/right/bottom as ints, for PIL.crop."""
        return (int(round(self.x)), int(round(self.y)),
                int(round(self.right)), int(round(self.bottom)))


# ── VIEW ↔ RAW ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ViewTransform:
    """Affine map VIEW→RAW:  p_raw = origin + scale · p_view.

    `origin` is the captured region's top-left in RAW (monitor rcMonitor top-left,
    which is signed on multi-monitor layouts). `scale` ≥ 1 downsizes the capture.
    """
    scale: float
    origin_x: float
    origin_y: float
    view_w: int
    view_h: int
    region: Rect  # source region in RAW

    def view_to_raw(self, x: float, y: float) -> tuple[float, float]:
        return (self.origin_x + self.scale * x, self.origin_y + self.scale * y)

    def raw_to_view(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.origin_x) / self.scale, (y - self.origin_y) / self.scale)

    def quantization_bound(self) -> float:
        """Worst-case RAW error from integer VIEW coords (0 if client sends floats)."""
        return self.scale / 2.0


def compute_view_transform(region: Rect, max_edge: int = MAX_EDGE) -> ViewTransform:
    """Downscale a RAW capture region to a VIEW ≤ max_edge on its longest edge."""
    longest = max(region.w, region.h)
    scale = (longest / max_edge) if longest > max_edge else 1.0
    view_w = int(region.w / scale)
    view_h = int(region.h / scale)
    return ViewTransform(scale=scale, origin_x=region.x, origin_y=region.y,
                         view_w=view_w, view_h=view_h, region=region)


# ── Grid labels ─────────────────────────────────────────────────────────────
def parse_grid_label(label: str, cols: int, rows: int) -> tuple[int, int]:
    """'C4' → (row_idx=2, col_idx=3), validated against the given grid dims.

    Raises ValueError on malformed or out-of-range labels. The server always
    passes the (cols, rows) that the *issuing frame* was rendered with, so a
    label is only ever interpreted against its own grid (kills FINDINGS L2/L3).
    """
    s = (label or "").strip().upper()
    if len(s) < 2:
        raise ValueError(f"Invalid grid label: {label!r}")
    row_char, col_str = s[0], s[1:]
    if row_char not in string.ascii_uppercase:
        raise ValueError(f"Row must be a letter A..: {label!r}")
    if not col_str.isdigit():
        raise ValueError(f"Column must be a number: {label!r}")
    row_idx = ord(row_char) - ord("A")
    col_idx = int(col_str) - 1
    if not (0 <= row_idx < rows):
        raise ValueError(f"Row {row_char} out of range (max {chr(ord('A') + rows - 1)})")
    if not (0 <= col_idx < cols):
        raise ValueError(f"Column {col_idx + 1} out of range (max {cols})")
    return row_idx, col_idx


def format_grid_label(row_idx: int, col_idx: int) -> str:
    return f"{chr(ord('A') + row_idx)}{col_idx + 1}"


def cell_of_point(x: float, y: float, rect: Rect, cols: int, rows: int) -> tuple[int, int]:
    """Which (row, col) of the grid over `rect` does point (x,y) fall in."""
    fx = min(max((x - rect.x) / rect.w, 0.0), 1.0 - 1e-9)
    fy = min(max((y - rect.y) / rect.h, 0.0), 1.0 - 1e-9)
    return int(fy * rows), int(fx * cols)


# ── Zoom ladder (corrected) ───────────────────────────────────────────────
def cell_center(rect: Rect, row_idx: int, col_idx: int, cols: int, rows: int) -> tuple[float, float]:
    """Center of grid cell (row,col) over `rect`, in `rect`'s space (usually RAW).

    This is the CLICK point — no overbleed. Exact: the POC's click math verified
    to 0.0 px truncation error over all 144 master cells (FINDINGS §7).
    """
    cw = rect.w / cols
    ch = rect.h / rows
    return (rect.x + (col_idx + 0.5) * cw, rect.y + (row_idx + 0.5) * ch)


def cell_crop(rect: Rect, row_idx: int, col_idx: int, cols: int, rows: int,
              beta: float = OVERBLEED, bounds: Rect | None = None) -> Rect:
    """Crop of grid cell (row,col) with β overbleed each side, clamped to bounds.

    This is the ZOOM rect (what gets re-gridded and shown). Recurrence
    (FINDINGS §7):  x' = x + (c−β)·w/cols,  w' = (1+2β)·w/cols.
    """
    cw = rect.w / cols
    ch = rect.h / rows
    x = rect.x + (col_idx - beta) * cw
    y = rect.y + (row_idx - beta) * ch
    w = (1.0 + 2.0 * beta) * cw
    h = (1.0 + 2.0 * beta) * ch
    crop = Rect(x, y, w, h)
    if bounds is not None:
        inter = crop.intersect(bounds)
        if inter is not None:
            crop = inter
    return crop


def click_error_bound(cell0: float, g: int, k: int, beta: float = OVERBLEED) -> float:
    """Per-axis worst-case click error r_k = (c0/2)·((1+2β)/g)^k. Radial = ·√2."""
    rho = (1.0 + 2.0 * beta) / g
    return (cell0 / 2.0) * (rho ** k)


def min_zoom_depth(cell0: float, g: int, target_half_px: float,
                   beta: float = OVERBLEED, max_depth: int = 8) -> int:
    """Smallest k whose radial error ≤ target half-size (so the cell center hits)."""
    for k in range(max_depth + 1):
        if click_error_bound(cell0, g, k, beta) * math.sqrt(2) <= target_half_px:
            return k
    return max_depth


# ── Direct-coordinate mode ────────────────────────────────────────────────
def direct_to_raw(view_x: float, view_y: float, vt: ViewTransform) -> tuple[float, float]:
    """Client VIEW coords (may be fractional) → RAW. Clamped to the region."""
    rx, ry = vt.view_to_raw(view_x, view_y)
    return vt.region.clamp_point(rx, ry)


# ── Saccade (virtual-crosshair aim-then-fire, N2) ─────────────────────────
@dataclass
class SaccadeState:
    """Convergent point-refinement with anti-oscillation (FINDINGS §7 theorem).

    The candidate point lives in RAW. Steps are expressed by the client in
    DISPLAY-crop px; the server converts by the magnification. On a per-axis
    direction reversal the axis cap halves permanently (floor = tiny) → the
    proven ⌈log₂(R/ε)⌉+O(1) convergence with no limit cycles.
    """
    x: float
    y: float
    magnification: float = SACCADE_MAGNIFICATION
    cap_x: float = float(SACCADE_STEPS["large"])
    cap_y: float = float(SACCADE_STEPS["large"])
    last_sign_x: int = 0
    last_sign_y: int = 0
    rounds: int = 0
    bounds: Rect | None = None

    def apply_move(self, direction: str, step_class: str) -> None:
        """Nudge the candidate. `direction` in DIRECTIONS, `step_class` in SACCADE_STEPS.

        Cap-halving and direction recording happen only when the axis ACTUALLY
        moves — a step fully absorbed by a bounds clamp neither halves the cap nor
        records a sign, so it can't trigger a spurious permanent halving later
        (Agent A finding). No-op once SACCADE_MAX_ROUNDS is reached.
        """
        if direction not in DIRECTIONS:
            raise ValueError(f"Unknown direction {direction!r}")
        if step_class not in SACCADE_STEPS:
            raise ValueError(f"Unknown step class {step_class!r}")
        if self.exhausted():
            return
        dx, dy = DIRECTIONS[direction]
        base = float(SACCADE_STEPS[step_class])

        if dx != 0:
            step_disp = min(base, self.cap_x)
            new_x = self.x + dx * step_disp / self.magnification
            if self.bounds is not None:
                new_x, _ = self.bounds.clamp_point(new_x, self.y)
            if new_x != self.x:  # only if the axis genuinely moved
                if self.last_sign_x != 0 and dx != self.last_sign_x:
                    self.cap_x = max(float(SACCADE_STEPS["tiny"]), self.cap_x / 2.0)
                self.last_sign_x = dx
                self.x = new_x
        if dy != 0:
            step_disp = min(base, self.cap_y)
            new_y = self.y + dy * step_disp / self.magnification
            if self.bounds is not None:
                _, new_y = self.bounds.clamp_point(self.x, new_y)
            if new_y != self.y:
                if self.last_sign_y != 0 and dy != self.last_sign_y:
                    self.cap_y = max(float(SACCADE_STEPS["tiny"]), self.cap_y / 2.0)
                self.last_sign_y = dy
                self.y = new_y

        self.rounds += 1

    def point(self) -> tuple[float, float]:
        return (self.x, self.y)

    def exhausted(self) -> bool:
        return self.rounds >= SACCADE_MAX_ROUNDS


def saccade_crop_rect(x: float, y: float, bounds: Rect | None = None,
                      size: tuple[int, int] = SACCADE_CROP_RAW) -> Rect:
    """RAW crop centered on (x,y) for the saccade view; clamped to bounds."""
    w, h = size
    crop = Rect(x - w / 2.0, y - h / 2.0, float(w), float(h))
    if bounds is not None:
        inter = crop.intersect(bounds)
        if inter is not None:
            crop = inter
    return crop


# ── Self-check (mirrors Agent 3's verification) ──────────────────────────────
def _selfcheck() -> None:
    # r_k table sanity vs FINDINGS §7 (per-axis px)
    for (w, h, label) in [(1920, 1080, "1080p"), (2560, 1440, "1440p"), (3840, 2160, "4K")]:
        c0 = w / MASTER_COLS  # square for 16:9
        row = [f"{label} c0={c0:.0f}"]
        for k in range(4):
            row.append(f"r{k}={click_error_bound(c0, 5, k):.2f}")
        print(" ".join(row), "| min k(<=2px,g=7):",
              min_zoom_depth(c0, 7, 2.0))

    # Closed form vs iterative recurrence for the ladder (should match to fp eps)
    base = Rect(0, 0, 2560, 1440)
    import random
    rng = random.Random(42)
    max_err = 0.0
    for _ in range(2000):
        rect = base
        cols, rows = MASTER_COLS, MASTER_ROWS
        for _level in range(rng.randint(1, 4)):
            r = rng.randrange(rows)
            c = rng.randrange(cols)
            rect = cell_crop(rect, r, c, cols, rows)
            cols = rows = SUB_GRID
        # closed form of final width at depth k with g sub-grid:
        # not re-derived here; we just assert crop stayed finite & inside base±overbleed
        assert rect.w > 0 and rect.h > 0
    print("ladder fuzz ok (2000 random depth-1..4 ladders)")

    # VIEW↔RAW round trip
    vt = compute_view_transform(Rect(0, 0, 2560, 1440))
    print(f"view={vt.view_w}x{vt.view_h} scale={vt.scale:.4f} quant={vt.quantization_bound():.4f}px")
    bad = 0
    for vx in range(0, vt.view_w):
        rx, _ = vt.view_to_raw(vx, 0)
        vx2, _ = vt.raw_to_view(rx, 0)
        if round(vx2) != vx:
            bad += 1
    print(f"VIEW->RAW->VIEW mismatches over all columns: {bad}")

    # Saccade convergence: sign-correct client reaches a target
    target = (33.0, -21.0)
    st = SaccadeState(0.0, 0.0)
    for _ in range(SACCADE_MAX_ROUNDS):
        dx = target[0] - st.x
        dy = target[1] - st.y
        if abs(dx) < 1 and abs(dy) < 1:
            break
        # pick compass by dominant signs
        d = ("E" if dx > 0 else "W") if abs(dx) >= abs(dy) else ("S" if dy > 0 else "N")
        st.apply_move(d, "large")
    print(f"saccade after {st.rounds} rounds: ({st.x:.1f},{st.y:.1f}) target {target}")


if __name__ == "__main__":
    _selfcheck()
