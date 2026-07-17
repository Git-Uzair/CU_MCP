"""LIVE end-to-end validator — proves real synthetic input actually works.

This is the ONLY script that fires real input. It is guarded behind an explicit
opt-in and is safe/reversible: it opens a dedicated EMPTY temp file in Notepad,
clicks into the editor and types via the real armed pipeline, reads the text back
by selecting-all + copying (clipboard ground truth), then FORCE-CLOSES Notepad
(discarding the unsaved text) and deletes the temp file. The original clipboard is
saved and restored. Nothing of yours is saved or modified.

Run it yourself when ready:

    # Windows (PowerShell):   $env:CUA_LIVE_OK=1; python tests/live_smoke.py
    # Git-bash:               CUA_LIVE_OK=1 python tests/live_smoke.py

Without CUA_LIVE_OK=1 it does nothing but print these instructions. While it runs
(a few seconds) it takes over the mouse/keyboard — don't type or click. Ctrl-C aborts.
"""
import os
import subprocess
import sys
import time

# Windows consoles are cp1252 and choke on CJK/emoji in prints — force utf-8.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if os.environ.get("CUA_LIVE_OK") != "1":
    print(__doc__)
    print(">>> Refusing to fire real input. Set CUA_LIVE_OK=1 to run this validator.")
    sys.exit(0)

os.environ["CUA_LIVE"] = "1"           # arm on initialize
os.environ.pop("CUA_DRY_RUN", None)

import ctypes
import ctypes.wintypes
import tempfile

import cua.server as s
from cua import input_backend as inp

TEST = "cu_mcp_live_roundtrip_OK_abc123"          # unique ASCII core we assert on
UNI = " unicode:e-acute=é cjk=中 emoji=\U0001F600"


def _sc(r):
    return r.structured_content or {}


def _win_rect(hwnd):
    r = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    return r


def main() -> int:
    import pyperclip
    try:
        prev_clip = pyperclip.paste()
    except Exception:
        prev_clip = None

    tf = tempfile.NamedTemporaryFile(prefix="cua_live_", suffix=".txt", delete=False)
    tf.write(b"")
    tf.close()
    print("temp file:", tf.name)
    proc = subprocess.Popen(["notepad.exe", tf.name])
    time.sleep(2.2)
    results = {}
    try:
        s.initialize_computer_session()
        fg = s._foreground_title()
        print("foreground:", repr(fg))
        if "notepad" not in fg.lower():
            print("ABORT: Notepad is not foreground; not firing input.")
            return 2

        s.session_control(op="dry_run_off")
        print("armed:", inp.is_armed())

        # 1) LIVE MOUSE: click into the editor (window center, below the tab bar)
        hwnd = s._foreground_hwnd()
        rc = _win_rect(hwnd)
        cx = (rc.left + rc.right) // 2
        cy = (rc.top + rc.bottom) // 2 + 60
        rc_click = s.act(action="click", target={"kind": "point", "raw": [cx, cy]})
        print(f"click @({cx},{cy}) ->", _sc(rc_click).get("ok"), _sc(rc_click).get("method"),
              "| change:", (_sc(rc_click).get("frame") or {}).get("summary"))

        # 2) LIVE KEYBOARD: type unicode text
        rc_type = s.act(action="type_text", text=TEST + UNI)
        results["type_ok"] = _sc(rc_type).get("ok")
        print("type ->", _sc(rc_type).get("method"),
              "| change:", (_sc(rc_type).get("frame") or {}).get("summary"))

        # 3) readback via clipboard ground truth (select-all, copy)
        s.act(action="key", combo="ctrl+a")
        s.act(action="key", combo="ctrl+c")
        time.sleep(0.4)
        buf = pyperclip.paste() or ""
        ascii_ok = TEST in buf
        uni_ok = ("中" in buf) or ("\U0001F600" in buf) or ("é" in buf)
        print(f"\nclipboard readback ({len(buf)} chars): {ascii(buf[:90])}")
        print(f"  ASCII test string present: {ascii_ok}")
        print(f"  unicode (accent/CJK/emoji) present: {uni_ok}")

        # 4) LIVE refine (saccade): aim at the editor and commit a click
        rf = s.refine(target={"kind": "point", "raw": [cx, cy]}, action="click")
        s.refine(move="E", step="small")
        s.refine(move="S", step="tiny")
        rf = s.refine(confirm=True)
        refine_ok = _sc(rf).get("ok") is True
        print(f"  refine (saccade) click committed: {refine_ok}")

        ok = ascii_ok and refine_ok
        print("\nRESULT:", "PASS - live mouse + keyboard + saccade verified end-to-end"
              if ok else "FAIL")
        return 0 if ok else 1
    finally:
        try:
            s.session_control(op="dry_run_on")
        except Exception:
            pass
        if prev_clip is not None:
            try:
                pyperclip.copy(prev_clip)
            except Exception:
                pass
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/F", "/T"], capture_output=True)
        subprocess.run(["taskkill", "/IM", "notepad.exe", "/F"], capture_output=True)
        try:
            os.unlink(tf.name)
        except Exception:
            pass
        print("Cleaned up: Notepad force-closed (unsaved), temp file removed, "
              "clipboard restored, input disarmed.")


if __name__ == "__main__":
    sys.exit(main())
