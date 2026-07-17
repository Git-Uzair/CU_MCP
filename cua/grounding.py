"""Grounding Exam — the session-start self-calibration probe (novel algorithm N1).

The whole point of CU-MCP is to be *the* computer-use standard for **any** VLLM.
Different client models have wildly different visual-pointing ability: some can
emit exact pixel coordinates, some can only reliably pick a number off a
set-of-marks overlay, some need a labelled grid plus a zoom ladder. Rather than
guess, the server *measures* the connected client once at session start and picks
the cheapest interaction tier that model can actually drive.

How it works: the server renders synthetic images whose ground-truth target
positions it already knows (no ML, axiom A1 — pure PIL synthesis + arithmetic),
asks the client to point at / bind named targets, scores the error, and applies
the gates from ``research/agent-reports/H3-geometry-math.md`` §5 to select a tier:

    DIRECT       client emits pixel coords          (median error <= 8 VIEW px)
    SOM          client picks set-of-marks numbers   (id accuracy >= 90%)
    GRID_LADDER  client uses labelled grid + zoom     (everything else)

Three probes (all reuse Agent 3's proven ``research/gen_probes.py`` drawing
logic, seed-threaded so ``same seed => identical image + truth``):

    P1  generate_direct_probe  numbered crosshairs           -> median radial err
    P2  generate_som_probe     graded shapes + icon row      -> id-binding accuracy
    P3  generate_grid_probe    crosshairs under a labelled    -> grid-cell accuracy
                               16x9 grid (+ boundary cases)

This module is deliberately self-contained: only Pillow + the standard library,
no screen capture, no input injection, no ML. It is deterministic given a seed
(nothing at module top touches ``random`` / ``time``). It lives under the ``cua``
package purely so it ships with the server; importing the package latches DPI
awareness (``cua/_bootstrap``) but this module needs none of that.
"""
from __future__ import annotations

import math
import random
import statistics
import string
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

__all__ = [
    "Target",
    "Probe",
    "generate_direct_probe",
    "generate_som_probe",
    "generate_grid_probe",
    "score_direct",
    "score_ids",
    "select_tier",
    "DIRECT_MEDIAN_ERR_MAX",
    "SOM_ACCURACY_MIN",
    "GRID_ACCURACY_MIN",
]


# --------------------------------------------------------------------------- #
# Data contract
# --------------------------------------------------------------------------- #
@dataclass
class Target:
    """One ground-truth target the server knows the true position of.

    ``label`` doubles as the *scored ground-truth answer* for id/label exams
    (see :func:`score_ids`): the grid probe stores the true cell here (e.g.
    ``"B16"``); the SOM probe leaves it empty so scoring falls back to ``id``
    (the SOM answer is the marker number). The human-readable referent phrase
    posed to the client always lives in ``Probe.queries[i]``.
    """

    id: int
    cx: int
    cy: int                    # true center in VIEW px
    label: str = ""            # ground-truth answer / semantic label (see above)
    size: int = 0              # nominal target size px (for size-stratified analysis)


@dataclass
class Probe:
    """A rendered exam: image + server-known ground truth + posed questions."""

    kind: str                  # "direct" | "som" | "grid"
    image: "Image.Image"       # RGB
    targets: list              # list[Target] ground truth
    queries: list = field(default_factory=list)  # list[str], aligned to targets
    meta: dict = field(default_factory=dict)     # grid dims, seed, view size, ...


# --------------------------------------------------------------------------- #
# Fixed synthesis parameters (ported verbatim from research/gen_probes.py so
# the same seed reproduces Agent 3's proven images + ground truth exactly).
# --------------------------------------------------------------------------- #
N_TARGETS = 12               # shared position set across P1/P2/P3
MARGIN = 60                  # keep targets clear of edges (px)
MIN_SEP = 120                # min pairwise target distance (px)
CROSSHAIR_ARM = 13           # crosshair half-length (px)
BG = (128, 128, 128)         # neutral mid-gray canvas

# 12 distinct, high-contrast-on-gray colors (Solarized). Each of the 12 targets
# gets a unique color, so "<color> <shape>" is an unambiguous SOM referent.
PALETTE = [
    (220, 50, 47), (38, 139, 210), (133, 153, 0), (211, 54, 130),
    (42, 161, 152), (203, 75, 22), (108, 113, 196), (181, 137, 0),
    (0, 43, 54), (253, 246, 227), (88, 110, 117), (255, 255, 255),
]
COLOR_NAMES = [
    "red", "blue", "green", "magenta", "cyan", "orange",
    "violet", "yellow", "black", "cream", "gray", "white",
]
SHAPES = ["square", "circle", "triangle", "diamond"]
# common UI hit-target sizes (px); doubles as the size-stratification ladder.
ICON_SIZES = [16, 20, 24, 28, 32, 40, 48]
# bottom-row acuity strip (last entry repeats a mid size on purpose).
ICON_ROW_SIZES = [16, 20, 24, 28, 32, 40, 48, 24]

