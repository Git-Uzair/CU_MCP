"""Classical-CV Set-of-Marks proposal generator for CU-MCP v2 (axiom A1: no ML).

This module is the *tier-3 perception fallback* used when accessibility APIs
(UIA / H1) yield nothing usable: it turns a rendered VIEW frame into a set of
numbered click-anchor rectangles ("marks") that a VLLM can reference by number.

Algorithm — **canny dual-level** — is the sole survivor of the H2 empirical
study (``research/agent-reports/H2-classical-cv.md``). Of five candidate
detectors (canny, MSER, adaptive-threshold, gradient-density, colour-quant) it
alone matched the 5-detector union's leaf center-hit coverage (0.61 on a dense
Electron app, 0.92 on flat WinUI) at ~1/15th the compute (13-16 ms/frame) and
~1/2.6th the mark count. The other four added *zero* marginal coverage and are
deliberately not implemented here.

Design invariants (from the study):
  * Runs on the ~1456 px downscaled VIEW frame the server ships anyway; full-res
    CV is strictly worse *and* slower. This module never captures the screen and
    never downscales — the caller passes the already-downscaled VIEW frame.
  * CV boxes are click **anchors**, not element extents. IoU-vs-UIA maxes ~0.37
    by construction; center-hit is the honest metric. Do not use these rects for
    drag-select or bounding checks.
  * Output is deterministic: identical frame in -> identical marks out. No RNG,
    no time-dependent behaviour.
  * All coordinates are VIEW pixels (top-left origin). The server owns the
    VIEW->physical scale factor and the ``mark_id -> physical center`` map.

Public API: :func:`detect_marks`, :func:`render_overlay`, :func:`marks_legend`,
and the :class:`Mark` dataclass. Import-safe: no screen capture at import time.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

__all__ = ["Mark", "detect_marks", "render_overlay", "marks_legend"]


@dataclass
class Mark:
    """A single click-anchor rectangle, all fields in VIEW pixel coords.

    ``x, y, w, h`` is the rectangle (top-left origin); ``cx, cy`` is its center,
    which is the point the server should translate to physical pixels and click.
    """

    x: int
    y: int
    w: int
    h: int
    cx: int
    cy: int


# --------------------------------------------------------------------------- #
# Tunables that are NOT part of the public contract (validated in the H2 study).
# --------------------------------------------------------------------------- #
_CANNY_LO, _CANNY_HI = 30, 120          # tuned low/high hysteresis thresholds
_NMS_IOU = 0.55                         # keep <0.55; study proved 0.65 too loose
_CONTAIN_FRAC = 0.95                    # child considered "inside" parent at >=95%
_CONTAIN_BIG_FRAC = 0.02               # only collapse parents bigger than 2% frame
_CONTAIN_MAX_CHILDREN = 6              # ...that swallow >=6 kept boxes (container)


def _canny_dual_level(gray: np.ndarray, scale: float) -> tuple[np.ndarray, np.ndarray]:
    """Generate raw proposal boxes from two edge levels.

    Returns ``(boxes, edges)`` where ``boxes`` is an (N,4) float array of
    ``[x, y, w, h]`` and ``edges`` is the Canny edge map (reused for salience).

    Level 1 (tight): Canny -> 3x3 dilation -> external+internal contours. Captures
    glyph clusters, icons and control borders.

    Level 2 (lines): a horizontal-close (~25 px @ full-res, scaled) over the
    dilated edges merges characters into text-line / row / button boxes.

    ``scale = W / 2560`` reproduces the exact kernels validated on the 1456 px
    view (3x3 dilation, 14 px horizontal close). It degrades gracefully for
    other input sizes.
    """
    edges = cv2.Canny(gray, _CANNY_LO, _CANNY_HI)

    # Level 1 — dilate edges into blobs, then bound every contour.
    kd = max(3, int(5 * scale) | 1)  # odd, >=3; == 3 at the 1456 px view
    k_dilate = cv2.getStructuringElement(cv2.MORPH_RECT, (kd, kd))
    dil = cv2.dilate(edges, k_dilate, iterations=2)
    cnts1, _ = cv2.findContours(dil, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    # Level 2 — horizontally close blobs into text lines / rows / buttons.
    kx = max(9, int(25 * scale))  # == 14 at the 1456 px view
    k_horiz = cv2.getStructuringElement(cv2.MORPH_RECT, (kx, 3))
    dil2 = cv2.dilate(dil, k_horiz, iterations=1)
    cnts2, _ = cv2.findContours(dil2, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    boxes = [cv2.boundingRect(c) for c in cnts1]
    boxes += [cv2.boundingRect(c) for c in cnts2]
    if not boxes:
        return np.empty((0, 4), dtype=np.float64), edges
    return np.asarray(boxes, dtype=np.float64), edges


def _edge_salience(boxes: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Salience score per box: count of Canny edge pixels enclosed by the box.

    This is the documented salience heuristic used both to order NMS and to rank
    the ``max_marks`` cap. Boxes that tightly enclose rendered content — text
    runs, icons, button glyphs, list rows — contain many edge pixels; empty
    background rectangles and decorative separators contain few. Therefore:

      * When the cap bites, the most content-bearing boxes are kept and hollow /
        near-empty proposals are dropped first. Edge *count* (not density) is
        used deliberately: density over-favours tiny dense specks and discards
        the wide level-2 text-line / row boxes that carry much of the coverage;
        count preserves both dense small controls and content-rich line boxes
        (measured +0.14 leaf coverage over density when the cap binds).
      * For NMS it ranks a proposal by enclosed content rather than by naive
        smallest-area-first (the round-1 policy that let junk fragments displace
        good boxes). Empirically it yields the same survivor set as the validated
        prefer-smaller NMS on canny boxes at IoU 0.55, so coverage is preserved.

    Computed via an OpenCV summed-area table, so each box is an O(1) lookup.
    """
    h, w = edges.shape[:2]
    integ = cv2.integral((edges > 0).astype(np.uint8), sdepth=cv2.CV_32S)  # (h+1, w+1)

    x0 = np.clip(boxes[:, 0].astype(np.int64), 0, w)
    y0 = np.clip(boxes[:, 1].astype(np.int64), 0, h)
    x1 = np.clip((boxes[:, 0] + boxes[:, 2]).astype(np.int64), 0, w)
    y1 = np.clip((boxes[:, 1] + boxes[:, 3]).astype(np.int64), 0, h)

    edge_count = integ[y1, x1] - integ[y0, x1] - integ[y1, x0] + integ[y0, x0]
    return edge_count.astype(np.float64)


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float) -> np.ndarray:
    """Vectorized greedy NMS. Returns kept row indices, highest score first.

    Standard formulation: repeatedly take the top-scoring box and suppress every
    remaining box whose IoU with it is >= ``iou_thr``; the inner IoU is a single
    vectorized numpy pass, so cost is O(kept x survivors) not O(n^2).
    """
    if boxes.shape[0] == 0:
        return np.empty((0,), dtype=np.int64)

    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 0] + boxes[:, 2]
    y2 = boxes[:, 1] + boxes[:, 3]
    areas = boxes[:, 2] * boxes[:, 3]

    order = np.argsort(-scores, kind="stable")
    keep: list[int] = []
    while order.size > 0:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        iw = np.clip(xx2 - xx1, 0.0, None)
        ih = np.clip(yy2 - yy1, 0.0, None)
        inter = iw * ih
        union = areas[i] + areas[rest] - inter
        iou = np.where(union > 0, inter / union, 0.0)
        order = rest[iou < iou_thr]
    return np.asarray(keep, dtype=np.int64)


