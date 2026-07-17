"""CU-MCP v2 FastMCP server — the tool surface any VLLM attaches to.

Tools: initialize_computer_session, observe, zoom, act, read_text,
calibrate_start/submit, session_control. See FINDINGS.md §12/§13 for the design.

Perception is accessibility-first (text element map with exact rects) plus an
annotated screenshot (grid or CV marks) for vision clients; actions go through a
dry-run-gated Win32 input backend, guarded by a content-hash staleness check, a
safety classifier, and a narrated post-action diff. No server-side ML (A1).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import platform
import time
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.tool import ToolResult
from fastmcp.utilities.types import Image as MCPImage

from . import _bootstrap
from . import capture as cap
from . import cv_marks as cv
from . import geometry as geo
from . import grounding as gr
from . import input_backend as inp
from . import render
from . import safety
from . import verify
from .session import Session
from .uia_worker import get_worker, serialize_elements

ActionType = Literal[
    "move", "hover", "click", "double_click", "right_click", "middle_click",
    "mouse_down", "mouse_up", "drag", "scroll", "key", "key_down", "key_up",
    "type_text", "wait", "done",
]

# Per-action settle time before the verification capture (ms).
_SETTLE = {"click": 150, "double_click": 200, "right_click": 150, "type_text": 100,
           "key": 120, "drag": 200, "scroll": 200, "move": 30, "hover": 60,
           "default": 120}

SESSION = Session()
_CALIB: dict = {}


def _dry_run_default() -> bool:
    """Fail-SAFE: simulate input unless the operator explicitly opts into live input
    with CUA_LIVE=1 (CUA_DRY_RUN=1 also forces simulate). A machine-control server
    should not fire real input just because a client connected."""
    if os.environ.get("CUA_DRY_RUN", "").lower() in ("1", "true", "yes", "on"):
        return True
    return os.environ.get("CUA_LIVE", "").lower() not in ("1", "true", "yes", "on")


# ctypes signatures pinned so 64-bit HWNDs aren't truncated.
_u32 = ctypes.windll.user32
_u32.GetForegroundWindow.restype = ctypes.c_void_p
_u32.WindowFromPoint.restype = ctypes.c_void_p
_u32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]
_u32.GetAncestor.restype = ctypes.c_void_p
_u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]


def _root_window_at(x: float, y: float) -> int:
    """Top-level (root) window under RAW point (x,y) — for the occlusion gate."""
    try:
        hwnd = _u32.WindowFromPoint(ctypes.wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return 0
        root = _u32.GetAncestor(ctypes.c_void_p(hwnd), 2)  # GA_ROOT
        return int(root) if root else int(hwnd)
    except Exception:
        return 0


mcp = FastMCP("CU-MCP-v2")


# ── helpers ──────────────────────────────────────────────────────────────────
def _ensure() -> None:
    w = get_worker()
    if w.init_error:
        raise ToolError(f"UIA worker failed to start: {w.init_error}")
    if not SESSION.monitors:
        SESSION.refresh_monitors()


def _capture(monitor_id: int | None, seq: int) -> cap.Frame:
    mon = SESSION.monitor(monitor_id)
    return cap.capture_monitor(mon, seq=seq)


def _foreground_hwnd() -> int:
    try:
        h = _u32.GetForegroundWindow()
        return int(h) if h else 0
    except Exception:
        return 0


def _foreground_title(hwnd: int | None = None) -> str:
    """Title of the REAL foreground window. NOTE: UIA root-children order lists the
    taskbar first, so list_windows()[0] is NOT the foreground — use GetForegroundWindow."""
    try:
        h = hwnd if hwnd else _foreground_hwnd()
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(512)
        _u32.GetWindowTextW(ctypes.c_void_p(h), buf, 512)
        return buf.value
    except Exception:
        return ""


def _enum_top_windows() -> dict[int, str]:
    """Fast visible-top-window {hwnd: title} snapshot via EnumWindows (~1 ms)."""
    res: dict[int, str] = {}
    try:
        proc_ty = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            if ctypes.windll.user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
                if buf.value:
                    res[int(hwnd)] = buf.value
            return True

        ctypes.windll.user32.EnumWindows(proc_ty(_cb), 0)
    except Exception:
        pass
    return res


def _annotated_image(frame: cap.Frame, annotate: str) -> tuple[bytes, str]:
    """Return (webp_bytes, note) for the shipped screenshot."""
    view = frame.view_image()
    note = ""
    if annotate == "grid":
        img = render.draw_grid(view, geo.MASTER_COLS, geo.MASTER_ROWS)
    elif annotate == "marks":
        import numpy as np
        # min_side_px=6 VIEW px reproduces the study's validated 0.61/0.92 coverage
        # (the 12px contract default is cleaner but ~halves recall on dense UIs).
        marks = cv.detect_marks(np.asarray(view), min_side_px=6)
        SESSION.put_marks_view(marks, frame.view, frame.frame_id)
        img = cv.render_overlay(view, marks)
        note = f"{len(marks)} CV marks (ids m1..m{len(marks)})"
    else:
        img = view
    img = cap.draw_cursor(img, frame)
    return cap.encode_webp(img), note


# ── tools ────────────────────────────────────────────────────────────────────
@mcp.tool
def initialize_computer_session() -> ToolResult:
    """CALL FIRST. Boots the perception/action stack and returns operating context.

    Reports OS, DPI mode, monitors, dry-run state, and the interaction tier. Uses
    accessibility (UI Automation) as the primary channel: prefer `observe` to read
    the screen as a text element list with exact clickable rectangles, and act on
    elements by id — you do not need to be good at pixel coordinates. A labeled
    grid + zoom and (optionally) a grounding self-test are available for precise
    pixel work.
    """
    _ensure()
    dry = _dry_run_default()
    inp.arm(not dry)
    SESSION.refresh_monitors()
    system = platform.system()
    aware = _bootstrap.current_awareness()
    mons = [{"id": m.id, "rect": [int(m.rect.x), int(m.rect.y), int(m.rect.w), int(m.rect.h)],
             "primary": m.is_primary, "scale": round(m.scale, 2)} for m in SESSION.monitors]

    hotkey = {"Windows": "press 'win', wait ~1s, type the app name, press 'enter'",
              "Darwin": "press 'cmd+space', type the app name, press 'enter'"}.get(
        system, "open the OS launcher and type the app name")

    manifesto = f"""SYSTEM READY. OS={system}, DPI awareness={aware} (2=per-monitor-v2),
