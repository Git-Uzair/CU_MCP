"""UI Automation perception (hypothesis H1) — the PRIMARY perception channel.

The screen is read as *text with exact clickable rectangles* via Windows UIA, so
even a coordinate-blind text LLM can drive the machine (axiom A2). No vision model
is involved (A1).

Design decisions locked by research (FINDINGS.md):
* All UIA runs on ONE dedicated MTA COM apartment thread with a request queue
  (spike Q2: MTA is Microsoft's documented apartment for UIA clients; verified
  stable + ~17 ms/snapshot). Callers submit closures and block on a Future.
* The fast path is a single `BuildUpdatedCache(TreeScope_Subtree, ControlView)`
  cross-process call with all needed properties cached, then a local walk — 5–20×
  faster than per-node reads, and control view avoids the raw view's 1.7× bloat.
* Interactive predicate (Q3): enabled + on-screen non-zero rect + (whitelisted
  control type OR an actionable pattern). Visibility is confirmed by a center
  hit-test before acting (occlusion + ~23% phantom rects are invisible in the
  tree — FINDINGS §6).
* IDs are RuntimeId-derived (99.7% stable intra-session).
"""
from __future__ import annotations

import concurrent.futures as cf
import ctypes
import ctypes.wintypes
import queue
import threading
from collections import deque
from dataclasses import dataclass, field

from .geometry import Rect

import comtypes
import comtypes.client

# ── UIA control-type id → name (the subset we care about) ───────────────────
_CONTROL_TYPES = {
    50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
    50005: "Hyperlink", 50006: "Image", 50007: "ListItem", 50008: "List",
    50009: "Menu", 50011: "MenuItem", 50012: "ProgressBar", 50013: "RadioButton",
    50015: "Slider", 50016: "Spinner", 50019: "TabItem", 50020: "Text",
    50021: "ToolBar", 50024: "TreeItem", 50026: "Group", 50030: "Document",
    50031: "SplitButton", 50032: "Window", 50033: "Pane", 50000 + 40: "AppBar",
}
# Control types a human would click/type into directly.
_INTERACTIVE_ROLES = {
    "Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem",
    "MenuItem", "RadioButton", "Slider", "Spinner", "SplitButton", "TabItem",
    "TreeItem",
}
_ACTIONABLE_PATTERNS = {"invoke", "toggle", "selectionitem", "expandcollapse"}


@dataclass
class Element:
    uid: str
    runtime_id: tuple
    role: str
    name: str
    rect: Rect                     # RAW physical px
    enabled: bool
    offscreen: bool
    patterns: set = field(default_factory=set)
    value: str = ""
    value_readonly: bool = False
    is_password: bool = False
    depth: int = 0
    hwnd: int = 0

    @property
    def interactive(self) -> bool:
        if not self.enabled or self.offscreen:
            return False
        if self.rect.w <= 1 or self.rect.h <= 1:
            return False
        # Whitelisted control types are always candidates (icon buttons may be
        # unnamed but are still real leaf targets the vision layer can mark).
        if self.role in _INTERACTIVE_ROLES:
            return True
        # Pattern-only elements (Group/Pane/Custom exposing Invoke etc.) are kept
        # only when NAMED — unnamed invokable containers are Electron/Chromium
        # noise that blows up the text channel without giving the LLM a referent.
        named = bool(self.name.strip())
        if named and (self.patterns & _ACTIONABLE_PATTERNS):
            return True
        if named and "value" in self.patterns and not self.value_readonly:
            return True
        return False


@dataclass
class Window:
    hwnd: int
    title: str
    role: str
    rect: Rect
    z: int  # 0 = topmost