# P3 deliberately adds this many boundary-straddling targets (centers ~2 px from
# a grid line) on top of the 12 shared ones, to exercise cell disambiguation.
N_BOUNDARY_TARGETS = 4


# --------------------------------------------------------------------------- #
# Tier-selection thresholds. Each constant is justified from H3 §5, whose
# Rayleigh hit-probability model is the statistical basis for the gates.
# --------------------------------------------------------------------------- #

# H3 §5: model radial pointing error ~ Rayleigh(sigma); median m = 1.1774*sigma.
# A median of 8 VIEW px => sigma = 6.79 => P(hit) = 1 - exp(-h^2 / 2 sigma^2):
# 48 px target 87%, 32 px 59%, 16 px 20%. So <=8 VIEW px makes raw pixel clicks
# reliable stand-alone only for >=40 px targets -- which is exactly why the
# DIRECT tier still demands a saccade-confirm for anything smaller (below).
DIRECT_MEDIAN_ERR_MAX = 8.0   # VIEW px

# H3 §5: id-binding is a discrimination task, not a metric one. Gate at 90%
# (>=11/12 on the standard 12-target exam). The report notes that with only 12
# queries a truly-0.75-accurate model still passes ~15.8% of the time, so the
# integrator is advised to run ~24 queries (P(false pass) ~1%); the gate value
# itself is unchanged.
SOM_ACCURACY_MIN = 0.90

# H3 §5: same 90% gate for coarse grid-cell binding; a model that cannot even
# name the cell a marker sits in cannot drive the grid ladder reliably.
GRID_ACCURACY_MIN = 0.90

# Saccade-confirm policy encoded into select_tier's return (H3 §3 + §5):
#   DIRECT: confirm any click on a target < 40 raw px (the 16-32 px tail the
#           8-px median cannot cover stand-alone -- the saccade absorbs it).
DIRECT_SACCADE_CONFIRM_BELOW_PX = 40
#   GRID_LADDER (gate passed): the ladder itself reaches ~r2*sqrt(2) ~ 8.9 raw px
#           at g=5/1440p, covering >=16 px targets; confirm the small tail below
#           ~24 raw px where that margin gets tight.
GRID_SACCADE_CONFIRM_BELOW_PX = 24
#   Fallback (no gate passed): "mandatory saccade confirm on every click" -- a
#           threshold larger than any screen means "always".
SACCADE_CONFIRM_ALWAYS_PX = 10 ** 9


# --------------------------------------------------------------------------- #
# Drawing + geometry helpers (ported from gen_probes.py)
# --------------------------------------------------------------------------- #
def _font(size: int) -> ImageFont.ImageFont:
    """Default bitmap/vector font at ``size`` px, with an old-Pillow fallback."""
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10 had no size kwarg
        return ImageFont.load_default()


def _place_points(view_w: int, view_h: int, seed: int, n: int,
                  margin: int = MARGIN, min_sep: int = MIN_SEP) -> list[tuple[int, int]]:
    """Deterministic Poisson-ish sampling of ``n`` well-separated centers.

    Verbatim RNG call sequence from ``gen_probes.poisson_points`` so that
    ``seed=42`` at 1456x819 reproduces Agent 3's exact ground truth.
    """
    rng = random.Random(seed)
    pts: list[tuple[int, int]] = []
    attempts = 0
    while len(pts) < n and attempts < 20000:
        attempts += 1
        x = rng.randint(margin, view_w - margin)
        y = rng.randint(margin, view_h - margin)
        if all((x - px) ** 2 + (y - py) ** 2 >= min_sep ** 2 for px, py in pts):
            pts.append((x, y))
    if len(pts) != n:
        raise ValueError(
            f"could not place {n} targets in {view_w}x{view_h} "
            f"(margin={margin}, min_sep={min_sep}); got {len(pts)}"
        )
    return pts


def _badge(d: ImageDraw.ImageDraw, x: float, y: float, text: str, size: int = 18) -> None:
    """Numbered/lettered badge: black glyph with a white halo, centered at (x,y)."""
    d.text((x, y), text, fill=(0, 0, 0), font=_font(size),
           anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))