monitors={len(SESSION.monitors)}, input={'DRY-RUN (simulated)' if dry else 'LIVE'}, tier={SESSION.tier}.

HOW TO OPERATE THIS MACHINE:
1. `observe` returns a TEXT list of on-screen elements: [id] role 'name' (x,y,w,h) patterns.
   Act on them by id — e.g. act(action='click', target={{'kind':'element','id':'e1234'}}).
   This is exact; you do not guess pixels. A screenshot with a 16x9 labeled grid is
   also returned for spatial context.
2. Prefer keyboard: to launch an app, {hotkey} using act(action='key', combo='win')
   then act(action='type_text', text='...'). Use 'tab'/'enter'/'esc' to navigate.
3. For a small target with no accessible element: `observe` shows a grid; call
   `zoom(label, frame_id)` for a 7x7 sub-grid, then click a grid target; or use CV
   marks via observe(annotate='marks').
4. For a tiny target you can't hit reliably by coordinate (smaller than
   ~{SESSION.saccade_confirm_below_px}px), use `refine(target=...)` to get a magnified
   crosshair, nudge it exactly onto the target with refine(move=..., step=...), then
   refine(confirm=true) — nothing is clicked until you confirm.
5. Every action returns a compact result (what changed) instead of a full screenshot,
   so you rarely need to re-observe. Destructive actions require confirm_destructive=true;
   password fields are blocked.

