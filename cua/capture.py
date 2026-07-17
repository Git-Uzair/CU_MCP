"""Screen capture, monitor geometry, cursor overlay, and frame fingerprinting.

Fixes the POC capture defects (FINDINGS L7/L10/L13/L14):
* multi-monitor via mss with a `monitor` selector; coords in signed virtual-screen
  physical px (the canonical space);
* correct BGRA→RGB channel order (Agent 5 caught this as an unpinned hazard);
* lossless raw cache (WEBP q100 was proven lossy — 84% of pixels changed);
* a synthetic cursor drawn onto the *shipped* image only, never into the buffer
  that gets hashed (Agent 5 caught the overlay-vs-hash ordering bug);
* content-addressed `frame_id` via a 16×16 dHash (staleness by content, not clock).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import time
from dataclasses import dataclass, field
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw

from .geometry import Rect, ViewTransform, compute_view_transform

try:
    import mss as _mss
    # `mss.mss()` factory is deprecated in favor of the platform class; resolve the
    # non-deprecated constructor once so the server never emits warnings.
    _MSS = getattr(_mss, "MSS", None) or _mss.mss
except Exception:  # pragma: no cover
    _mss = None
    _MSS = None


# ── Monitors ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Monitor:
    id: int              # 1-based, matches mss.monitors index
    rect: Rect           # RAW virtual-screen physical px (signed origin)
    is_primary: bool
    scale: float = 1.0   # DPI scale factor (1.0 = 100%); best-effort


def _monitor_scale(rect: Rect) -> float:
    """Effective DPI scale of the monitor containing rect's top-left (best-effort)."""
    try:
        MONITOR_DEFAULTTONEAREST = 2
        pt = ctypes.wintypes.POINT(int(rect.x) + 1, int(rect.y) + 1)
        hmon = ctypes.windll.user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        dpix = ctypes.c_uint()
        dpiy = ctypes.c_uint()
        # MDT_EFFECTIVE_DPI = 0
        if ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpix), ctypes.byref(dpiy)) == 0:
            return dpix.value / 96.0
    except Exception:
        pass
    return 1.0


def enumerate_monitors() -> list[Monitor]:
    """All monitors in RAW virtual-screen coords. Index 1 is primary-ish per mss."""
    if _mss is None:
        raise RuntimeError("mss is not installed")
    out: list[Monitor] = []
    with _MSS() as sct:
        # sct.monitors[0] is the virtual union; [1:] are physical monitors.
        for idx, m in enumerate(sct.monitors[1:], start=1):
            rect = Rect(float(m["left"]), float(m["top"]), float(m["width"]), float(m["height"]))
            is_primary = (m["left"] == 0 and m["top"] == 0)
            out.append(Monitor(id=idx, rect=rect, is_primary=is_primary, scale=_monitor_scale(rect)))
    return out


def virtual_rect() -> Rect:
    """The bounding rect of all monitors (mss.monitors[0])."""
    if _mss is None:
        raise RuntimeError("mss is not installed")
    with _MSS() as sct:
        m = sct.monitors[0]
    return Rect(float(m["left"]), float(m["top"]), float(m["width"]), float(m["height"]))


# ── Frame ─────────────────────────────────────────────────────────────────
@dataclass
class Frame:
    """One capture. `rgb` is RAW-resolution over `region`; `view` downscales it."""
    rgb: np.ndarray            # HxWx3 uint8 RGB (RAW resolution of `region`)
    region: Rect               # RAW rect this frame covers
    view: ViewTransform        # RAW ↔ VIEW map for this region
    monitor_id: int
    dhash: bytes               # 16×16 dHash of the pre-annotation frame (32 bytes)
    captured_at: float = field(default_factory=time.time)
    frame_id: str = ""

    def view_image(self) -> Image.Image:
        """Downscaled VIEW image (RGB PIL), no annotations.

        Uses BOX (area-averaging), the PIL equivalent of cv2.INTER_AREA that the
        CV mark study validated on — LANCZOS adds ringing that shifts Canny edges.
        """
        img = Image.fromarray(self.rgb, mode="RGB")
        if self.view.scale != 1.0:
            img = img.resize((self.view.view_w, self.view.view_h), Image.Resampling.BOX)
        return img