def _containment_collapse(boxes: np.ndarray, frame_area: float) -> np.ndarray:
    """Boolean keep-mask that drops container boxes.

    A box is dropped iff it is larger than ``_CONTAIN_BIG_FRAC`` of the frame
    *and* fully contains (>= ``_CONTAIN_FRAC`` of the child's area) at least
    ``_CONTAIN_MAX_CHILDREN`` of the other surviving boxes — i.e. it is a panel /
    group wrapper, not a leaf click target.
    """
    n = boxes.shape[0]
    if n == 0:
        return np.empty((0,), dtype=bool)

    areas = boxes[:, 2] * boxes[:, 3]
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 0] + boxes[:, 2]
    y2 = boxes[:, 1] + boxes[:, 3]

    # Pairwise intersection area: rows = parent p, cols = child c.
    ix1 = np.maximum(x1[:, None], x1[None, :])
    iy1 = np.maximum(y1[:, None], y1[None, :])
    ix2 = np.minimum(x2[:, None], x2[None, :])
    iy2 = np.minimum(y2[:, None], y2[None, :])
    iw = np.clip(ix2 - ix1, 0.0, None)
    ih = np.clip(iy2 - iy1, 0.0, None)
    inter = iw * ih

    frac_inside = inter / np.maximum(areas[None, :], 1.0)  # [p, c]
    contains = frac_inside >= _CONTAIN_FRAC
    np.fill_diagonal(contains, False)
    n_children = contains.sum(axis=1)

    is_big = areas > _CONTAIN_BIG_FRAC * frame_area
    drop = is_big & (n_children >= _CONTAIN_MAX_CHILDREN)
    return ~drop