Call `calibrate_start` if you want the server to measure your pixel-pointing and pick
the best interaction mode automatically."""
    return ToolResult(content=manifesto,
                      structured_content={"os": system, "dpi_awareness": aware,
                                          "monitors": mons, "dry_run": dry,
                                          "tier": SESSION.tier})


@mcp.tool
def observe(
    monitor: Annotated[int | None, "Monitor id to observe (default: active/primary)."] = None,
    annotate: Annotated[Literal["grid", "marks", "none"],
                        "Screenshot overlay: 'grid' (16x9 labels), 'marks' (CV numbered anchors), or 'none'."] = "grid",
    include_text: Annotated[bool, "Include the UIA element list (the text channel)."] = True,
    screenshot: Annotated[bool, "Include the annotated screenshot."] = True,
) -> ToolResult:
    """Perceive the screen. Returns a text element map (exact clickable rects) +
    window list + a `frame_id`, and optionally an annotated screenshot. Use the
    returned element ids or grid labels (bound to this frame_id) to act."""
    _ensure()
    seq = SESSION.next_seq()
    frame = _capture(monitor, seq)
    gf = SESSION.set_monitor_frame(frame)

    worker = get_worker()
    truncated = False
    try:
        elements = worker.snapshot()
        truncated = worker.last_snapshot_truncated   # read only on the success path
    except Exception:
        elements = []
    SESSION.put_elements(elements)
    SESSION.elements_frame_id = frame.frame_id   # bind element rects to this frame for staleness
    SESSION.elements_hwnd = _foreground_hwnd()   # for the occlusion gate on element clicks
    try:
        wins = worker.list_windows()
    except Exception:
        wins = []
    fg = _foreground_hwnd()

    parts: list = []
    lines = [f"frame_id={frame.frame_id}  monitor={frame.monitor_id}  tier={SESSION.tier}",
             f"view={frame.view.view_w}x{frame.view.view_h} scale={frame.view.scale:.3f} "
             f"(grid frame_id={gf.frame_id}: rows A-I, cols 1-16)"]
    # NOTE: this is enumeration order, not strict z-order; mark the true foreground.
    lines.append("windows: " + "; ".join(
        f"{w.role} '{w.title}'" + ("*FOREGROUND" if w.hwnd == fg else "") for w in wins[:6]))
    if include_text:
        txt = serialize_elements(elements)
        n = len(txt.splitlines())
        lines.append(f"\nelements ({n} interactive, act by id):\n{txt}" if txt
                     else "\nelements: (none exposed via accessibility; use grid/marks)")
        if truncated:
            lines.append("(NOTE: element list truncated at the node cap — some elements "
                         "are not listed; narrow scope, zoom, or use grid/marks.)")
    parts.append("\n".join(lines))

    if screenshot:
        img_bytes, note = _annotated_image(frame, annotate)
        if note:
            parts[0] = parts[0] + f"\n{note}"
        parts.append(MCPImage(data=img_bytes, format="webp"))

    SESSION.log({"tool": "observe", "seq": seq, "frame_id": frame.frame_id,
                 "elements": len(elements)})
    return ToolResult(content=parts,
                      structured_content={"frame_id": frame.frame_id,
                                          "elements": len([e for e in elements if e.interactive]),
                                          "view": [frame.view.view_w, frame.view.view_h]})


@mcp.tool
def zoom(
    label: Annotated[str, "Grid cell to zoom into (e.g. 'C4'), from a prior observe/zoom frame."],
    frame_id: Annotated[str, "The frame_id the label belongs to (binds the label to its grid)."],
) -> ToolResult:
    """Zoom into a grid cell for pixel precision. Returns a magnified crop with a
    fresh 7x7 sub-grid (labels A1-G7) and a NEW frame_id. Click a sub-grid label
    with that new frame_id, or zoom again. Does not change the screen."""
    _ensure()
    gf = SESSION.grids.get(frame_id)
    if gf is None:
        raise ToolError(f"unknown/expired frame_id {frame_id!r}; call observe first")
    if SESSION.current_frame is None:
        raise ToolError("no current frame; call observe first")
    if gf.depth >= geo.LADDER_MAX_DEPTH:
        raise ToolError(
            f"max zoom depth ({geo.LADDER_MAX_DEPTH}) reached — deeper crops exceed native "
            f"pixel detail (FINDINGS §7). Use a point target for finer precision.")
    src = SESSION.current_frame
    if gf.monitor_id != src.monitor_id:
        raise ToolError(
            f"frame {frame_id!r} is on monitor {gf.monitor_id} but the current frame is "
            f"monitor {src.monitor_id}; re-observe that monitor before zooming.")
    try:
        r, c = geo.parse_grid_label(label, gf.cols, gf.rows)
    except ValueError as e:
        raise ToolError(str(e))

    mon = SESSION.monitor(gf.monitor_id)
    crop_raw = geo.cell_crop(gf.raw_rect, r, c, gf.cols, gf.rows, bounds=mon.rect)

    # Crop from the cached (lossless, in-RAM) RAW frame — no recapture, no lossy cache.
    ox, oy = src.region.x, src.region.y
    from PIL import Image
    full = Image.fromarray(src.rgb, mode="RGB")
    box = (int(crop_raw.x - ox), int(crop_raw.y - oy),
           int(crop_raw.right - ox), int(crop_raw.bottom - oy))
    crop_img = full.crop(box)

    # Display upscale capped at 3x (400px-floor rejected on sampling grounds, §7).
    cw, ch = crop_img.size
    if min(cw, ch) > 0:
        u = min(geo.MAX_DISPLAY_UPSCALE, max(1.0, 300.0 / min(cw, ch)))
        if u > 1.0:
            crop_img = crop_img.resize((int(cw * u), int(ch * u)), Image.Resampling.LANCZOS)

    annotated = render.draw_grid(crop_img, geo.SUB_GRID, geo.SUB_GRID)
    # Transform DISPLAYED crop px -> RAW using the INTEGER crop box actually shown
    # (not the float crop_raw), so point/view over the zoom maps exactly.
    disp_w, disp_h = crop_img.size
    box_raw = geo.Rect(ox + box[0], oy + box[1], box[2] - box[0], box[3] - box[1])
    zoom_view = geo.ViewTransform(
        scale=box_raw.w / disp_w, origin_x=box_raw.x, origin_y=box_raw.y,
        view_w=disp_w, view_h=disp_h, region=box_raw)
    seq = SESSION.next_seq()
    new_id = cap._make_frame_id(src.dhash, seq)  # bound to same monitor content
    SESSION.register_zoom(new_id, crop_raw, geo.SUB_GRID, geo.SUB_GRID, gf.depth + 1,
                          view=zoom_view)

    r_k = geo.click_error_bound(mon.rect.w / geo.MASTER_COLS, geo.SUB_GRID, gf.depth + 1)
    text = (f"Zoomed into {label} (depth {gf.depth + 1}). NEW frame_id={new_id}: "
            f"7x7 sub-grid, rows A-G cols 1-7. Click precision ~{r_k:.1f}px. "
            f"Use this frame_id for your next click/zoom.")
    return ToolResult(content=[text, MCPImage(data=cap.encode_webp(annotated), format="webp")],
                      structured_content={"frame_id": new_id, "depth": gf.depth + 1})


@mcp.tool
def act(
    action: Annotated[ActionType, "The action to perform."],
    target: Annotated[dict | None,
                      "Target object: {'kind':'element','id':'e..'} | {'kind':'grid','label':'C4','frame_id':..} "
                      "| {'kind':'mark','id':'m3','frame_id':..} | {'kind':'point','view':[x,y]|'raw':[x,y],'frame_id':..}. "
                      "Required for move/hover/click*/drag."] = None,
    to: Annotated[dict | None, "Destination Target for 'drag' (same forms as target)."] = None,
    text: Annotated[str | None, "Text to type (action='type_text'); unicode/emoji supported."] = None,
    combo: Annotated[str | None, "Key or chord for action='key' (e.g. 'ctrl+s','enter','win'); use 'plus' for '+'."] = None,
    key: Annotated[str | None, "Key for key_down/key_up (held keys)."] = None,
    button: Annotated[Literal["left", "right", "middle", "x1", "x2"], "Mouse button."] = "left",
    count: Annotated[int, "Click count."] = 1,
    amount: Annotated[int, "Scroll amount in wheel notches (negative = down)."] = 3,
    ms: Annotated[int, "Milliseconds for action='wait'."] = 500,
    force_synthetic: Annotated[bool, "Reserved (Phase 3, not yet implemented): UIA-pattern "
                               "execution does not exist yet, so all input is currently synthetic "
                               "and this flag is a no-op."] = False,
    confirm_destructive: Annotated[bool, "Set true to approve a destructive action you intend."] = False,
) -> ToolResult:
    """Perform one action. Resolves the target to exact pixels, checks the frame is
    still fresh, applies safety gating, executes, and returns what changed (not a
    full screenshot). Destructive actions need confirm_destructive=true; typing into
    password fields is blocked."""
    _ensure()
    t0 = time.perf_counter()
    seq = SESSION.next_seq()

    # 1) resolve target (if the action needs one)
    needs_target = action in ("move", "hover", "click", "double_click", "right_click",
                              "middle_click", "mouse_down", "mouse_up", "drag")
    rx = ry = None
    element = None
    fid = None
    if needs_target:
        if not target:
            raise ToolError(f"action '{action}' requires a target")
        try:
            rx, ry, element, fid = SESSION.resolve_target(target)
        except (ValueError, TypeError) as e:
            raise ToolError(str(e))
        if element is not None:
            # Re-resolve the element's CURRENT rect by RuntimeId — the stored rect
            # is from the last observe and a localized reflow can move it under the
            # dHash gate's radar (FINDINGS §12; Agent D critical finding). Never
            # click a stale rect.
            fresh = get_worker().refresh_element(element.runtime_id, SESSION.elements_hwnd)
            if fresh is None:
                return ToolResult(
                    content=f"element {element.uid} is no longer present in the foreground "
                            f"window; re-observe before acting.",
                    structured_content={"ok": False, "error": "element_gone"})
            element = fresh
            rx, ry = element.rect.cx, element.rect.cy
            # Element targets are freshness-checked by the re-resolution above and
            # the occlusion gate below, so they intentionally SKIP the coarse dHash
            # staleness gate (which can't see a localized reflow anyway and would
            # only over-abort). fid stays None for elements.
    elif action == "scroll" and target:
        # scroll's target is the optional 'at' point; resolve it if provided.
        try:
            rx, ry, _e, fid = SESSION.resolve_target(target)
        except (ValueError, TypeError) as e:
            raise ToolError(str(e))

    # 2) staleness gate (only when the target references a frame)
    before = None
    if fid is not None:
        ref = SESSION.staleness_ref(fid)
        if ref is None:
            raise ToolError(f"frame_id {fid!r} unknown/expired; re-observe")
        before = _capture(None, seq)
        stale, dist = verify.is_stale(ref, before.dhash)
        if stale:
            SESSION.set_monitor_frame(before)
            return ToolResult(
                content=f"STALE_FRAME: the screen changed since frame {fid} "
                        f"(drift {dist} bits > {verify.STALENESS_TAU}). Re-observe before acting.",
                structured_content={"ok": False, "error": "stale_frame", "drift": dist})

    # 3) safety
    focus_pw = False
    focus_name = ""
    if action in ("type_text", "key", "key_down", "key_up"):
        try:
            finfo = get_worker().focused_info()
            focus_pw = bool(finfo.get("is_password"))
            focus_name = finfo.get("name", "") or ""
        except Exception:
            focus_pw = False
    dest_name = ""
    if action == "drag" and to:
        try:
            _dx, _dy, dest_el, _df = SESSION.resolve_target(to)
            dest_name = dest_el.name if dest_el else ""
        except (ValueError, TypeError):
            dest_name = ""
    dec = safety.classify(
        action, target_name=(element.name if element else ""), dest_name=dest_name,
        target_is_password=(element.is_password if element else False),
        focus_is_password=focus_pw, focus_name=focus_name, window_title=_foreground_title(),
        text=text or "", combo=(combo or key or ""))
    if dec.hard_block:
        SESSION.log({"tool": "act", "seq": seq, "action": action, "blocked": dec.risk})
        return ToolResult(content=f"BLOCKED ({dec.risk}): {dec.reason}",
                          structured_content={"ok": False, "error": "blocked",
                                              "risk": dec.risk, "reason": dec.reason})
    if dec.require_confirm and not confirm_destructive:
        return ToolResult(
            content=f"CONFIRM REQUIRED ({dec.risk}): {dec.reason}. "
                    f"Re-issue with confirm_destructive=true if you intend this.",
            structured_content={"ok": False, "error": "needs_confirmation",
                                "risk": dec.risk, "reason": dec.reason})

    # 4) before-frame (reuse staleness capture if we took one)
    if before is None and action not in ("wait", "done"):
        before = _capture(None, seq)

    # 5) occlusion gate for element clicks. Abort only when the target center sits
    # under a DIFFERENT top-level window than the element's source window (true
    # occlusion). Intra-window runtime_id mismatches (custom-drawn Electron/Chromium
    # chrome) are benign after the fresh re-resolution above, so they only annotate
    # (Agent C proved the hit-test comparison is correct; the mismatch is a phantom).
    note = ""
    if element is not None and action in ("click", "double_click", "right_click", "middle_click"):
        root_at = _root_window_at(rx, ry)
        if SESSION.elements_hwnd and root_at and root_at != SESSION.elements_hwnd:
            return ToolResult(
                content=f"OCCLUDED: target center ({int(rx)},{int(ry)}) is covered by another "
                        f"window; re-observe, or use a grid/point/mark target.",
                structured_content={"ok": False, "error": "occluded"})
        try:
            ht = get_worker().hit_test(rx, ry)
            if ht.get("ok") and element.runtime_id and tuple(ht.get("runtime_id", ())) != element.runtime_id:
                note = f"hit-test resolved to '{ht.get('name')}' within the same window"
        except Exception:
            pass

    # 6) execute (snapshot foreground + window set first, for the change report)
    fg_before = _foreground_hwnd()
    wins_before = _enum_top_windows()
    method = "dry_run" if not inp.is_armed() else "synthetic"
    try:
        _execute(action, rx, ry, target, to, text, combo, key, button, count, amount, ms)
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"action failed: {type(e).__name__}: {e}")

    if action == "done":
        inp.release_all()  # L4: a terminal action releases any held inputs
        return ToolResult(content=f"DONE: {text or 'task complete'}",
                          structured_content={"ok": True, "action": "done", "status": text or "success"})

    # 7) settle + verify
    return _verify_and_result(action, method, seq, t0, note, before, fg_before, wins_before,
                              target_px=[rx, ry] if rx is not None else None)


def _verify_and_result(action, method, seq, t0, note, before, fg_before, wins_before,
                       target_px=None) -> ToolResult:
    """Post-action settle + change narration -> ActionResult. GUARDED: the action
    already fired, so a verification error must NOT surface as action failure (the
    client would retry and double-fire a non-idempotent action). Shared by act()
    and refine()."""
    result = verify.ActionResult(ok=True, seq=seq, action=action, method=method,
                                 latency_ms=0, note=note)
    try:
        time.sleep(_SETTLE.get(action, _SETTLE["default"]) / 1000.0)
        after = _capture(None, SESSION.next_seq())
        cpos = cap.cursor_pos_raw()
        result.cursor = {"x": cpos[0], "y": cpos[1], "shape": cap.cursor_shape()} if cpos else {}
        if before is not None:
            diff = verify.diff_regions(before.rgb, after.rgb)
            result.frame = {"pct_changed": diff["pct_changed"], "regions": diff["regions"],
                            "largest_bbox": diff["largest_bbox"], "summary": diff["summary"]}
        fg_after = _foreground_hwnd()
        wins_after = _enum_top_windows()
        result.foreground = {"changed": fg_before != fg_after, "title": _foreground_title(fg_after)}
        added = [t for h, t in wins_after.items() if h not in wins_before]
        removed = [t for h, t in wins_before.items() if h not in wins_after]
        if added or removed:
            result.windows = {"added": added[:5], "removed": removed[:5]}
        SESSION.set_monitor_frame(after)
    except Exception as e:
        result.note = (note + "; " if note else "") + \
            f"action executed but verification unavailable ({type(e).__name__})"
    result.latency_ms = int((time.perf_counter() - t0) * 1000)
    events = inp.drain_log()   # consume the backend audit log so _LOG cannot grow unbounded
    SESSION.log({"tool": "act", "seq": seq, "action": action, "method": method,
                 "target_px": target_px})
    summary = result.frame.get("summary") or "action executed"
    if result.note:
        summary = f"{summary} ({result.note})"
    sc = result.to_dict()
    if method == "dry_run" and events:
        sc["dry_run_events"] = [f"{tag}:{desc}" for tag, desc in events][-50:]
    return ToolResult(content=summary, structured_content=sc)


def _execute(action, rx, ry, target, to, text, combo, key, button, count, amount, ms) -> None:
    if action in ("move", "hover"):
        inp.move(int(rx), int(ry))
    elif action == "click":
        inp.click(int(rx), int(ry), button=button, count=count)
    elif action == "double_click":
        inp.click(int(rx), int(ry), button="left", count=2)
    elif action == "right_click":
        inp.click(int(rx), int(ry), button="right", count=1)
    elif action == "middle_click":
        inp.click(int(rx), int(ry), button="middle", count=1)
    elif action == "mouse_down":
        inp.mouse_down(int(rx), int(ry), button=button)
    elif action == "mouse_up":
        inp.mouse_up(int(rx), int(ry), button=button)
    elif action == "drag":
        if not to:
            raise ToolError("drag requires a 'to' destination target")
        ex, ey, _el, _f = SESSION.resolve_target(to)
        inp.drag([(int(rx), int(ry)), (int(ex), int(ey))], button=button)
    elif action == "scroll":
        inp.scroll(int(amount), at=(int(rx), int(ry)) if rx is not None else None)
    elif action == "key":
        if not combo:
            raise ToolError("action 'key' requires 'combo'")
        inp.press(combo)
    elif action == "key_down":
        k = key or combo
        if not k:
            raise ToolError("action 'key_down' requires 'key'")
        inp.key_down(k)
    elif action == "key_up":
        k = key or combo
        if not k:
            raise ToolError("action 'key_up' requires 'key'")
        inp.key_up(k)
    elif action == "type_text":
        if text is None:
            raise ToolError("action 'type_text' requires 'text'")
        inp.type_text(text)
    elif action == "wait":
        time.sleep(max(0, ms) / 1000.0)
    elif action == "done":
        pass
    else:
        raise ToolError(f"unknown action {action!r}")


def _saccade_image(st: geo.SaccadeState, frame: cap.Frame) -> bytes:
    """Render the magnified crosshair crop centered on the candidate point."""
    from PIL import Image
    crop_raw = geo.saccade_crop_rect(st.x, st.y, bounds=frame.region)
    ox, oy = frame.region.x, frame.region.y
    box = (int(crop_raw.x - ox), int(crop_raw.y - oy),
           int(crop_raw.right - ox), int(crop_raw.bottom - oy))
    crop = Image.fromarray(frame.rgb, mode="RGB").crop(box)
    m = geo.SACCADE_MAGNIFICATION
    disp = crop.resize((max(1, int(crop.width * m)), max(1, int(crop.height * m))),
                       Image.Resampling.LANCZOS)
    px = (st.x - (ox + box[0])) * m
    py = (st.y - (oy + box[1])) * m
    return cap.encode_webp(render.draw_crosshair(disp, px, py))


@mcp.tool
def refine(
    target: Annotated[dict | None,
                      "START the refine loop: the candidate to aim at (any Target form). "
                      "Omit when continuing with move/confirm."] = None,
    action: Annotated[Literal["click", "double_click", "right_click", "move"],
                      "What to do on confirm."] = "click",
    button: Annotated[Literal["left", "right", "middle"], "Mouse button for click."] = "left",
    move: Annotated[str | None,
                    "CONTINUE: nudge the aim — compass dir N/NE/E/SE/S/SW/W/NW."] = None,
    step: Annotated[Literal["tiny", "small", "medium", "large"],
                    "Nudge size (display px: 2/8/24/64)."] = "small",
    confirm: Annotated[bool, "COMMIT: perform `action` at the refined point."] = False,
    cancel: Annotated[bool, "Abort the refine loop without acting."] = False,
    confirm_destructive: Annotated[bool, "Approve a destructive commit."] = False,
) -> ToolResult:
    """Virtual-crosshair precision aiming (novel algorithm N2). Aim a click without
    OS mutation until you commit: START with a target to get a magnified crosshair
    crop, then MOVE (compass + step) to nudge the crosshair onto the exact pixel —
    it converges (step caps halve on direction reversal) — then CONFIRM to click.
    Use for tiny targets a direct coordinate can't hit reliably."""
    _ensure()
    if cancel:
        SESSION.saccade = None
        return ToolResult(content="refine cancelled", structured_content={"ok": True})

    # START
    if target is not None:
        try:
            rx, ry, _el, _fid = SESSION.resolve_target(target)
        except (ValueError, TypeError) as e:
            raise ToolError(str(e))
        frame = _capture(None, SESSION.next_seq())
        st = geo.SaccadeState(float(rx), float(ry), bounds=frame.region)
        SESSION.saccade = {"state": st, "frame": frame, "action": action, "button": button}
        img = _saccade_image(st, frame)
        return ToolResult(
            content=[f"Aiming at ({int(st.x)},{int(st.y)}). Crosshair crop at "
                     f"{geo.SACCADE_MAGNIFICATION:.0f}x. MOVE it onto the target with "
                     f"refine(move='N'..'NW', step='tiny|small|medium|large'), then "
                     f"refine(confirm=true) to {action}. round {st.rounds}/{geo.SACCADE_MAX_ROUNDS}.",
                     MCPImage(data=img, format="webp")],
            structured_content={"aiming": True, "point": [int(st.x), int(st.y)], "round": st.rounds})

    sac = SESSION.saccade
    if not sac:
        raise ToolError("no active refine loop; call refine(target=...) to start")
    st: geo.SaccadeState = sac["state"]
    frame: cap.Frame = sac["frame"]

    # MOVE
    if move is not None:
        try:
            st.apply_move(move.upper(), step)
        except ValueError as e:
            raise ToolError(str(e))
        img = _saccade_image(st, frame)
        tail = " (max rounds reached — confirm or cancel)" if st.exhausted() else ""
        return ToolResult(
            content=[f"Aim now ({int(st.x)},{int(st.y)}), round {st.rounds}/"
                     f"{geo.SACCADE_MAX_ROUNDS}{tail}.", MCPImage(data=img, format="webp")],
            structured_content={"aiming": True, "point": [int(st.x), int(st.y)], "round": st.rounds})

    # CONFIRM -> commit the action at the refined point
    if confirm:
        t0 = time.perf_counter()
        act_kind, button = sac["action"], sac["button"]
        rx, ry = st.point()
        # freshness: the screen must not have changed while aiming
        fresh = _capture(None, SESSION.next_seq())
        stale, dist = verify.is_stale(frame.dhash, fresh.dhash)
        if stale:
            SESSION.saccade = None
            SESSION.set_monitor_frame(fresh)
            return ToolResult(content=f"STALE_FRAME: screen changed while aiming "
                              f"(drift {dist}); re-observe and refine again.",
                              structured_content={"ok": False, "error": "stale_frame"})
        # safety by whatever is under the refined point
        name = ""
        try:
            name = get_worker().hit_test(rx, ry).get("name", "") or ""
        except Exception:
            pass
        dec = safety.classify(act_kind, target_name=name, window_title=_foreground_title())
        if dec.hard_block:
            SESSION.saccade = None
            return ToolResult(content=f"BLOCKED ({dec.risk}): {dec.reason}",
                              structured_content={"ok": False, "error": "blocked", "risk": dec.risk})
        if dec.require_confirm and not confirm_destructive:
            return ToolResult(content=f"CONFIRM REQUIRED ({dec.risk}): {dec.reason}. Re-issue "
                              f"refine(confirm=true, confirm_destructive=true).",
                              structured_content={"ok": False, "error": "needs_confirmation"})
        method = "dry_run" if not inp.is_armed() else "synthetic"
        fg_before, wins_before = _foreground_hwnd(), _enum_top_windows()
        try:
            _execute(act_kind, rx, ry, None, None, None, None, None, button, 1, 0, 0)
        except Exception as e:
            SESSION.saccade = None
            raise ToolError(f"refine commit failed: {type(e).__name__}: {e}")
        SESSION.saccade = None
        return _verify_and_result(act_kind, method, SESSION.seq, t0,
                                  f"refined aim to ({int(rx)},{int(ry)})", fresh,
                                  fg_before, wins_before, target_px=[rx, ry])

    raise ToolError("refine needs one of: target (start), move (nudge), confirm, or cancel")