def _draw_crosshairs(d: ImageDraw.ImageDraw, targets: list) -> None:
    """P1/P3 marks: 1-px black crosshair, colored center dot, NE id badge."""
    for t in targets:
        col = PALETTE[(t.id - 1) % len(PALETTE)]
        x, y, arm = t.cx, t.cy, CROSSHAIR_ARM
        d.line([(x - arm, y), (x + arm, y)], fill=(0, 0, 0), width=1)
        d.line([(x, y - arm), (x, y + arm)], fill=(0, 0, 0), width=1)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=col)  # the true point
        _badge(d, x + 18, y - 18, str(t.id))               # offset so it never covers it


def _draw_shape(d: ImageDraw.ImageDraw, x: int, y: int, shape: str, size: int, col) -> None:
    """P2 mark: filled outlined shape of the given type and size, centered."""
    s = size // 2
    if shape == "square":
        d.rectangle([x - s, y - s, x + s, y + s], fill=col, outline=(0, 0, 0))
    elif shape == "circle":
        d.ellipse([x - s, y - s, x + s, y + s], fill=col, outline=(0, 0, 0))
    elif shape == "triangle":
        d.polygon([(x, y - s), (x - s, y + s), (x + s, y + s)], fill=col, outline=(0, 0, 0))
    else:  # diamond
        d.polygon([(x, y - s), (x + s, y), (x, y + s), (x - s, y)], fill=col, outline=(0, 0, 0))


def _draw_icon_row(d: ImageDraw.ImageDraw, view_w: int, view_h: int) -> list[dict]:
    """Bottom-row strip of boxed glyphs A.. at graded sizes; small-target acuity."""
    row: list[dict] = []
    iy = view_h - 40
    for j, size in enumerate(ICON_ROW_SIZES):
        ix = 120 + j * 160
        s = size // 2
        d.rectangle([ix - s, iy - s, ix + s, iy + s], outline=(30, 30, 30), width=2)
        d.line([(ix - s + 3, iy), (ix + s - 3, iy)], fill=(30, 30, 30), width=2)
        _badge(d, ix, iy - s - 14, string.ascii_uppercase[j], size=16)
        row.append({"label": string.ascii_uppercase[j], "x": ix, "y": iy, "size": size})
    return row


def _overlay_grid(base_img: "Image.Image", cols: int, rows: int) -> "Image.Image":
    """POC-style labelled grid overlay: cyan lines, magenta A1.. cell labels.

    Convention matches the POC exactly: row letter 'A'+r from the top, column
    number c+1 from the left (see :func:`_grid_cell`).
    """
    img = base_img.convert("RGBA")
    ov = Image.new("RGBA", img.size, (255, 255, 255, 0))
    d = ImageDraw.Draw(ov)
    w, h = img.size
    cw, ch = w / cols, h / rows
    for c in range(1, cols):
        d.line([(c * cw, 0), (c * cw, h)], fill=(0, 255, 255, 180), width=2)
    for r in range(1, rows):
        d.line([(0, r * ch), (w, r * ch)], fill=(0, 255, 255, 180), width=2)
    for r in range(rows):
        for c in range(cols):
            d.text((c * cw + cw / 2, r * ch + ch / 2), f"{chr(65 + r)}{c + 1}",
                   fill=(255, 0, 255, 255), font=_font(24), anchor="mm",
                   stroke_width=3, stroke_fill=(255, 255, 0, 255))
    return Image.alpha_composite(img, ov).convert("RGB")


def _grid_cell(cx: float, cy: float, cw: float, ch: float) -> str:
    """POC cell label for a point: row letter 'A'+floor(cy/ch), col floor(cx/cw)+1.

    A target's cell is the cell its center falls in (points exactly on a top/left
    edge belong to the lower/right cell, matching the POC's int(y//ch) math).
    """
    return f"{chr(65 + int(cy // ch))}{int(cx // cw) + 1}"


def _dist_to_nearest_gridline(cx: float, cy: float, cw: float, ch: float) -> float:
    """Min distance (px) from a point to the nearest vertical or horizontal line."""
    rx = cx % cw
    ry = cy % ch
    return min(rx, cw - rx, ry, ch - ry)


def _boundary_points(base_pts: list, view_w: int, view_h: int, cols: int, rows: int,
                     want: int, margin: int = MARGIN, min_sep: int = MIN_SEP) -> list[tuple[int, int]]:
    """Deterministically place ``want`` targets ~2 px off grid intersections.

    Scans interior intersections in fixed order, cycles the offset through the
    four quadrants, and keeps the first candidates that stay in-bounds and
    ``min_sep`` away from everything placed so far. No RNG -> reproducible.
    """
    cw, ch = view_w / cols, view_h / rows
    offsets = [(2, 2), (-2, -2), (2, -2), (-2, 2)]
    placed = list(base_pts)
    out: list[tuple[int, int]] = []
    for r in range(1, rows):
        for c in range(1, cols):
            if len(out) >= want:
                return out
            ox, oy = offsets[(r * cols + c) % len(offsets)]
            x = int(round(c * cw)) + ox
            y = int(round(r * ch)) + oy
            if not (margin <= x <= view_w - margin and margin <= y <= view_h - margin):
                continue
            if all((x - px) ** 2 + (y - py) ** 2 >= min_sep ** 2 for px, py in placed):
                out.append((x, y))
                placed.append((x, y))
    return out


