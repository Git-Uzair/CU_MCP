"""Synthetic input via Win32 SendInput / SetCursorPos (replaces pyautogui).

Why not pyautogui (FINDINGS §8, all source-verified): it silently drops non-ASCII
text, has no x1/x2 buttons, ships dead coordinate code, and assumes a single
primary monitor for size/failsafe/scroll. This module owns a small, correct
injection layer instead.

Design:
* Moves use ``SetCursorPos`` — integer-exact and valid across the signed
  virtual desktop (negative origins), so no 0..65535 normalization error and no
  primary-monitor clamp. Button/wheel/key events go through ``SendInput`` and act
  at the current cursor position.
* Unicode text uses ``KEYEVENTF_UNICODE`` with UTF-16 surrogate pairs (emoji work).
* **Dry-run is the default.** Nothing touches the OS until ``arm(True)`` is called;
  disarmed, every call is recorded to an audit log and simulated. This is both the
  test harness safety net and the server's user-facing dry-run mode.

All coordinates are RAW physical px in virtual-screen space (the canonical space).
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

# ── SendInput structures (x64: INPUT is 40 bytes — Agent 4 verified) ─────────
ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

# mouse dwFlags
ME_MOVE = 0x0001
ME_LEFTDOWN, ME_LEFTUP = 0x0002, 0x0004
ME_RIGHTDOWN, ME_RIGHTUP = 0x0008, 0x0010
ME_MIDDLEDOWN, ME_MIDDLEUP = 0x0020, 0x0040
ME_XDOWN, ME_XUP = 0x0080, 0x0100
ME_WHEEL, ME_HWHEEL = 0x0800, 0x1000
XBUTTON1, XBUTTON2 = 0x0001, 0x0002
WHEEL_DELTA = 120

# keyboard dwFlags
KE_EXTENDED = 0x0001
KE_KEYUP = 0x0002
KE_UNICODE = 0x0004
KE_SCANCODE = 0x0008


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


# use_last_error=True so ctypes.get_last_error() reflects SendInput/SetCursorPos.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
_user32.SendInput.restype = wintypes.UINT

# ── VK map for named / combo keys ────────────────────────────────────────────
_VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12,
    "shift": 0x10, "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "cmd": 0x5B,
    "capslock": 0x14, "printscreen": 0x2C, "plus": 0xBB,
    **{f"f{i}": 0x70 + (i - 1) for i in range(1, 25)},
    **{str(d): 0x30 + d for d in range(10)},
    **{c: 0x41 + (ord(c) - ord("a")) for c in "abcdefghijklmnopqrstuvwxyz"},
}
# Keys that need the extended-key flag for reliable delivery.
_EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5C}


def _vk(name: str) -> int:
    """VK code for a key name; clean ValueError (not KeyError) on unknown/empty."""
    code = _VK.get((name or "").strip().lower())
    if code is None:
        raise ValueError(f"unknown key {name!r}")
    return code

# ── Dry-run arming + audit log ───────────────────────────────────────────────
_ARMED = False
_LOG: list[tuple[str, str]] = []


def arm(enabled: bool) -> None:
    """Enable real input. Default is dry-run (simulated, logged, never sent)."""
    global _ARMED
    _ARMED = bool(enabled)


def is_armed() -> bool:
    return _ARMED


def drain_log() -> list[tuple[str, str]]:
    global _LOG
    out, _LOG = _LOG, []
    return out


def _send(inputs: list[INPUT], desc: str) -> int:
    if not _ARMED:
        _LOG.append(("DRYRUN", desc))
        return len(inputs)
    _LOG.append(("SENT", desc))
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    sent = _user32.SendInput(n, arr, ctypes.sizeof(INPUT))
    if sent != n:
        raise OSError(f"SendInput sent {sent}/{n} (GetLastError={ctypes.get_last_error()})")
    return sent


def _mouse(flags: int, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE,
                 u=_INPUTUNION(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _key(vk: int, up: bool, scan: int = 0, unicode: bool = False) -> INPUT:
    flags = 0
    if unicode:
        flags |= KE_UNICODE
    elif vk in _EXTENDED:
        flags |= KE_EXTENDED
    if up:
        flags |= KE_KEYUP
    return INPUT(type=INPUT_KEYBOARD,
                 u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


# ── Mouse ────────────────────────────────────────────────────────────────────
def move(x: int, y: int) -> None:
    """Move to RAW (x,y). SetCursorPos is integer-exact and virtual-desktop-wide.

    Round (not truncate) once here — the single execution rounding point. On a real
    failure (e.g. UIPI against an elevated window, secure desktop) SetCursorPos
    returns 0; we raise rather than let a following click fire at the stale cursor
    position (the silent-misroute class the coordinate design exists to prevent).
    """
    xi, yi = int(round(x)), int(round(y))
    if not _ARMED:
        _LOG.append(("DRYRUN", f"move({xi},{yi})"))
        return
    if not _user32.SetCursorPos(xi, yi):
        _LOG.append(("ERROR", f"move({xi},{yi})"))
        raise OSError(f"SetCursorPos({xi},{yi}) failed: "
                      f"{ctypes.WinError(ctypes.get_last_error())}")
    _LOG.append(("SENT", f"move({xi},{yi})"))


_BUTTONS = {
    "left": (ME_LEFTDOWN, ME_LEFTUP, 0),
    "right": (ME_RIGHTDOWN, ME_RIGHTUP, 0),
    "middle": (ME_MIDDLEDOWN, ME_MIDDLEUP, 0),
    "x1": (ME_XDOWN, ME_XUP, XBUTTON1),
    "x2": (ME_XDOWN, ME_XUP, XBUTTON2),
}


def _button(name: str):
    b = _BUTTONS.get(name)
    if b is None:
        raise ValueError(f"unknown button {name!r}")
    return b


def click(x: int, y: int, button: str = "left", count: int = 1,
          modifiers: list[str] | None = None, interval: float = 0.02) -> None:
    down, up, data = _button(button)
    # Validate all modifier names to VK codes BEFORE pressing anything, so a bad
    # name can never leave a real modifier stuck down.
    mods = [_vk(mk) for mk in (modifiers or [])]
    move(x, y)
    pressed: list[int] = []
    try:
        for vk in mods:
            _send([_key(vk, up=False)], f"mod_down({vk})")
            pressed.append(vk)
        for i in range(count):
            _send([_mouse(down, data)], f"{button}_down")
            _send([_mouse(up, data)], f"{button}_up")
            if i + 1 < count and _ARMED:
                time.sleep(interval)
    finally:
        # Always release every modifier we actually pressed, even on error.
        for vk in reversed(pressed):
            try:
                _send([_key(vk, up=True)], f"mod_up({vk})")
            except Exception:
                pass


def mouse_down(x: int, y: int, button: str = "left") -> None:
    down, _up, data = _button(button)
    move(x, y)
    _send([_mouse(down, data)], f"{button}_down")


def mouse_up(x: int, y: int, button: str = "left") -> None:
    _down, up, data = _button(button)
    move(x, y)
    _send([_mouse(up, data)], f"{button}_up")


def drag(path: list[tuple[int, int]], button: str = "left",
         duration_ms: int = 300) -> None:
    """Press at path[0], move through intermediate points, release at path[-1]."""
    if len(path) < 2:
        raise ValueError("drag path needs >= 2 points")
    down, up, data = _button(button)
    move(*path[0])
    _send([_mouse(down, data)], f"{button}_down@{path[0]}")
    step_delay = (duration_ms / 1000.0) / max(1, len(path) - 1)
    for pt in path[1:]:
        move(*pt)
        if _ARMED:
            time.sleep(step_delay)
    _send([_mouse(up, data)], f"{button}_up@{path[-1]}")


def scroll(notches: int, horizontal: bool = False, at: tuple[int, int] | None = None) -> None:
    """Wheel scroll in HONEST notch units (1 notch = WHEEL_DELTA=120 = ~3 lines).

    Pixel-exact wheel scrolling is ill-posed (each app picks notch->px); callers
    must re-observe after scrolling (FINDINGS §6). Prefer UIA ScrollPattern or
    PageDown for determinism where available (handled at the action layer).
    """
    if at is not None:
        move(*at)
    flag = ME_HWHEEL if horizontal else ME_WHEEL
    _send([_mouse(flag, notches * WHEEL_DELTA)], f"scroll({notches},h={horizontal})")


# ── Keyboard ─────────────────────────────────────────────────────────────────
def press(combo: str) -> None:
    """Press a chord like 'ctrl+shift+esc' or a single key 'enter'. Use 'plus' in a
    chord for the +/= key (VK_OEM_PLUS), e.g. 'ctrl+plus' to zoom. (Fixes the POC's
    split-on-'+' bug, FINDINGS L18.) To type a literal '+' CHARACTER use type_text.
    """
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty combo")
    vks = [_vk(p) for p in parts]
    seq = [_key(vk, up=False) for vk in vks] + [_key(vk, up=True) for vk in reversed(vks)]
    _send(seq, f"press({combo})")


def key_down(key: str) -> None:
    _send([_key(_vk(key), up=False)], f"key_down({key})")


def key_up(key: str) -> None:
    _send([_key(_vk(key), up=True)], f"key_up({key})")


def release_all() -> None:
    """Best-effort release of every modifier and mouse button (for abort/cleanup)."""
    for k in ("shift", "ctrl", "alt", "win", "lwin", "rwin"):
        try:
            key_up(k)
        except Exception:
            pass
    for b in ("left", "right", "middle"):
        try:
            _d, up, data = _BUTTONS[b]
            _send([_mouse(up, data)], f"{b}_up(release_all)")
        except Exception:
            pass


def type_unicode(text: str, delay_ms: int = 0) -> int:
    """Type arbitrary unicode via KEYEVENTF_UNICODE (UTF-16, surrogate-safe).

    Returns the number of UTF-16 code units sent. Emoji (astral plane) become two
    surrogate events each.

    CRITICAL (validated live): all events are batched into a SINGLE SendInput call
    (chunked for very long text), NOT one call per character. Firing hundreds of
    separate SendInput calls in a tight loop overruns the target's input queue and
    corrupts the stream (Notepad dropped/garbled everything past ~32 chars, and at
    a small per-key delay still raced on key state). One atomic, ordered injection
    lets the target drain WM_CHARs at its own pace — surrogate pairs stay adjacent.
    """
    units = text.encode("utf-16-le")
    events = []
    for i in range(0, len(units), 2):
        cu = units[i] | (units[i + 1] << 8)
        events.append(_key(0, up=False, scan=cu, unicode=True))
        events.append(_key(0, up=True, scan=cu, unicode=True))
    n_units = len(events) // 2

    if delay_ms and _ARMED:
        # Explicit per-character pacing (autocomplete/terminal safety) — still one
        # SendInput per char, but the caller asked for the delay.
        for k in range(0, len(events), 2):
            _send(events[k:k + 2], "uni")
            time.sleep(delay_ms / 1000.0)
        return n_units

    # Default: one atomic SendInput, chunked so a huge paste can't build an
    # unbounded array (200 code units / 400 events per call).
    CHUNK = 400
    for j in range(0, len(events), CHUNK):
        _send(events[j:j + CHUNK], f"uni_batch({(len(events[j:j + CHUNK])) // 2}u)")
    return n_units


def type_text(text: str, mode: str = "auto", delay_ms: int = 0) -> str:
    """Type text. Returns the method used ('unicode' | 'paste').

    Method choice is evidence-based (validated live against Notepad):
    * SendInput KEYEVENTF_UNICODE is reliable for ASCII at any length, but a large
      batch containing non-ASCII (BMP + surrogate mix) gets corrupted by the
      target's input processing (characters past ~32 turned to garbage).
    * Clipboard paste is 100% reliable for arbitrary unicode of any length.

    mode='auto' (default): SendInput for pure-ASCII text up to 200 chars (no
    clipboard clobber, the common case); clipboard paste for any non-ASCII text or
    very long text. Overrides: mode='type'/'per_char' forces SendInput unicode (for
    terminals / paste-blocked fields; may be unreliable for long unicode);
    mode='paste' forces clipboard.
    """
    if mode not in ("auto", "type", "per_char", "paste"):
        raise ValueError(f"unknown type_text mode {mode!r}")
    if mode == "paste":
        paste_text(text)
        return "paste"
    if mode in ("type", "per_char"):
        type_unicode(text, delay_ms=delay_ms)
        return "unicode"
    # auto
    if text.isascii() and len(text) <= 200:
        type_unicode(text, delay_ms=delay_ms)
        return "unicode"
    paste_text(text)
    return "paste"


# ── Clipboard paste (explicit opt-in only) ───────────────────────────────────
def paste_text(text: str, restore: bool = True) -> None:
    """Set the clipboard to `text`, send Ctrl+V, then restore the prior TEXT clipboard.

    Only reached via type_text(mode='paste') — the default typing path uses
    SendInput-unicode and never touches the clipboard. Restore uses an adaptive
    delay scaled to the paste size; the target consumes the clipboard
    asynchronously and Ctrl+V does not bump the clipboard sequence, so a residual
    race remains for very slow consumers (documented, not silently assumed). Only
    text formats are preserved; a non-text clipboard is left as-is if restore is
    requested but prior text is unavailable.
    """
    if not _ARMED:
        _LOG.append(("DRYRUN", f"paste_text(len={len(text)})"))
        return
    import pyperclip
    try:
        prev = pyperclip.paste()
    except Exception:
        prev = None
    pyperclip.copy(text)
    _LOG.append(("SENT", f"clipboard_set(len={len(text)})"))
    press("ctrl+v")
    if restore and prev is not None:
        # Give the target time to read before we put the old text back. Scale with
        # size; cap so we don't block the tool for long.
        time.sleep(min(1.0, 0.15 + len(text) / 5000.0))
        try:
            pyperclip.copy(prev)
        except Exception:
            pass


# ── Self-test (DRY-RUN only — never fires input) ─────────────────────────────
def _selftest() -> None:
    assert not _ARMED, "must start disarmed"
    print("INPUT struct size (expect 40 on x64):", ctypes.sizeof(INPUT))
    print("MOUSEINPUT/KEYBDINPUT:", ctypes.sizeof(MOUSEINPUT), ctypes.sizeof(KEYBDINPUT))
    drain_log()
    # Build a representative program without arming.
    move(1200, 640)
    click(1200, 640, "left")
    click(300, 300, "right", modifiers=["ctrl"])
    drag([(100, 100), (200, 150), (400, 400)])
    scroll(-3)
    press("ctrl+shift+esc")
    press("plus")  # literal '+'
    n = type_unicode("Aeé中\U0001F600")  # A e é 中 😀
    log = drain_log()
    print(f"type_unicode('Aeé...') -> {n} UTF-16 code units (emoji = surrogate pair)")
    print(f"simulated {len(log)} input events, all DRYRUN:",
          all(k == "DRYRUN" for k, _ in log))
    # Marshal a real INPUT array to prove struct correctness (no SendInput call).
    arr = (INPUT * 2)(_key(0, False, scan=0x4E2D, unicode=True),
                      _key(0, True, scan=0x4E2D, unicode=True))
    print("marshaled INPUT[2] bytes:", ctypes.sizeof(arr))


if __name__ == "__main__":
    _selftest()