@mcp.tool
def read_text(
    scope: Annotated[Literal["window", "focused"], "Read the whole foreground window or the focused element."] = "window",
) -> ToolResult:
    """Read on-screen text via accessibility (no OCR). Returns element names/values
    concatenated — the document text channel for native apps and web pages."""
    _ensure()
    elements = get_worker().snapshot()
    SESSION.put_elements(elements)
    chunks = []
    for e in elements:
        if e.offscreen or e.rect.w <= 1:
            continue
        piece = e.value or e.name
        if piece and e.role in ("Text", "Document", "Edit", "Hyperlink", "Button",
                                "ListItem", "MenuItem", "CheckBox", "RadioButton", "TabItem"):
            chunks.append(piece)
    txt = "\n".join(chunks)
    return ToolResult(content=txt or "(no accessible text found)",
                      structured_content={"chars": len(txt), "elements": len(elements)})


@mcp.tool
def calibrate_start() -> ToolResult:
    """Begin the grounding exam: returns two probe images with server-known targets.
    Answer via `calibrate_submit` so the server can pick your best interaction tier."""
    _ensure()
    vw, vh = 1456, 819
    if SESSION.current_frame is not None:
        vw, vh = SESSION.current_frame.view.view_w, SESSION.current_frame.view.view_h
    direct = gr.generate_direct_probe(vw, vh)
    grid = gr.generate_grid_probe(vw, vh)
    _CALIB["direct"] = direct
    _CALIB["grid"] = grid
    text = ("GROUNDING EXAM. Two images follow.\n"
            "Image 1 (DIRECT): report the (x,y) pixel center of each numbered target 1..N.\n"
            "Image 2 (GRID): report the grid cell (e.g. 'C4') each numbered target falls in.\n"
            "Then call calibrate_submit(direct_points=[[x,y],...], grid_cells=['C4',...]) "
            "with answers in target-id order.")
    return ToolResult(
        content=[text,
                 MCPImage(data=cap.encode_webp(direct.image), format="webp"),
                 MCPImage(data=cap.encode_webp(grid.image), format="webp")],
        structured_content={"direct_targets": len(direct.targets),
                            "grid_targets": len(grid.targets)})