# ── Capture ─────────────────────────────────────────────────────────────────
def _grab_rgb(region: Rect) -> np.ndarray:
    """Grab a RAW region via mss → contiguous HxWx3 uint8 RGB (correct channels)."""
    if _mss is None:
        raise RuntimeError("mss is not installed")
    spec = {"left": int(region.x), "top": int(region.y),
            "width": int(region.w), "height": int(region.h)}
    with _MSS() as sct:
        shot = sct.grab(spec)
    # shot.raw is BGRA; take BGR then reverse to RGB. .copy() → contiguous/writable.
    bgra = np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)
    return np.ascontiguousarray(bgra[:, :, [2, 1, 0]])


def compute_dhash(rgb: np.ndarray, mask_rects: list[Rect] | None = None,
                  hash_size: int = 16) -> bytes:
    """16×16 dHash (256 bits) of a frame. Masked rects are flattened so their
    churn (clock, video) doesn't trip the staleness gate. Returns 32 bytes.

    8×8 was rejected on evidence (0/64 bits changed on a live desktop over 2s);
    16×16 saw the drift and small dialogs (FINDINGS §7).
    """
    img = Image.fromarray(rgb, mode="RGB").convert("L")
    if mask_rects:
        draw = ImageDraw.Draw(img)
        for r in mask_rects:
            # mask_rects are in frame-pixel coords (same origin as rgb)
            draw.rectangle([int(r.x), int(r.y), int(r.right), int(r.bottom)], fill=0)
    small = img.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    a = np.asarray(small, dtype=np.int16)
    diff = a[:, 1:] > a[:, :-1]           # 16×16 boolean
    bits = np.packbits(diff.flatten())     # 256 bits → 32 bytes
    return bits.tobytes()


def hamming(a: bytes, b: bytes) -> int:
    """Hamming distance between two equal-length dHashes."""
    if len(a) != len(b):
        raise ValueError("dhash length mismatch")
    x = np.frombuffer(a, dtype=np.uint8)
    y = np.frombuffer(b, dtype=np.uint8)
    return int(np.unpackbits(x ^ y).sum())


def _make_frame_id(dhash: bytes, seq: int) -> str:
    return f"{seq:04x}-{dhash[:4].hex()}"


def capture(region: Rect, monitor_id: int, seq: int = 0,
            mask_rects: list[Rect] | None = None, max_edge: int = 1456) -> Frame:
    """Capture a RAW region into a Frame with a content-addressed frame_id."""
    rgb = _grab_rgb(region)
    dh = compute_dhash(rgb, mask_rects=mask_rects)
    vt = compute_view_transform(region, max_edge=max_edge)
    return Frame(rgb=rgb, region=region, view=vt, monitor_id=monitor_id,
                 dhash=dh, frame_id=_make_frame_id(dh, seq))


def _taskbar_masks(mon: Monitor) -> list[Rect] | None:
    """Frame-local strips = (monitor rect) minus (work area), for the PRIMARY
    monitor only. Masks the taskbar wherever it sits (any edge) and nothing when
    auto-hidden — so the staleness hash ignores the ticking clock without blinding
    a secondary monitor's bottom 48px."""
    if not mon.is_primary:
        return None
    try:
        rc = ctypes.wintypes.RECT()
        SPI_GETWORKAREA = 0x0030
        if not ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rc), 0):
            return None
    except Exception:
        return None
    # work area in screen coords -> frame-local (subtract monitor origin)
    wx, wy = rc.left - mon.rect.x, rc.top - mon.rect.y
    ww, wh = rc.right - rc.left, rc.bottom - rc.top
    W, H = mon.rect.w, mon.rect.h
    strips: list[Rect] = []
    if wy > 0:
        strips.append(Rect(0, 0, W, wy))                       # top taskbar
    if wy + wh < H:
        strips.append(Rect(0, wy + wh, W, H - (wy + wh)))      # bottom taskbar
    if wx > 0:
        strips.append(Rect(0, 0, wx, H))                       # left taskbar
    if wx + ww < W:
        strips.append(Rect(wx + ww, 0, W - (wx + ww), H))      # right taskbar
    return strips or None


def capture_monitor(mon: Monitor, seq: int = 0, mask_taskbar: bool = True,
                    max_edge: int = 1456) -> Frame:
    """Capture a whole monitor. Optionally mask the taskbar from the staleness hash
    (its clock ticks every second)."""
    masks = _taskbar_masks(mon) if mask_taskbar else None
    return capture(mon.rect, monitor_id=mon.id, seq=seq, mask_rects=masks, max_edge=max_edge)