# ── The worker thread ────────────────────────────────────────────────────────
class UiaWorker:
    """Owns the COM apartment and the IUIAutomation object; serializes all calls."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="uia-worker", daemon=True)
        self._uia = None
        self._mod = None
        self._cache = None
        self.init_error: str | None = None
        self.last_snapshot_truncated: bool = False
        self._wedged: bool = False   # set if a call times out; get_worker() recycles
        self._thread.start()
        self._ready.wait(10)

    # -- public API (thread-safe; block on the worker) --
    def submit(self, fn, *args, timeout: float = 15.0):
        fut: cf.Future = cf.Future()
        self._q.put((fut, fn, args))
        try:
            return fut.result(timeout=timeout)
        except cf.TimeoutError:
            # The abandoned task keeps holding the single worker thread; mark the
            # worker wedged so get_worker() replaces it instead of every future
            # call queuing behind the stuck one.
            self._wedged = True
            raise

    def list_windows(self, timeout: float = 15.0) -> list[Window]:
        return self.submit(self._list_windows, timeout=timeout)

    def snapshot(self, hwnd: int | None = None, max_elements: int = 1200,
                 timeout: float = 20.0) -> list[Element]:
        return self.submit(self._snapshot, hwnd, max_elements, timeout=timeout)

    def hit_test(self, x: float, y: float, timeout: float = 10.0) -> dict:
        return self.submit(self._hit_test, x, y, timeout=timeout)

    def focused_info(self, timeout: float = 10.0) -> dict:
        return self.submit(self._focused_info, timeout=timeout)

    def refresh_element(self, runtime_id, hwnd: int | None = None,
                        timeout: float = 15.0):
        return self.submit(self._refresh_element, tuple(runtime_id), hwnd, timeout=timeout)

    def stop(self):
        self._q.put(None)

    # -- runs ON the worker thread --
    def _run(self):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            self._mod = comtypes.client.GetModule("UIAutomationCore.dll")
            self._uia = comtypes.client.CreateObject(
                self._mod.CUIAutomation, interface=self._mod.IUIAutomation)
            self._cache = self._build_cache_request()
        except Exception as e:  # pragma: no cover
            self.init_error = f"{type(e).__name__}: {e}"
        finally:
            self._ready.set()
        while True:
            item = self._q.get()
            if item is None:
                break
            fut, fn, args = item
            try:
                fut.set_result(fn(*args))
            except Exception as e:
                fut.set_exception(e)
        try:
            comtypes.CoUninitialize()
        except Exception:
            pass

    def _build_cache_request(self):
        m = self._mod
        cr = self._uia.CreateCacheRequest()
        for pid in (
            m.UIA_NamePropertyId, m.UIA_ControlTypePropertyId,
            m.UIA_BoundingRectanglePropertyId, m.UIA_IsOffscreenPropertyId,
            m.UIA_IsEnabledPropertyId, m.UIA_RuntimeIdPropertyId,
            m.UIA_IsInvokePatternAvailablePropertyId,
            m.UIA_IsTogglePatternAvailablePropertyId,
            m.UIA_IsValuePatternAvailablePropertyId,
            m.UIA_IsSelectionItemPatternAvailablePropertyId,
            m.UIA_IsExpandCollapsePatternAvailablePropertyId,
            m.UIA_IsScrollPatternAvailablePropertyId,
            m.UIA_IsTextPatternAvailablePropertyId,
            m.UIA_ValueValuePropertyId, m.UIA_ValueIsReadOnlyPropertyId,
            m.UIA_IsPasswordPropertyId, m.UIA_NativeWindowHandlePropertyId,
        ):
            cr.AddProperty(pid)
        cr.TreeScope = m.TreeScope_Subtree
        cr.TreeFilter = self._uia.ControlViewCondition
        return cr

    def _rect_of(self, el) -> Rect:
        try:
            r = el.CachedBoundingRectangle  # tagRECT: left/top/right/bottom
            return Rect(float(r.left), float(r.top),
                        float(r.right - r.left), float(r.bottom - r.top))
        except Exception:
            v = el.GetCachedPropertyValue(self._mod.UIA_BoundingRectanglePropertyId)
            if v and len(v) == 4:  # [left, top, width, height]
                return Rect(float(v[0]), float(v[1]), float(v[2]), float(v[3]))
            return Rect(0, 0, 0, 0)

    def _patterns_of(self, el) -> set:
        m = self._mod
        pats = set()
        checks = {
            "invoke": m.UIA_IsInvokePatternAvailablePropertyId,
            "toggle": m.UIA_IsTogglePatternAvailablePropertyId,
            "value": m.UIA_IsValuePatternAvailablePropertyId,
            "selectionitem": m.UIA_IsSelectionItemPatternAvailablePropertyId,
            "expandcollapse": m.UIA_IsExpandCollapsePatternAvailablePropertyId,
            "scroll": m.UIA_IsScrollPatternAvailablePropertyId,
            "text": m.UIA_IsTextPatternAvailablePropertyId,
        }
        for name, pid in checks.items():
            try:
                if el.GetCachedPropertyValue(pid):
                    pats.add(name)
            except Exception:
                pass
        return pats

    def _element_of(self, el, depth: int) -> Element:
        m = self._mod
        gv = el.GetCachedPropertyValue
        try:
            ct = int(gv(m.UIA_ControlTypePropertyId))
        except Exception:
            ct = 0
        role = _CONTROL_TYPES.get(ct, f"Ctrl{ct}")
        try:
            name = (gv(m.UIA_NamePropertyId) or "")[:80]
        except Exception:
            name = ""
        rid = ()
        try:
            rid = tuple(gv(m.UIA_RuntimeIdPropertyId) or ())
        except Exception:
            pass
        pats = self._patterns_of(el)
        value, ro = "", False
        if "value" in pats:
            try:
                value = (gv(m.UIA_ValueValuePropertyId) or "")[:120]
                ro = bool(gv(m.UIA_ValueIsReadOnlyPropertyId))
            except Exception:
                pass
        return Element(
            uid=f"e{abs(hash(rid)) % (10**8):08d}" if rid else f"e_{depth}_{ct}",
            runtime_id=rid, role=role, name=name, rect=self._rect_of(el),
            enabled=bool(_safe(gv, m.UIA_IsEnabledPropertyId, True)),
            offscreen=bool(_safe(gv, m.UIA_IsOffscreenPropertyId, False)),
            patterns=pats, value=value, value_readonly=ro,
            is_password=bool(_safe(gv, m.UIA_IsPasswordPropertyId, False)),
            depth=depth, hwnd=int(_safe(gv, m.UIA_NativeWindowHandlePropertyId, 0) or 0),
        )

    def _snapshot(self, hwnd, max_elements) -> list[Element]:
        self.last_snapshot_truncated = False   # reset first: an early/empty/failed return must not leave a stale flag
        if self._uia is None:
            raise RuntimeError(f"UIA not initialized: {self.init_error}")
        if not hwnd:
            hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            # No foreground window (e.g. desktop focused). Do NOT cache the whole
            # desktop subtree (huge/slow) — return empty; callers get the window
            # list separately via list_windows().
            return []
        try:
            root = self._uia.ElementFromHandle(ctypes.c_void_p(hwnd))
            cached = root.BuildUpdatedCache(self._cache)
        except Exception as e:
            raise RuntimeError(f"snapshot failed for hwnd {hwnd}: {e}")
        # Breadth-first so a cap truncates the DEEPEST leaves uniformly rather than
        # dropping whole late top-level subtrees (a right-hand panel, a late dialog).
        out: list[Element] = []
        dq = deque([(cached, 0)])
        while dq:
            if len(out) >= max_elements:
                self.last_snapshot_truncated = True
                break
            el, depth = dq.popleft()
            out.append(self._element_of(el, depth))
            try:
                kids = el.GetCachedChildren()
            except Exception:
                kids = None
            if kids:
                for i in range(kids.Length):
                    dq.append((kids.GetElement(i), depth + 1))
        return out

    def _list_windows(self) -> list[Window]:
        if self._uia is None:
            raise RuntimeError(f"UIA not initialized: {self.init_error}")
        m = self._mod
        cr = self._uia.CreateCacheRequest()
        for pid in (m.UIA_NamePropertyId, m.UIA_ControlTypePropertyId,
                    m.UIA_BoundingRectanglePropertyId,
                    m.UIA_NativeWindowHandlePropertyId):
            cr.AddProperty(pid)
        cr.TreeScope = m.TreeScope_Children
        cr.TreeFilter = self._uia.ControlViewCondition
        root = self._uia.GetRootElement().BuildUpdatedCache(cr)
        kids = root.GetCachedChildren()
        wins: list[Window] = []
        if kids:
            for i in range(kids.Length):
                el = kids.GetElement(i)
                gv = el.GetCachedPropertyValue
                ct = int(_safe(gv, m.UIA_ControlTypePropertyId, 0))
                wins.append(Window(
                    hwnd=int(_safe(gv, m.UIA_NativeWindowHandlePropertyId, 0) or 0),
                    title=(_safe(gv, m.UIA_NamePropertyId, "") or "")[:80],
                    role=_CONTROL_TYPES.get(ct, f"Ctrl{ct}"),
                    rect=self._rect_of(el), z=i))
        return wins

    def _hit_test(self, x, y) -> dict:
        """Topmost element at RAW point (x,y). For the pre-click visibility guard."""
        if self._uia is None:
            raise RuntimeError(f"UIA not initialized: {self.init_error}")
        m = self._mod
        try:
            pt = ctypes.wintypes.POINT(int(x), int(y))
            el = self._uia.ElementFromPoint(pt)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        try:
            rid = tuple(el.GetRuntimeId() or ())
        except Exception:
            rid = ()
        try:
            ct = int(el.CurrentControlType)
            name = (el.CurrentName or "")[:80]
        except Exception:
            ct, name = 0, ""
        return {"ok": True, "runtime_id": rid,
                "role": _CONTROL_TYPES.get(ct, f"Ctrl{ct}"), "name": name}

    def _focused_info(self) -> dict:
        """The focused element's password flag + identity (for the credential gate)."""
        if self._uia is None:
            return {}
        m = self._mod
        try:
            el = self._uia.GetFocusedElement()
        except Exception:
            return {}

        def cur(pid, default=None):
            try:
                v = el.GetCurrentPropertyValue(pid)
                return default if v is None else v
            except Exception:
                return default

        ct = int(cur(m.UIA_ControlTypePropertyId, 0) or 0)
        return {"is_password": bool(cur(m.UIA_IsPasswordPropertyId, False)),
                "name": (cur(m.UIA_NamePropertyId, "") or "")[:80],
                "role": _CONTROL_TYPES.get(ct, f"Ctrl{ct}")}

    def _refresh_element(self, runtime_id, hwnd):
        """Re-snapshot the (foreground) window and return the element with this
        RuntimeId with a FRESH rect — so we never click a stale, moved rect."""
        for el in self._snapshot(hwnd, 2000):
            if el.runtime_id == runtime_id:
                return el
        return None