@mcp.tool
def calibrate_submit(
    direct_points: Annotated[list, "List of [x,y] for the DIRECT image, in target-id order."],
    grid_cells: Annotated[list, "List of grid-cell strings for the GRID image, in target-id order."],
) -> ToolResult:
    """Score the grounding exam and select the interaction tier for this client."""
    if "direct" not in _CALIB:
        raise ToolError("call calibrate_start first")
    dscore = gr.score_direct(list(direct_points), _CALIB["direct"].targets)
    gtruth = _CALIB["grid"].targets
    gscore = gr.score_ids(list(grid_cells), gtruth)
    sel = gr.select_tier(dscore, None, gscore)
    tier_map = {"DIRECT": "T2", "SOM": "T1", "GRID_LADDER": "T1"}
    SESSION.tier = tier_map.get(sel["tier"], "T1")
    SESSION.saccade_confirm_below_px = sel.get("saccade_confirm_below_px", 40)
    thresh = SESSION.saccade_confirm_below_px
    guidance = (" Direct pointing is unreliable for this client — aim every click with "
                "refine(...) and confirm before committing."
                if thresh >= 10**9 else
                f" For targets smaller than ~{thresh}px, aim with refine(...) and confirm the click.")
    return ToolResult(
        content=f"Calibrated: {sel['tier']} (tier {SESSION.tier}). {sel.get('reason','')}\n"
                f"direct median error={dscore['median_err']:.1f}px, grid accuracy={gscore['accuracy']:.0%}.{guidance}",
        structured_content={"mode": sel["tier"], "tier": SESSION.tier,
                            "saccade_confirm_below_px": thresh,
                            "direct": dscore, "grid": gscore})