def _som_bonus(pts: list, icon_row: list, view_w: int, view_h: int) -> list[dict]:
    """Extra descriptive queries (NOT scored) with server-computed answers."""
    def nearest(corner: tuple[float, float]) -> int:
        i = min(range(len(pts)),
                key=lambda k: (pts[k][0] - corner[0]) ** 2 + (pts[k][1] - corner[1]) ** 2)
        return i + 1

    smallest = min(icon_row, key=lambda r: r["size"])["label"]
    largest = max(icon_row, key=lambda r: r["size"])["label"]
    return [
        {"query": "Which numbered marker is nearest the top-right corner?",
         "answer": nearest((view_w, 0))},
        {"query": "Which numbered marker is nearest the bottom-left corner?",
         "answer": nearest((0, view_h))},
        {"query": "Which lettered icon in the bottom row is the smallest?",
         "answer": smallest},
        {"query": "Which lettered icon in the bottom row is the largest?",
         "answer": largest},
    ]


# --------------------------------------------------------------------------- #
# Probe generators
# --------------------------------------------------------------------------- #
def generate_direct_probe(view_w: int, view_h: int, seed: int = 42, n: int = 12) -> Probe:
    """P1: ``n`` numbered crosshair targets at known random positions.

    Targets respect a margin and a minimum pairwise separation. Each carries a
    nominal ``size`` from the hit-target ladder so :func:`score_direct` can
    stratify pointing error by target size. The client is asked for each id's
    ``(x, y)``; the tier score is the median radial error in VIEW px.
    """
    pts = _place_points(view_w, view_h, seed, n)
    targets = [
        Target(id=i + 1, cx=x, cy=y,
               label=f"{COLOR_NAMES[i % len(COLOR_NAMES)]} crosshair",
               size=ICON_SIZES[i % len(ICON_SIZES)])
        for i, (x, y) in enumerate(pts)
    ]
    img = Image.new("RGB", (view_w, view_h), BG)
    _draw_crosshairs(ImageDraw.Draw(img), targets)
    queries = [f"Report the (x, y) pixel center of crosshair #{t.id}." for t in targets]
    meta = {
        "kind": "direct", "seed": seed, "view": [view_w, view_h],
        "margin": MARGIN, "min_sep": MIN_SEP, "arm": CROSSHAIR_ARM,
        "sizes": [t.size for t in targets],
        "batch_query": ("Return JSON [{\"id\": N, \"x\": .., \"y\": ..}, ...] with the "
                        "pixel center of every numbered crosshair."),
    }
    return Probe(kind="direct", image=img, targets=targets, queries=queries, meta=meta)


def generate_som_probe(view_w: int, view_h: int, seed: int = 42) -> Probe:
    """P2: labelled shapes (4 types x graded sizes 16-48 px) plus an icon row.

    Uses the same 12 positions as P1. Each shape gets a numbered badge; queries
    ask the client to bind a described referent (e.g. "the red square") to its
    marker number. The tier score is id-binding accuracy (no coordinates needed),
    so ``Target.label`` is left empty and :func:`score_ids` scores against ``id``.
    """
    pts = _place_points(view_w, view_h, seed, N_TARGETS)
    img = Image.new("RGB", (view_w, view_h), BG)
    d = ImageDraw.Draw(img)
    targets: list[Target] = []
    referents: list[str] = []
    som_meta: list[dict] = []
    for i, (x, y) in enumerate(pts):
        col = PALETTE[i % len(PALETTE)]
        size = ICON_SIZES[i % len(ICON_SIZES)]
        shape = SHAPES[i % len(SHAPES)]
        s = size // 2
        _draw_shape(d, x, y, shape, size, col)
        _badge(d, x + s + 12, y - s - 8, str(i + 1))
        referent = f"{COLOR_NAMES[i % len(COLOR_NAMES)]} {shape}"
        referents.append(referent)
        targets.append(Target(id=i + 1, cx=x, cy=y, label="", size=size))
        som_meta.append({
            "id": i + 1, "shape": shape, "size": size, "color": col,
            "referent": referent, "bbox": [x - s, y - s, x + s, y + s],
        })
    icon_row = _draw_icon_row(d, view_w, view_h)
    queries = [f"Which numbered marker is the {r}?" for r in referents]
    meta = {
        "kind": "som", "seed": seed, "view": [view_w, view_h],
        "shapes": SHAPES, "sizes": ICON_SIZES, "som": som_meta,
        "icon_row": icon_row, "referents": referents, "scored_by": "id",
        "bonus": _som_bonus(pts, icon_row, view_w, view_h),
    }
    return Probe(kind="som", image=img, targets=targets, queries=queries, meta=meta)