# ── Cursor overlay (shipped image only) ──────────────────────────────────────
def cursor_pos_raw() -> tuple[int, int] | None:
    try:
        pt = ctypes.wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (pt.x, pt.y)
    except Exception:
        pass
    return None


_CURSOR_SHAPES = {}


def cursor_shape() -> str:
    """Best-effort cursor shape → clickability oracle (arrow/ibeam/hand/wait)."""
    try:
        class CURSORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("flags", ctypes.c_uint),
                        ("hCursor", ctypes.c_void_p),
                        ("ptScreenPos", ctypes.wintypes.POINT)]
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if not ctypes.windll.user32.GetCursorInfo(ctypes.byref(ci)):
            return "unknown"
        if ci.flags == 0:
            return "hidden"
        if not _CURSOR_SHAPES:
            for name, idc in {"arrow": 32512, "ibeam": 32513, "wait": 32514,
                              "hand": 32649, "sizeall": 32646}.items():
                h = ctypes.windll.user32.LoadCursorW(None, idc)
                _CURSOR_SHAPES[h] = name
        return _CURSOR_SHAPES.get(ci.hCursor, "other")
    except Exception:
        return "unknown"


def draw_cursor(view_img: Image.Image, frame: Frame,
                pos_raw: tuple[int, int] | None = None) -> Image.Image:
    """Draw a synthetic arrow at the true cursor position on a VIEW image (copy)."""
    pos = pos_raw or cursor_pos_raw()
    if pos is None:
        return view_img
    vx, vy = frame.view.raw_to_view(pos[0], pos[1])
    if not (0 <= vx < frame.view.view_w and 0 <= vy < frame.view.view_h):
        return view_img
    out = view_img.copy()
    d = ImageDraw.Draw(out)
    # classic arrow polygon anchored at the hotspot
    pts = [(vx, vy), (vx, vy + 16), (vx + 4, vy + 12), (vx + 7, vy + 18),
           (vx + 9, vy + 17), (vx + 6, vy + 11), (vx + 11, vy + 11)]
    d.polygon(pts, fill=(255, 255, 255), outline=(0, 0, 0))
    return out


# ── Encoding ─────────────────────────────────────────────────────────────
def encode_webp(img: Image.Image, quality: int = 80, lossless: bool = False) -> bytes:
    buf = BytesIO()
    if lossless:
        img.save(buf, format="WEBP", lossless=True)
    else:
        img.save(buf, format="WEBP", quality=quality)
    return buf.getvalue()


# ── Self-test (read-only; no input injection) ────────────────────────────────
def _selftest() -> None:
    import os
    mons = enumerate_monitors()
    print("monitors:", [(m.id, m.rect.__dict__, m.is_primary, round(m.scale, 2)) for m in mons])
    print("virtual:", virtual_rect().__dict__)
    prim = next((m for m in mons if m.is_primary), mons[0])

    t = time.perf_counter()
    fr = capture_monitor(prim, seq=1)
    dt = (time.perf_counter() - t) * 1000
    print(f"capture {fr.rgb.shape} region={fr.region.w:.0f}x{fr.region.h:.0f} "
          f"view={fr.view.view_w}x{fr.view.view_h} scale={fr.view.scale:.3f} "
          f"frame_id={fr.frame_id} in {dt:.1f} ms")
    print("cursor:", cursor_pos_raw(), cursor_shape())

    # staleness self-consistency: same static content → hamming 0
    fr2 = capture_monitor(prim, seq=2)
    print("hamming(fr,fr2) idle:", hamming(fr.dhash, fr2.dhash))

    out_dir = os.path.join(os.environ.get("TEMP", "."), "cua_selftest")
    os.makedirs(out_dir, exist_ok=True)
    view = fr.view_image()
    with open(os.path.join(out_dir, "view.webp"), "wb") as f:
        f.write(encode_webp(view))
    shipped = draw_cursor(view, fr)
    with open(os.path.join(out_dir, "view_cursor.webp"), "wb") as f:
        f.write(encode_webp(shipped))
    print("saved samples to", out_dir)


if __name__ == "__main__":
    _selftest()
