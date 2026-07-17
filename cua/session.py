"""Per-session server state and target resolution (axiom A3).

Holds everything between MCP calls: the monitor set, the latest full-monitor
capture (the staleness reference), rendered grid/zoom frames, the element map, the
CV mark map, the client tier, and the arm (dry-run) flag. Every coordinate stored
here is RAW physical px (the canonical space).

Target resolution is the heart of the fix for the POC's label bugs (L2/L3): a
grid label is only ever interpreted against the exact rect of the frame that
issued it, and every non-element target must name its ``frame_id``.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field

from . import capture as cap
from . import geometry as geo
from .geometry import Rect


def _xy(val, what: str) -> tuple[float, float]:
    """Validate a [x,y] pair -> floats, raising a clean ValueError (not TypeError)."""
    if not isinstance(val, (list, tuple)) or len(val) != 2:
        raise ValueError(f"{what} must be [x, y]")
    try:
        return float(val[0]), float(val[1])
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be two numbers")


@dataclass
class GridFrame:
    """A rendered labeled view (master grid or a zoom crop)."""
    frame_id: str
    raw_rect: Rect          # RAW region this grid covers
    cols: int
    rows: int
    kind: str               # 'master' | 'zoom'
    depth: int
    monitor_dhash: bytes    # full-monitor dHash when issued (staleness reference)
    monitor_id: int
    view: geo.ViewTransform | None = None  # DISPLAYED-image px -> RAW (incl. any zoom upscale)


class Session:
    def __init__(self):
        self.seq: int = 0
        self.tier: str = "T1"          # T0 text-only / T1 VLLM / T2 grounding VLLM
        self.saccade_confirm_below_px: int = 40
        self.monitors: list[cap.Monitor] = []
        self.active_monitor_id: int = 1
        self.current_frame: cap.Frame | None = None   # latest full-monitor capture
        self.grids: "OrderedDict[str, GridFrame]" = OrderedDict()
        self.elements: dict[str, object] = {}          # uid -> Element (RAW rects)
        self.elements_frame_id: str | None = None       # frame the element map came from
        self.elements_hwnd: int = 0                      # foreground hwnd at that observe
        self.marks: "OrderedDict[str, dict]" = OrderedDict()  # frame_id -> {mid: (rawx,rawy)}
        self.started_at: float = time.time()
        self.saccade: dict | None = None   # active refine loop: {state, frame, action, button}
        self.audit: list[dict] = []
        self._frame_cache: "OrderedDict[str, cap.Frame]" = OrderedDict()

    # -- ids / monitors --
    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def refresh_monitors(self) -> list[cap.Monitor]:
        self.monitors = cap.enumerate_monitors()
        if not any(m.id == self.active_monitor_id for m in self.monitors):
            self.active_monitor_id = self.monitors[0].id if self.monitors else 1
        return self.monitors

    def monitor(self, monitor_id: int | None = None) -> cap.Monitor:
        mid = monitor_id or self.active_monitor_id
        for m in self.monitors:
            if m.id == mid:
                return m
        if not self.monitors:
            self.refresh_monitors()
        return self.monitors[0]

    # -- frames --
    def set_monitor_frame(self, frame: cap.Frame) -> GridFrame:
        """Store a full-monitor capture as current + register its master grid."""
        self.current_frame = frame
        self.active_monitor_id = frame.monitor_id   # _capture(None,...) & register_zoom track the observed monitor
        self._frame_cache[frame.frame_id] = frame
        while len(self._frame_cache) > 8:
            self._frame_cache.popitem(last=False)
        gf = GridFrame(frame_id=frame.frame_id, raw_rect=frame.region,
                       cols=geo.MASTER_COLS, rows=geo.MASTER_ROWS, kind="master",
                       depth=0, monitor_dhash=frame.dhash, monitor_id=frame.monitor_id,
                       view=frame.view)
        self._register(gf)
        return gf

    def register_zoom(self, frame_id: str, raw_rect: Rect, cols: int, rows: int,
                      depth: int, view: geo.ViewTransform | None = None) -> GridFrame:
        gf = GridFrame(frame_id=frame_id, raw_rect=raw_rect, cols=cols, rows=rows,
                       kind="zoom", depth=depth,
                       monitor_dhash=self.current_frame.dhash if self.current_frame else b"",
                       monitor_id=self.active_monitor_id, view=view)
        self._register(gf)
        return gf

    def _register(self, gf: GridFrame) -> None:
        self.grids[gf.frame_id] = gf
        while len(self.grids) > 16:
            self.grids.popitem(last=False)

    def get_frame_rgb(self, frame_id: str):
        fr = self._frame_cache.get(frame_id)
        return fr.rgb if fr else None

    # -- element / mark maps --
    def put_elements(self, elements: list) -> None:
        """Index elements by uid, disambiguating the rare RuntimeId-hash collision
        so no element is silently dropped from the map."""
        m: dict[str, object] = {}
        for e in elements:
            uid = e.uid
            if uid in m:
                i = 2
                while f"{uid}_{i}" in m:
                    i += 1
                uid = f"{uid}_{i}"
                e.uid = uid
            m[uid] = e
        self.elements = m

    def put_marks_view(self, marks: list, view: geo.ViewTransform, frame_id: str) -> None:
        """Store CV marks (VIEW coords) as RAW centers under ids m1..mN, keyed by
        the issuing frame_id so a mark can never be read against a different frame."""
        d = {}
        for i, mk in enumerate(marks, start=1):
            rx, ry = view.view_to_raw(mk.cx, mk.cy)
            d[f"m{i}"] = (rx, ry)
        self.marks[frame_id] = d
        while len(self.marks) > 8:
            self.marks.popitem(last=False)

    def _virtual_bounds(self) -> Rect | None:
        if not self.monitors:
            return None
        xs = [m.rect.x for m in self.monitors] + [m.rect.right for m in self.monitors]
        ys = [m.rect.y for m in self.monitors] + [m.rect.bottom for m in self.monitors]
        return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    # -- staleness --
    def staleness_ref(self, frame_id: str) -> bytes | None:
        gf = self.grids.get(frame_id)
        if gf is not None and gf.monitor_dhash:   # empty bytes -> treat as missing
            return gf.monitor_dhash
        if self.current_frame and self.current_frame.frame_id == frame_id:
            return self.current_frame.dhash
        return None

    # -- target resolution --
    def resolve_target(self, target: dict) -> tuple[float, float, object | None, str | None]:
        """Return (rawx, rawy, element_or_None, frame_id_or_None).

        Raises ValueError on unresolvable targets (unknown id/frame/label).
        """
        if not isinstance(target, dict):
            raise ValueError("target must be an object")
        kind = target.get("kind")

        if kind == "element":
            uid = target.get("id")
            el = self.elements.get(uid)
            if el is None:
                raise ValueError(f"unknown element id {uid!r}; observe first")
            return (el.rect.cx, el.rect.cy, el, None)

        if kind == "mark":
            mid = target.get("id")
            fid = target.get("frame_id")
            if not fid:
                raise ValueError("mark target requires 'frame_id' (marks are per-frame)")
            frame_marks = self.marks.get(fid)
            if not frame_marks or mid not in frame_marks:
                raise ValueError(f"unknown mark {mid!r} for frame {fid!r}; "
                                 "observe with annotate='marks' first")
            rx, ry = frame_marks[mid]
            return (rx, ry, None, fid)

        if kind == "grid":
            fid = target.get("frame_id")
            label = target.get("label", "")
            gf = self.grids.get(fid)
            if gf is None:
                raise ValueError(f"unknown/expired frame_id {fid!r}; re-observe")
            r, c = geo.parse_grid_label(label, gf.cols, gf.rows)
            x, y = geo.cell_center(gf.raw_rect, r, c, gf.cols, gf.rows)
            return (x, y, None, fid)

        if kind == "point":
            fid = target.get("frame_id")
            if "raw" in target:
                x, y = _xy(target["raw"], "point.raw")
                vb = self._virtual_bounds()          # clamp to the desktop, not off-screen
                if vb is not None:
                    x, y = vb.clamp_point(x, y)
                return (x, y, None, fid)
            if "view" in target:
                vx, vy = _xy(target["view"], "point.view")
                # Prefer the frame's stored DISPLAYED-image transform. For zoom
                # frames this inverts the display upscale correctly (the crop is
                # shown magnified); compute_view_transform on the raw rect would
                # ignore that upscale and mis-map the click. Clamp to the frame.
                gf = self.grids.get(fid)
                if gf is not None and gf.view is not None:
                    x, y = gf.view.view_to_raw(vx, vy)
                    x, y = gf.raw_rect.clamp_point(x, y)
                    return (x, y, None, fid)
                fr = self._frame_cache.get(fid)
                if fr is not None:
                    x, y = fr.view.view_to_raw(vx, vy)
                    x, y = fr.region.clamp_point(x, y)
                    return (x, y, None, fid)
                raise ValueError(f"unknown frame_id {fid!r} for view point")
            raise ValueError("point target needs 'raw' or 'view'")

        raise ValueError(f"unknown target kind {kind!r}")

    def log(self, entry: dict) -> None:
        entry.setdefault("ts", time.time())
        self.audit.append(entry)
        if len(self.audit) > 500:
            self.audit = self.audit[-500:]