def _safe(gv, pid, default):
    try:
        v = gv(pid)
        return default if v is None else v
    except Exception:
        return default


# ── Serialization (S3 text channel) ──────────────────────────────────────────
def serialize_elements(elements: list[Element], interactive_only: bool = True,
                       include_offscreen: bool = False) -> str:
    """Compact one-line-per-element text (FINDINGS §5). 235–2061 tok on real windows."""
    lines: list[str] = []
    seen: set = set()
    for el in elements:
        if interactive_only and not el.interactive:
            continue
        if not include_offscreen and el.offscreen:
            continue
        if el.rect.w <= 1 or el.rect.h <= 1:
            continue
        key = (el.role, el.name, round(el.rect.x), round(el.rect.y),
               round(el.rect.w), round(el.rect.h))
        if key in seen:
            continue
        seen.add(key)
        flags = []
        if not el.enabled:
            flags.append("disabled")
        if el.is_password:
            flags.append("password")
        pats = ",".join(sorted(el.patterns)) if el.patterns else "-"
        val = f" ='{el.value}'" if el.value else ""
        name = el.name.replace("\n", " ") if el.name else ""
        lines.append(
            f"[{el.uid}] {el.role} '{name}' "
            f"({int(el.rect.x)},{int(el.rect.y)},{int(el.rect.w)},{int(el.rect.h)}) "
            f"{pats}{(' ' + ' '.join(flags)) if flags else ''}{val}")
    return "\n".join(lines)