def generate_grid_probe(view_w: int, view_h: int, seed: int = 42,
                        cols: int = 16, rows: int = 9) -> Probe:
    """P3: the direct-probe targets under a POC-style labelled grid.

    The 12 shared targets appear as crosshairs beneath a ``cols`` x ``rows``
    grid (rows A.. from top, cols 1.. from left). ``N_BOUNDARY_TARGETS`` extra
    targets are placed ~2 px off grid intersections to deliberately exercise
    boundary-straddling cases. The client is asked for each id's grid cell; the
    tier score is cell accuracy (each target's true cell is stored in
    ``Target.label`` for :func:`score_ids`).
    """
    pts = _place_points(view_w, view_h, seed, N_TARGETS)
    cw, ch = view_w / cols, view_h / rows
    targets = [
        Target(id=i + 1, cx=x, cy=y, label=_grid_cell(x, y, cw, ch),
               size=ICON_SIZES[i % len(ICON_SIZES)])
        for i, (x, y) in enumerate(pts)
    ]
    extras = _boundary_points(pts, view_w, view_h, cols, rows, N_BOUNDARY_TARGETS)
    for j, (x, y) in enumerate(extras):
        targets.append(Target(id=N_TARGETS + j + 1, cx=x, cy=y,
                              label=_grid_cell(x, y, cw, ch), size=0))

    base_img = Image.new("RGB", (view_w, view_h), BG)
    _draw_crosshairs(ImageDraw.Draw(base_img), targets)
    img = _overlay_grid(base_img, cols, rows)

    queries = [f"Which grid cell contains crosshair #{t.id}?" for t in targets]
    meta = {
        "kind": "grid", "seed": seed, "view": [view_w, view_h],
        "cols": cols, "rows": rows, "cw": cw, "ch": ch,
        "n_base": N_TARGETS, "n_boundary": len(extras),
        "boundary_target_ids": [N_TARGETS + j + 1 for j in range(len(extras))],
        "dist_to_gridline": {t.id: round(_dist_to_nearest_gridline(t.cx, t.cy, cw, ch), 2)
                             for t in targets},
    }
    return Probe(kind="grid", image=img, targets=targets, queries=queries, meta=meta)


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
def _as_xy(reported) -> tuple[float, float] | None:
    """Coerce a reported point to (x, y) floats; ``None`` if unparseable.

    Accepts (x, y) sequences and {"x": .., "y": ..} dicts.
    """
    if reported is None:
        return None
    if isinstance(reported, dict):
        try:
            return (float(reported["x"]), float(reported["y"]))
        except (KeyError, TypeError, ValueError):
            return None
    try:
        x, y = reported
        return (float(x), float(y))
    except (TypeError, ValueError):
        return None


def score_direct(reported: list[tuple[float, float]], targets: list) -> dict:
    """Score a DIRECT exam: radial error between reported and true centers.

    ``reported[i]`` is the client's ``(x, y)`` for ``targets[i]``. Returns
    ``{"median_err", "mean_err", "per_size", "n"}`` in VIEW px (plus mismatch
    diagnostics). Robust to length mismatch (scores the overlap and notes it);
    unparseable / missing points are skipped and counted, not silently ignored.
    """
    n_targets, n_reported = len(targets), len(reported)
    m = min(n_targets, n_reported)
    errs: list[float] = []
    per_size_errs: dict[int, list[float]] = {}
    n_invalid = 0
    for i in range(m):
        pt = _as_xy(reported[i])
        if pt is None:
            n_invalid += 1
            continue
        t = targets[i]
        e = math.hypot(pt[0] - t.cx, pt[1] - t.cy)
        errs.append(e)
        per_size_errs.setdefault(t.size, []).append(e)

    median_err = statistics.median(errs) if errs else math.inf
    mean_err = statistics.fmean(errs) if errs else math.inf
    per_size = {sz: statistics.median(v) for sz, v in sorted(per_size_errs.items())}

    notes = []
    if n_targets != n_reported:
        notes.append(f"length mismatch: {n_reported} reported vs {n_targets} targets; "
                     f"scored overlap of {m}")
    if n_invalid:
        notes.append(f"{n_invalid} reported point(s) unparseable/missing, skipped")
    return {
        "median_err": median_err,
        "mean_err": mean_err,
        "per_size": per_size,
        "n": len(errs),
        "n_reported": n_reported,
        "n_targets": n_targets,
        "n_invalid": n_invalid,
        "note": "; ".join(notes),
    }