@mcp.tool
def session_control(
    op: Annotated[Literal["status", "reset", "dry_run_on", "dry_run_off", "abort"],
                  "status | reset | dry_run_on | dry_run_off | abort"],
) -> ToolResult:
    """Inspect/control the session: status, reset state, toggle dry-run (simulate
    input without touching the OS), or abort (release held inputs, disarm)."""
    global SESSION
    if op == "status":
        return ToolResult(content=f"tier={SESSION.tier} armed={inp.is_armed()} "
                          f"seq={SESSION.seq} monitors={len(SESSION.monitors)} "
                          f"elements={len(SESSION.elements)} audit={len(SESSION.audit)}",
                          structured_content={"tier": SESSION.tier, "armed": inp.is_armed(),
                                              "seq": SESSION.seq})
    if op == "reset":
        SESSION = Session()
        SESSION.refresh_monitors()
        return ToolResult(content="session reset", structured_content={"ok": True})
    if op == "dry_run_on":
        inp.arm(False)
        return ToolResult(content="dry-run ON (input simulated, not sent)",
                          structured_content={"armed": False})
    if op == "dry_run_off":
        inp.arm(True)
        return ToolResult(content="dry-run OFF (input is LIVE)", structured_content={"armed": True})
    if op == "abort":
        inp.release_all()  # release held modifiers AND mouse buttons
        inp.arm(False)
        return ToolResult(content="aborted: released modifiers+buttons, dry-run re-enabled",
                          structured_content={"ok": True})
    raise ToolError(f"unknown op {op!r}")


def main() -> None:
    """Console entry point: run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