# ── Singleton ────────────────────────────────────────────────────────────────
_WORKER: UiaWorker | None = None
_WORKER_LOCK = threading.Lock()


def get_worker() -> UiaWorker:
    global _WORKER
    with _WORKER_LOCK:
        # Recycle a wedged (timed-out) or dead worker; the old daemon thread is
        # abandoned rather than blocking all future perception.
        if _WORKER is None or _WORKER._wedged or not _WORKER._thread.is_alive():
            _WORKER = UiaWorker()
        return _WORKER


# ── Self-test (read-only) ────────────────────────────────────────────────────
def _selftest() -> None:
    import time
    import ctypes.wintypes  # noqa
    w = get_worker()
    if w.init_error:
        print("INIT ERROR:", w.init_error)
        return
    t = time.perf_counter()
    wins = w.list_windows()
    print(f"windows: {len(wins)} in {(time.perf_counter()-t)*1000:.1f} ms")
    for win in wins[:6]:
        print(f"  z{win.z} hwnd={win.hwnd} {win.role} '{win.title}' "
              f"({win.rect.x:.0f},{win.rect.y:.0f},{win.rect.w:.0f},{win.rect.h:.0f})")
    t = time.perf_counter()
    els = w.snapshot()
    dt = (time.perf_counter() - t) * 1000
    inter = [e for e in els if e.interactive]
    print(f"foreground snapshot: {len(els)} nodes, {len(inter)} interactive in {dt:.1f} ms")
    txt = serialize_elements(els)
    print(f"serialized: {len(txt.splitlines())} lines, {len(txt)} chars, ~{len(txt)//4} tokens")
    print("--- sample (first 12 interactive lines) ---")
    print("\n".join(txt.splitlines()[:12]))
    if inter:
        e = inter[0]
        ht = w.hit_test(e.rect.cx, e.rect.cy)
        vis = ht.get("ok") and tuple(ht.get("runtime_id", ())) == e.runtime_id
        print(f"hit-test on '{e.name}': visible={vis} (hit '{ht.get('name')}')")


if __name__ == "__main__":
    _selftest()