def detect_marks(
    frame_rgb: np.ndarray,
    min_side_px: int = 12,
    max_area_frac: float = 0.40,
    max_aspect: float = 25.0,
    max_marks: int = 150,
) -> list[Mark]:
    """Canny dual-level Set-of-Marks proposal generator (classical CV only).

    Returns click-anchor rectangles in VIEW pixel coordinates. Deterministic.

    Pipeline: Canny dual-level edge/line boxes -> size/aspect filters -> vectorized
    NMS @ IoU 0.55 (edge-count salience, most-salient wins ties) -> containment
    collapse of container panels -> cap to the ``max_marks`` most-salient boxes.
    The survivors are finally renumbered in reading order (top-to-bottom,
    left-to-right) so numbering is intuitive for a VLLM.

    Args:
        frame_rgb: HxWx3 uint8 RGB VIEW frame (~1456 px wide, already downscaled).
        min_side_px: reject boxes whose shorter side is < this (VIEW px). NOTE:
            this is the single biggest coverage lever. At the contract default of
            12 the module returns a smaller, cleaner mark set (measured leaf
            center-hit ~0.23 on a dense Electron app, ~0.83 on flat WinUI);
            passing ``min_side_px=6`` (== the H2 study's "~12 physical px" at the
            ~1.76x view scale) reproduces the study's headline 0.61 / 0.92. Choose
            per tier: 12 for fewer marks + rely on the zoom ladder for small
            icons, ~6 for maximum single-pass coverage.
        max_area_frac: reject boxes larger than this fraction of the frame area.
        max_aspect: reject boxes with aspect ratio (long/short) beyond this.
        max_marks: hard cap; if exceeded, the boxes enclosing the most Canny edge
            content (see :func:`_edge_salience`) are kept.

    Returns:
        List of :class:`Mark`, numbered implicitly by list position (1-based when
        rendered / legended), in reading order. Empty list for degenerate input.
    """
    if frame_rgb is None:
        return []
    arr = np.asarray(frame_rgb)
    if arr.ndim != 3 or arr.shape[2] != 3:
        return []
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    arr = np.ascontiguousarray(arr)

    h, w = arr.shape[:2]
    if h < 3 or w < 3:
        return []

    # --- generate raw boxes (edge map reused for salience below) ---
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    scale = w / 2560.0  # reproduces the validated 1456px kernels; see _canny_dual_level
    boxes, edges = _canny_dual_level(gray, scale)
    if boxes.shape[0] == 0:
        return []

    # --- size / aspect filters (contract, VIEW px) ---
    bw = boxes[:, 2]
    bh = boxes[:, 3]
    area = bw * bh
    frame_area = float(w * h)
    min_side = np.minimum(bw, bh)
    aspect = np.maximum(bw, bh) / np.maximum(min_side, 1.0)
    keep = (
        (bw > 0)
        & (bh > 0)
        & (min_side >= float(min_side_px))
        & (area <= max_area_frac * frame_area)
        & (aspect <= max_aspect)
    )
    boxes = boxes[keep]
    if boxes.shape[0] == 0:
        return []

    # --- salience, NMS, containment collapse ---
    salience = _edge_salience(boxes, edges)
    kept_idx = _nms(boxes, salience, _NMS_IOU)
    boxes = boxes[kept_idx]
    salience = salience[kept_idx]

    keep_mask = _containment_collapse(boxes, frame_area)
    boxes = boxes[keep_mask]
    salience = salience[keep_mask]
    if boxes.shape[0] == 0:
        return []

    # --- cap: keep the most salient, then renumber in reading order ---
    if boxes.shape[0] > max_marks:
        top = np.argsort(-salience, kind="stable")[:max_marks]
        boxes = boxes[top]

    # Reading order: band rows by ~3% of frame height, then left-to-right.
    cx = boxes[:, 0] + boxes[:, 2] / 2.0
    cy = boxes[:, 1] + boxes[:, 3] / 2.0
    band = max(8.0, 0.03 * h)
    order = np.lexsort((cx, np.floor(cy / band)))
    boxes = boxes[order]

    marks: list[Mark] = []
    for x, y, bw_, bh_ in boxes:
        xi, yi, wi, hi = int(round(x)), int(round(y)), int(round(bw_)), int(round(bh_))
        marks.append(
            Mark(x=xi, y=yi, w=wi, h=hi, cx=xi + wi // 2, cy=yi + hi // 2)
        )
    return marks


def _load_font(font_size: int) -> ImageFont.ImageFont:
    """Best-effort bitmap/default font at ``font_size`` (Pillow-version safe)."""
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:  # very old Pillow: no size kwarg
        return ImageFont.load_default()


def render_overlay(
    frame_rgb: np.ndarray,
    marks: list[Mark],
    font_size: int = 13,
) -> "Image.Image":
    """Draw numbered translucent boxes + legible labels; return an RGB PIL image.

    Marks are numbered ``1..N`` in the order given. Boxes are drawn as
    semi-transparent cyan rectangles (visible on light and dark content without
    hiding it); labels use the POC's magenta-text / yellow-outline style, which
    is essentially absent from real UIs and stays legible over any background.
    """
    arr = np.ascontiguousarray(np.asarray(frame_rgb, dtype=np.uint8))
    base = Image.fromarray(arr, "RGB").convert("RGBA")
    if not marks:
        return base.convert("RGB")

    w, h = base.size
    overlay = Image.new("RGBA", base.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    font = _load_font(font_size)

    box_outline = (0, 255, 255, 210)   # cyan, semi-transparent
    box_fill = (0, 255, 255, 22)       # faint wash so the box reads as a box
    text_fill = (255, 0, 255, 255)     # magenta
    text_stroke = (255, 255, 0, 255)   # yellow outline
    stroke_w = max(2, font_size // 7)

    for i, m in enumerate(marks, start=1):
        x0, y0 = m.x, m.y
        x1, y1 = m.x + m.w, m.y + m.h
        draw.rectangle([x0, y0, x1, y1], outline=box_outline, fill=box_fill, width=2)

        label = str(i)
        try:
            lb = draw.textbbox((0, 0), label, font=font, stroke_width=stroke_w)
            tw, th = lb[2] - lb[0], lb[3] - lb[1]
        except TypeError:  # pragma: no cover - ancient Pillow
            tw, th = draw.textlength(label, font=font), font_size
        # Prefer just above the box; fall back to just inside the top edge.
        lx = min(max(0, x0), max(0, w - int(tw) - 1))
        ly = y0 - int(th) - 2
        if ly < 0:
            ly = min(y0 + 1, max(0, h - int(th) - 1))
        draw.text(
            (lx, ly),
            label,
            fill=text_fill,
            font=font,
            stroke_width=stroke_w,
            stroke_fill=text_stroke,
        )

    return Image.alpha_composite(base, overlay).convert("RGB")


def marks_legend(marks: list[Mark]) -> str:
    """Compact text legend for text-only clients: ``"N: (cx,cy) WxH"`` per line."""
    return "\n".join(
        f"{i}: ({m.cx},{m.cy}) {m.w}x{m.h}" for i, m in enumerate(marks, start=1)
    )


# --------------------------------------------------------------------------- #
# Read-only self-test: capture the current screen, run the pipeline, save the
# overlay. Never clicks, types, scrolls, or moves the mouse — capture only.
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import ctypes
    import os
    import time

    # Latch Per-Monitor-v2 DPI awareness BEFORE mss, so capture is in physical
    # pixels (mirrors cua._bootstrap; needed because we run as a standalone
    # script here, outside the `cua` package import).
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        _dpi = "PerMonitorV2"
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _dpi = "SystemAware(fallback)"
        except (AttributeError, OSError):
            _dpi = "none"

    import mss

    _MSS = getattr(mss, "MSS", None) or mss.mss  # MSS is the non-deprecated name

    out_dir = (
        r"C:\Users\Uzair\AppData\Local\Temp\claude"
        r"\D--Dev-Uzair-CU-MCP\c41765ad-f80e-4fb4-962a-bb0449280d24"
        r"\scratchpad\agent-cvmarks"
    )
    os.makedirs(out_dir, exist_ok=True)

    # --- READ-ONLY capture of the primary monitor ---
    with _MSS() as sct:
        mon = sct.monitors[1]  # [0] = virtual union of all monitors; [1] = primary
        shot = sct.grab(mon)
    bgra = np.asarray(shot)  # HxWx4, channel order B,G,R,A
    full_rgb = np.ascontiguousarray(bgra[:, :, [2, 1, 0]])  # -> R,G,B
    fh, fw = full_rgb.shape[:2]

    # --- downscale to the 1456 px VIEW (longest edge), INTER_AREA ---
    longest = max(fw, fh)
    if longest > 1456:
        sf = (fw / 1456.0) if fw >= fh else (fh / 1456.0)
        view = cv2.resize(
            full_rgb,
            (int(round(fw / sf)), int(round(fh / sf))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        sf = 1.0
        view = full_rgb
    vh, vw = view.shape[:2]

    # --- run detect_marks (warm-up once, then time a few passes) ---
    detect_marks(view)  # warm-up: first cv2 call pays one-time init cost
    n_iter = 7
    t0 = time.perf_counter()
    for _ in range(n_iter):
        marks = detect_marks(view)
    elapsed_ms = (time.perf_counter() - t0) * 1000 / n_iter

    overlay = render_overlay(view, marks)
    webp_path = os.path.join(out_dir, "cvmarks_selftest.webp")
    overlay.save(webp_path, "WEBP", quality=80)
    legend = marks_legend(marks)
    with open(os.path.join(out_dir, "cvmarks_selftest_legend.txt"), "w", encoding="utf-8") as fh_:
        fh_.write(legend)

    print(f"DPI mode           : {_dpi}")
    print(f"captured (physical): {fw}x{fh}")
    print(f"view   (downscaled): {vw}x{vh}  scale_factor={sf:.4f}")
    print(f"marks detected     : {len(marks)}")
    print(f"detect_marks time  : {elapsed_ms:.2f} ms/frame (mean of {n_iter})")
    print(f"overlay WEBP q80   : {os.path.getsize(webp_path)} bytes -> {webp_path}")
    print("legend (first 5 lines):")
    for line in legend.splitlines()[:5]:
        print(f"  {line}")