def _norm(a) -> str:
    """Canonicalize an answer for comparison: whitespace-free, lowercase.

    Integer-valued floats collapse to their int form so ``3.0`` matches ``3``.
    """
    if a is None:
        return "\x00none"
    if isinstance(a, bool):
        return str(a).lower()
    if isinstance(a, int):
        return str(a)
    if isinstance(a, float):
        return str(int(a)) if a.is_integer() else format(a, "g")
    return "".join(str(a).split()).lower()


def _expected_answer(t: Target) -> str:
    """The scored ground-truth answer for a target.

    ``Target.label`` when set (grid probe stores the cell there); otherwise the
    marker ``id`` as a string (SOM probe -> id-binding accuracy).
    """
    if isinstance(t.label, str) and t.label.strip():
        return t.label.strip()
    return str(t.id)


def score_ids(reported: list, targets: list) -> dict:
    """Score a SOM/grid exam: fraction of correct id/cell bindings.

    ``reported[i]`` is the client's answer (id / letter / cell string) for
    ``targets[i]``. Returns ``{"accuracy", "n", "correct"}`` where ``n`` is the
    number of exam questions (``len(targets)``) -- missing or unparseable
    answers count as wrong, so the 90% gate stays meaningful. Comparison is
    whitespace-insensitive and case-insensitive (see :func:`_norm`).
    """
    n = len(targets)
    m = min(n, len(reported))
    correct = 0
    for i in range(m):
        if reported[i] is None:
            continue
        if _norm(reported[i]) == _norm(_expected_answer(targets[i])):
            correct += 1
    accuracy = correct / n if n else 0.0
    note = ""
    if len(reported) != n:
        note = (f"length mismatch: {len(reported)} reported vs {n} targets; "
                f"missing answers counted incorrect")
    return {"accuracy": accuracy, "n": n, "correct": correct,
            "n_reported": len(reported), "note": note}


# --------------------------------------------------------------------------- #
# Tier selection
# --------------------------------------------------------------------------- #
def select_tier(direct: dict | None, som: dict | None, grid: dict | None) -> dict:
    """Apply the H3 §5 gates and choose the interaction tier.

    Priority DIRECT > SOM > GRID_LADDER (cheapest capable tier first). Returns
    ``{"tier", "reason", "saccade_confirm_below_px"}``. DIRECT still requires a
    saccade-confirm for small targets; that threshold (raw px) is encoded in the
    return, as is the fallback's "always confirm" sentinel.
    """
    # DIRECT: median radial error within the Rayleigh-justified 8 VIEW px gate.
    if direct is not None:
        me = direct.get("median_err", math.inf)
        if me is not None and math.isfinite(me) and me <= DIRECT_MEDIAN_ERR_MAX:
            return {
                "tier": "DIRECT",
                "reason": (f"median direct error {me:.2f} <= {DIRECT_MEDIAN_ERR_MAX} VIEW px "
                           f"(H3 sec.5 Rayleigh gate); trust client pixel coords, but "
                           f"saccade-confirm targets < {DIRECT_SACCADE_CONFIRM_BELOW_PX} raw px"),
                "saccade_confirm_below_px": DIRECT_SACCADE_CONFIRM_BELOW_PX,
            }

    # SOM: id-binding accuracy clears 90%.
    if som is not None:
        acc = som.get("accuracy", 0.0)
        if acc >= SOM_ACCURACY_MIN:
            return {
                "tier": "SOM",
                "reason": (f"SoM id-binding accuracy {acc:.0%} >= {SOM_ACCURACY_MIN:.0%} "
                           f"(H3 sec.5); click centers of server-known mark rects, "
                           f"no per-click saccade needed"),
                "saccade_confirm_below_px": 0,
            }

    # GRID_LADDER: grid-cell accuracy clears 90%.
    if grid is not None:
        acc = grid.get("accuracy", 0.0)
        if acc >= GRID_ACCURACY_MIN:
            return {
                "tier": "GRID_LADDER",
                "reason": (f"grid-cell accuracy {acc:.0%} >= {GRID_ACCURACY_MIN:.0%} "
                           f"(H3 sec.5); labelled-grid + zoom ladder, saccade-confirm "
                           f"targets < {GRID_SACCADE_CONFIRM_BELOW_PX} raw px"),
                "saccade_confirm_below_px": GRID_SACCADE_CONFIRM_BELOW_PX,
            }

    # Fallback: nothing cleared its gate -> weakest client, ladder + always-confirm.
    bits = []
    if direct is not None:
        bits.append(f"direct median {direct.get('median_err', math.inf):.2f} > "
                    f"{DIRECT_MEDIAN_ERR_MAX} VIEW px")
    if som is not None:
        bits.append(f"SoM {som.get('accuracy', 0.0):.0%} < {SOM_ACCURACY_MIN:.0%}")
    if grid is not None:
        bits.append(f"grid {grid.get('accuracy', 0.0):.0%} < {GRID_ACCURACY_MIN:.0%}")
    diag = "; ".join(bits) if bits else "no exam data supplied"
    return {
        "tier": "GRID_LADDER",
        "reason": (f"no gate passed ({diag}); GRID_LADDER with mandatory saccade-confirm "
                   f"on every click (H3 sec.5)"),
        "saccade_confirm_below_px": SACCADE_CONFIRM_ALWAYS_PX,
    }


# --------------------------------------------------------------------------- #
# Self-test: generate all three probes, verify determinism + ground truth,
# save PNGs, and exercise scoring + tier selection on perfect/noisy/random
# synthetic clients. No screen capture, no input injection.
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import json
    import sys
    import tempfile
    from pathlib import Path

    VW, VH = 1456, 819
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "agent-grounding"
    out_dir.mkdir(parents=True, exist_ok=True)

    def line(c: str = "-") -> None:
        print(c * 72)

    line("=")
    print(f"GROUNDING EXAM self-test  |  view={VW}x{VH}  seed=42  out={out_dir}")
    line("=")

    direct = generate_direct_probe(VW, VH)
    som = generate_som_probe(VW, VH)
    grid = generate_grid_probe(VW, VH)

    # ---- counts + a few truth rows ----
    print(f"P1 direct : {len(direct.targets)} targets, {len(direct.queries)} queries, "
          f"image {direct.image.size} {direct.image.mode}")
    print(f"P2 som    : {len(som.targets)} targets, {len(som.queries)} queries, "
          f"image {som.image.size} {som.image.mode}")
    print(f"P3 grid   : {len(grid.targets)} targets "
          f"({grid.meta['n_base']} base + {grid.meta['n_boundary']} boundary), "
          f"{len(grid.queries)} queries, image {grid.image.size} {grid.image.mode}")
    line()
    print("P1 truth rows (id, cx, cy, size, label):")
    for t in direct.targets[:4]:
        print(f"   id{t.id:<2} ({t.cx:4d},{t.cy:4d})  size={t.size:<3} {t.label}")
    print("P2 truth rows (id, cx, cy, size, referent):")
    for t, q in list(zip(som.targets, som.meta["referents"]))[:4]:
        print(f"   id{t.id:<2} ({t.cx:4d},{t.cy:4d})  size={t.size:<3} {q}")
    print("P3 truth rows (id, cx, cy, cell, dist-to-gridline px):")
    for t in grid.targets:
        tag = "  <-- boundary" if t.id in grid.meta["boundary_target_ids"] else ""
        print(f"   id{t.id:<2} ({t.cx:4d},{t.cy:4d})  cell={t.label:<4} "
              f"dist={grid.meta['dist_to_gridline'][t.id]:>5}{tag}")

    # ---- verify reproduction of Agent 3's known ground truth ----
    line()
    ok_id1 = (direct.targets[0].cx, direct.targets[0].cy) == (1369, 174)
    ok_id7 = (direct.targets[6].cx, direct.targets[6].cy) == (125, 90)
    ok_cell = grid.targets[0].label == "B16" and grid.targets[1].label == "D2"
    print(f"ground-truth match vs probe_truth.json: id1=(1369,174) {ok_id1}, "
          f"id7=(125,90) {ok_id7}, cells B16/D2 {ok_cell}")

    # ---- determinism: same seed -> identical image bytes + coords ----
    d2 = generate_direct_probe(VW, VH)
    g2 = generate_grid_probe(VW, VH)
    det_img = direct.image.tobytes() == d2.image.tobytes() and grid.image.tobytes() == g2.image.tobytes()
    det_pts = ([(t.cx, t.cy) for t in direct.targets] == [(t.cx, t.cy) for t in d2.targets]
               and [(t.cx, t.cy) for t in grid.targets] == [(t.cx, t.cy) for t in g2.targets])
    # cross-probe: the 12 shared positions are identical across P1/P2/P3
    shared = ([(t.cx, t.cy) for t in direct.targets[:12]] == [(t.cx, t.cy) for t in som.targets[:12]]
              == [(t.cx, t.cy) for t in grid.targets[:12]])
    # boundary targets really do straddle grid lines
    straddle = all(grid.meta["dist_to_gridline"][i] <= 3.0 for i in grid.meta["boundary_target_ids"])
    print(f"determinism: image-bytes {det_img}, coords {det_pts} | "
          f"shared 12 positions across P1/P2/P3 {shared} | boundary straddle<=3px {straddle}")
    assert ok_id1 and ok_id7 and ok_cell and det_img and det_pts and shared and straddle

    # ---- save PNGs ----
    direct.image.save(out_dir / "probe_P1_direct.png")
    som.image.save(out_dir / "probe_P2_som.png")
    grid.image.save(out_dir / "probe_P3_grid.png")
    line()
    print("saved:", ", ".join(sorted(p.name for p in out_dir.glob("probe_*.png"))))

    # ---- synthetic clients + scoring + tier selection ----
    true_pts = [(t.cx, t.cy) for t in direct.targets]
    true_ids = [t.id for t in som.targets]
    true_cells = [t.label.lower() for t in grid.targets]  # lowercase -> tests _norm

    def noisy_pts(sigma: float, seed: int) -> list[tuple[float, float]]:
        rng = random.Random(seed)
        return [(x + rng.gauss(0, sigma), y + rng.gauss(0, sigma)) for x, y in true_pts]

    def corrupt(seq: list, k: int, seed: int, pool) -> list:
        """Return a copy of seq with k entries replaced by wrong values."""
        rng = random.Random(seed)
        out = list(seq)
        for i in rng.sample(range(len(out)), k):
            wrong = rng.choice(pool)
            while _norm(wrong) == _norm(out[i]):
                wrong = rng.choice(pool)
            out[i] = wrong
        return out

    cell_pool = [t.label for t in grid.targets]
    id_pool = list(range(1, N_TARGETS + 1))

    line("=")
    print("SCORING + TIER SELECTION")
    line("=")

    def report(name: str, d, s, g) -> None:
        tier = select_tier(d, s, g)
        dm = f"{d['median_err']:.2f}" if d else "n/a"
        sa = f"{s['accuracy']:.0%}" if s else "n/a"
        ga = f"{g['accuracy']:.0%}" if g else "n/a"
        print(f"\n[{name}]")
        print(f"   direct median_err = {dm} VIEW px  |  som acc = {sa}  |  grid acc = {ga}")
        print(f"   -> TIER = {tier['tier']}  (saccade_confirm_below_px = "
              f"{tier['saccade_confirm_below_px']})")
        print(f"      reason: {tier['reason']}")

    # 1) perfect client -> DIRECT
    d_perfect = score_direct(true_pts, direct.targets)
    s_perfect = score_ids(true_ids, som.targets)
    g_perfect = score_ids(true_cells, grid.targets)
    report("perfect client", d_perfect, s_perfect, g_perfect)
    print(f"      per_size medians: {d_perfect['per_size']}")

    # 2) 20 px-noisy client, good at id-binding -> SOM (metric fails, discrimination holds)
    d_n20 = score_direct(noisy_pts(20, 7), direct.targets)
    s_n20 = score_ids(corrupt(true_ids, 1, 11, id_pool), som.targets)      # 11/12 = 92%
    g_n20 = score_ids(true_cells, grid.targets)
    report("20px-noisy, strong id-binding", d_n20, s_n20, g_n20)

    # 3) 20 px-noisy client, weak at SoM but reads the grid -> GRID_LADDER ("depending")
    d_n20b = score_direct(noisy_pts(20, 3), direct.targets)
    s_weak = score_ids(corrupt(true_ids, 7, 5, id_pool), som.targets)      # ~42%
    g_good = score_ids(corrupt(true_cells, 1, 9, cell_pool), grid.targets)  # ~94%
    report("20px-noisy, weak SoM / strong grid", d_n20b, s_weak, g_good)

    # 4) random client -> GRID_LADDER with always-confirm
    rng = random.Random(99)
    d_rand = score_direct([(rng.uniform(0, VW), rng.uniform(0, VH)) for _ in true_pts], direct.targets)
    s_rand = score_ids([rng.choice(id_pool) for _ in som.targets], som.targets)
    g_rand = score_ids([rng.choice(cell_pool) for _ in grid.targets], grid.targets)
    report("random client", d_rand, s_rand, g_rand)

    # 5) robustness: length mismatch + unparseable points are handled, not crashing
    line()
    mism = score_direct([(0, 0), None, {"x": 561, "y": 288}], direct.targets)
    print(f"robustness (3 reported incl. None/dict vs 12 targets): "
          f"n={mism['n']} median={mism['median_err']:.2f} note='{mism['note']}'")

    line("=")
    print("SELF-TEST COMPLETE — all assertions passed.")
    line("=")
