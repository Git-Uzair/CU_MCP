# Agent 4 Report — H4+H5: Action Layer and Closed-Loop Verification

## Mission

Specify the complete v2 action vocabulary and post-action verification loop for the CU-MCP redesign; verify every mechanism read-only on this machine (Windows 11 Pro, 2560x1440@100%, Python 3.12 venv). No synthetic input was injected at any point: probes were limited to screenshots, struct construction, clipboard format census (+ one text-only roundtrip), UIA property reads, and metric queries.

## What I actually ran

All artifacts under `C:\Users\Uzair\AppData\Local\Temp\claude\D--Dev-Uzair-CU-MCP\c41765ad-f80e-4fb4-962a-bb0449280d24\scratchpad\agent4-actions\`:

| Script | What it did | Key output |
|---|---|---|
| `probe_a_monitors.py` | DPI awareness before/after `import pyautogui`, `EnumDisplayMonitors` + `GetDpiForMonitor`, mss enumeration, `GetCursorInfo` + standard-cursor handle comparison | awareness 0→1 on import; 1 monitor 2560x1440@96DPI; cursor flags=1, hCursor matched **IBEAM** live |
| `probe_b_capture.py` | 5-iter benchmarks: mss primary/virtual, pyautogui.screenshot, mss→PIL, capture+cursor-overlay; encode-size matrix; saved `cursor_overlay_full.png`, `cursor_overlay_crop.png` | mss 33.6ms vs pyautogui 48.0ms; overlay verified visually (synthetic arrow rendered at true cursor pos) |
| `probe_cd_clipboard_sendinput.py` | Clipboard format census via `CountClipboardFormats`/`EnumClipboardFormats` (no content reads); text-only → one pyperclip save/set/verify/restore roundtrip (content never logged); built `INPUT[]` array with `KEYEVENTF_UNICODE` incl. surrogate pairs, marshal check, **no SendInput call** | 4 formats all-text; roundtrip 13.18ms, unicode survived, restore byte-identical; INPUT=40B, marshal OK |
| `probe_e_uia.py` | `EnumWindows` snapshot x2 + diff (timed); UIA pattern-availability census (property IDs 30028–30044, read-only) of Win11 Notepad window, 82 elements | enum 0.8ms; census 125ms, Invoke 29.3%, Value 2.4% |
| `probe_f_differ.py` | Frame differ: 2 mss captures 1s apart (no input), `cv2.absdiff`→threshold→morph close/open→connected components→bboxes+summary; benchmarked full-res and 1456px; identical-frame control; thumbnail encode | 52.2ms full / 41.2ms scaled; control = exactly 0.0%; summary 64B |
| `v2_action_schema.json` | The proposed act-tool schema, validated as parseable JSON, size-measured | 4543B pretty (~1135 tok), 4087B minified (~1021 tok) |

Notepad was launched via `Start-Process` for the census and killed afterward (launcher PID 22304 died on its own — packaged-app respawn; real process 1288 found and stopped; verified no Notepad remains).

Source read with line citations: `D:\Dev\Uzair\CU_MCP\agent.py`, `D:\Dev\Uzair\CU_MCP\.venv\Lib\site-packages\pyautogui\__init__.py` (0.9.54), `...\pyautogui\_pyautogui_win.py`, `...\pyscreeze\__init__.py`.

## Measurements

**Capture and verification benchmarks (5 iterations, this machine):**

| Operation | min ms | mean ms | max ms |
|---|---|---|---|
| mss.grab primary (2560x1440) | 26.7 | 35.2 | 45.1 |
| mss.grab virtual screen | 32.0 | 33.6 | 37.0 |
| pyautogui.screenshot() | 40.0 | 48.0 | 54.5 |
| mss.grab + PIL frombytes | 48.4 | 49.8 | 51.1 |
| capture + cursor overlay (GetCursorInfo + draw) | 46.9 | 51.0 | 57.0 |
| frame diff full 2560x1440 (absdiff 32.8 / thresh 0.6 / morph 5.6 / components 5.9) | 49.5 | 52.2 | — |
| frame diff at 1456x819 incl. both resizes | 39.5 | 41.2 | — |
| EnumWindows top-level snapshot (7 windows) | 0.45 | 0.8 | — |
| window-set diff | — | 0.002 | — |
| UIA pattern census, 82 elements x 10 property reads | — | 125.1 (1.53/element) | — |
| clipboard save/set/verify/restore roundtrip (pyperclip) | — | 13.18 | — |

**Encode sizes / token estimates (real screen content):**

| Variant | bytes | tokens (est) |
|---|---|---|
| full 2560x1440 PNG | 708,167 | image: 4915 |
| full WEBP q80 | 280,904 | 4915 |
| full WEBP **lossless** | 369,490 | 4915 |
| 1456x819 WEBP q80 | 116,010 | **1590** |
| changed-region thumbnail 334x60 WEBP | 1,704 | **27** |
| one-line change summary | 64 | **16** |
| minimal ActionResult JSON (spec below) | ~320 | ~80 |
| proposed act schema (minified) | 4,087 | 1021 |

**Frame differ ground truth:** 1s of natural desktop change = 0.109% pixels changed, 6 regions (largest 286x12 at (921,456) — text/cursor blink scale). Identical frames = 0.0%, 0 regions.

**UIA pattern availability, Win11 Notepad window (82 elements):** Invoke 29.3% (24), Text 30.5%, ScrollItem 72.0%, SelectionItem 8.5%, ExpandCollapse 6.1%, Scroll 3.7%, Value 2.4% (2/2 editable), RangeValue 2.4%, Toggle 0%.

**Monitors/DPI:** SM_CMONITORS=1; DISPLAY2 primary rect (0,0,2560,1440), effective DPI 96 (100%). Python starts DPI-**unaware** (context 0); `import pyautogui` flips process to **system-aware** (1) via `SetProcessDPIAware()` (`_pyautogui_win.py:17`). At 100% scale before/after geometries coincide — no live mismatch was observable here (see Dead ends). mss geometry agreed exactly with ctypes.

## Analysis and calculations

### 1. agent.py action gaps (ground truth, line numbers)

1. **`done` is a silent no-op reporting success**: in `ActionType` (line 274) but has no handler branch; falls through the `if/elif` chain (539–562) to the generic success return (569–571). No terminal semantics, no state cleanup.
2. **Zoom survives clicks**: after any OS action only `timestamp`/`action_count` update (565–567); `reset_zoom_state` runs only in `get_screen_state`/`refresh_screen`/expiry. Next click after a zoomed click still parses labels as the 5x5 sub-grid (505–506) — misroute.
3. **Zoom-while-zoomed misroutes**: `process_zoom` always parses against the master grid (185) and crops master-cell math from the full raw image (188–194) regardless of `state.zoom.is_zoomed`.
4. **Scroll unit lie**: line 560 `pyautogui.scroll(-int(height*0.5))` sends **dwData=-720 raw** (see `_pyautogui_win.py:539`) = 720/120 = **6 wheel notches** ≈ 18 text lines at Windows default 3 lines/notch — roughly 25% of a 1440p text viewport, and browser-dependent. The docstring "exactly 50% of the screen height" (437) is false. Also scroll lands at current cursor pos, never at a target.
5. **`type` drops all non-ASCII silently** (mechanism proven below) and at `interval=0.01` (547) types 100 chars/s — a 500-char paste takes 5s.
6. **`press_key` '+' bug**: `text.split("+")` (553) makes a literal `+` or `ctrl++` unpressable.
7. **No hover/move, drag, middle/triple-click, mouse_down/up, key_down/up hold, horizontal scroll, wait**; no modifier-clicks.
8. **Primary-monitor-only capture**: `pyautogui.screenshot()` (145) → pyscreeze `ImageGrab.grab(all_screens=False)` (`pyscreeze/__init__.py:538`).
9. **No cursor in screenshots** (ImageGrab never includes it) and no cursor-position/shape feedback.
10. **No post-action feedback**: constant string (569–571); model must burn 1590 tokens on a fresh screenshot to learn anything.
11. **Lossy raw cache**: `WEBP quality=100` (146) is still lossy; zoom crops re-encode from degraded source. Measured fix: WEBP `lossless=True` is 369KB — cheaper than PNG's 708KB.
12. Comment says 15-second timeout, code enforces 60.0 (462–464). No safety gating beyond the corner failsafe.

### 2. pyautogui support vs gaps (verified in venv source, 0.9.54)

| v2 need | pyautogui status | Evidence |
|---|---|---|
| move/hover | Supported, `moveTo` → `SetCursorPos` | `_pyautogui_win.py:369` |
| click l/m/r, count 1–3 | Supported (`click(clicks=N)`, `tripleClick` `__init__.py:1133`, `middleClick` :1065) | but see mouse_event note |
| x1/x2 buttons | **Not supported** ("leaving buttons 4,5,6,7 undocumented" `__init__.py:983`) | needs own SendInput/mouse_event XBUTTON |
| modifier-click | **No native support** — compose via `keyDown`+click+`keyUp` | :1542/1564 |
| drag with path | Partial: `dragTo` (:1325) tweens via `_mouseMoveDrag` (:1417) but single segment; multi-point path needs manual mouseDown/moveTo.../mouseUp | |
| key hold | Supported: `keyDown`/`keyUp`/`hold()` ctx mgr (:1621) — but `keybd_event`, no repeat ("does not seem to cause key repeats", `_pyautogui_win.py:254`) | |
| unicode type | **Silently dropped**: `write=typewrite` (`__init__.py:1690`) loops `press(c)` (:1682–1687) → `_keyDown` returns early if `key not in keyboardMapping` (`_pyautogui_win.py:264-265`, same in `_keyUp` :305-306); mapping covers only chr(32..127) via `VkKeyScanA` (:246-247). Anything non-ASCII vanishes without error. **CONFIRMED, cited.** | |
| scroll honest units | dwData passthrough (`:539`) — Windows semantics differ from other platforms (elsewhere `clicks`=notches); target x,y **clamped to primary monitor** (:523–536) | |
| multi-monitor click | Feasible by accident: the coordinate clamp in `_mouseMoveDrag` is **commented out** in 0.9.54 (`__init__.py:1473-1475`), so negative virtual coords reach `SetCursorPos`; button events carry no position (`_sendMouseEvent` computes 0–65535 coords but never sets `MOUSEEVENTF_ABSOLUTE`, :497–500 — dx/dy ignored; position comes solely from the prior SetCursorPos). But `size()`/failsafe/scroll-clamp remain primary-only. Deprecated `mouse_event`/`keybd_event` APIs throughout (:482, :30 comments admit SendInput was abandoned). | |
| failsafe | `FAILSAFE_POINTS = [(0,0)]` only (`__init__.py:573`) — one corner, primary monitor; on a left-monitor layout (0,0) is mid-desktop | |

Conclusion: pyautogui is acceptable as a **fallback pointer backend** but v2 should own a small `SendInput`-based injection module (structs proven below) for: unicode text, x1/x2, per-event flags, held-key repeats, wheel with honest units, and multi-monitor-safe absolute moves (`MOUSEEVENTF_ABSOLUTE|VIRTUALDESK`).

### 3. Unicode typing, ranked

1. **SendInput + KEYEVENTF_UNICODE (primary for type_text)** — PROVED at struct level: x64 `INPUT`=40B/`KEYBDINPUT`=24B; "Aé中😀" → 5 UTF-16 code units (0x41, 0xE9, 0x4E2D, 0xD83D/0xDE00 surrogate pair) → 10 down/up events, 400-byte array, memmove marshal roundtrip OK; `SendInput` symbol present. No clipboard clobber, layout-independent, batched in one atomic call. Limits: apps polling scancodes/DirectInput (games); rare legacy IME edge cases.
2. **Clipboard + Ctrl+V (bulk path)** — PROVED live: census found 4 formats, all text (CF_UNICODETEXT/CF_LOCALE/CF_TEXT/CF_OEMTEXT); full save→set(é中😀)→verify→restore = **13.18ms** with byte-identical restore of a **438,662-char** clipboard. Design: census formats first (read-only, proven); if non-text formats present either snapshot via `OleGetClipboard` (preserves all formats — designed-only) or warn-and-proceed per policy. Risks: user race in the ~15ms window, Win+V history pollution, elevated windows blocking paste.
3. **WM_CHAR PostMessage (niche)** — symbol/argtypes readiness verified only. Works focus-free on classic Win32 edits; unreliable for Chromium/Electron/WinUI (composition-based input, async key state). Keep as an explicit `background=true` experiment, never the default.

**Layered rule for `type_text(mode=auto)`**: length ≤128 → SendInput-unicode with `delay_ms` between events; >128 → clipboard path with census+save/verify/restore; `per_char` forces SendInput (autocomplete/terminal-safe); `paste` forces clipboard. Always follow with verification (frame diff + focused-element Value read when available).

### 4. Multi-monitor + cursor

This machine has exactly one monitor, so multi-monitor behavior is DESIGNED-ONLY (analytic, from API contracts + source): recommend **per-monitor views with a `monitor` selector argument**, not a stitched virtual screen. Token math: two 2560x1440 monitors stitched = 5120x1440 → at the 1456 cap → 1456x409 (585 tokens but ~0.28 effective scale, unreadably small); per-monitor = 1456x819 (1590 tokens) at 0.57 scale. Stitching buys nothing except coordinate simplicity, which is better solved by making **all tool coordinates physical virtual-desktop pixels (signed)** and having `observe` report each monitor's rect. mss grabs any monitor or the virtual union natively (both benchmarked ~34ms).

DPI: python.exe starts unaware; pyautogui's import-time `SetProcessDPIAware()` flips to system-aware — v2 must set **Per-Monitor-V2** (`SetProcessDpiAwarenessContext(-4)`) at startup *before* importing pyautogui, or metrics captured pre-import are virtualized. On this 100%-scale machine the flip was observed (context 0→1) but geometry deltas could not manifest.

Cursor: `GetCursorInfo` PROVED (flags=1 showing; suppressed/hidden detectable) and **shape identification via handle comparison against LoadCursorW standards PROVED live** (IBEAM over the terminal, ARROW during capture). Synthetic pointer overlay costs ~1ms over a plain capture (51.0 vs 49.8ms); sample saved (`cursor_overlay_full.png`, crop verified visually). Cursor shape is a free clickability oracle: report `shape` in every ActionResult; hover-then-read-shape is a cheap future active probe.

### 5. Semantic (UIA) vs synthetic

Census: even in a stock WinUI app only ~29% of elements expose Invoke and 2.4% Value — semantic actions cannot be the only path (canvas/games/hover UI have ~0%). But where available they are strictly better for: occluded/background windows, zero focus-steal, no cursor motion, deterministic `ScrollPattern.SetScrollPercent`, and value-set without keystroke race. Cost is trivial: pattern availability is 1.53ms/element to census, and Agent 1's snapshot can carry the flags.

**v2 rule**: `act` accepts `target.kind="element"`; server resolves element → if the verb maps to an available pattern (`click`→Invoke/Toggle/SelectionItem, `type_text`→Value+!ReadOnly, `scroll`→ScrollPattern) **and** the element's RuntimeId re-resolves fresh **and** the client didn't set `force_synthetic`, use the pattern; else fall back to synthetic input at the element's clickable point. Risks to encode: broken pattern handlers (verify with frame diff regardless), focus-dependent behavior differences (Invoke may not move focus the way a click does — report `foreground.changed`), no visual cursor feedback for the model (state in result that the action was semantic).

### 6. Verification loop (H5) — measured

Default ActionResult (text-only, ~320B ≈ **80 tokens**):

```json
{"ok": true, "seq": 42, "latency_ms": 143,
 "cursor": {"x": 1255, "y": 63, "shape": "arrow", "visible": true},
 "foreground": {"changed": true, "title_changed": true},
 "windows": {"added": 1, "removed": 0},
 "frame": {"pct_changed": 0.11, "regions": 6,
           "largest_bbox": [921, 456, 286, 12],
           "summary": "0.1% of screen changed; 6 region(s); largest 286x12 at (921,456)"}}
```

Pipeline per action: before-frame is the cached last capture; settle-wait (default 150ms, per-verb table: click 150 / type 100 / app-launch 1000); after-capture 34ms; diff 52ms full-res (regions in physical px, no mapping error) or 41ms scaled; EnumWindows diff 0.8ms; foreground + cursor ~0ms. **Total overhead ≈ 90–130ms + settle** — imperceptible next to model latency. Escalation ladder: if `pct_changed < 0.05` and the verb expected change, wait 1s and re-diff (catches slow apps); optional `thumbnail` of largest region (+27 tok, 1.7KB measured); full re-screenshot only on demand. Versus the POC's mandatory `get_screen_state` after every action (1590 tok), the default loop saves ~**1500 tokens/action (≈95%)** while giving *more* signal (POC gives none). Differ thresholds proven sane: natural 1s desktop noise = 0.109%, identical frames = exactly 0.

Cheap oracles, all proven: window-list diff (0.8ms), foreground-hwnd change (~0ms), cursor-shape change (handle compare, ~0ms — I-beam vs arrow = text-field hint; WAIT/APPSTARTING = busy hint). Noted as future active probe: hover-to-sample cursor shape before committing a click.

### 7. Safety layer (design only)

Risk classes mapped to the v2 vocabulary:

| Class | v2 examples | Gate |
|---|---|---|
| read_only | observe, zoom, inspect, read_text, wait, done | none; audited |
| benign | move/hover, scroll, arrow/tab/esc keys, alt+tab | none; audited |
| mutating | click, drag, type_text, key combos, mouse_down/up, semantic Invoke/SetValue/Toggle | default-allow; rate-limited; verified |
| destructive | alt+f4/ctrl+w, delete/shift+delete keys, clicks on elements whose UIA Name matches lexicon (Delete/Remove/Uninstall/Format/Reset/Empty), drag to Recycle Bin, type_text containing `rm -rf`/`format`/`del /s` patterns | **MCP elicitation** confirm (fastmcp `ctx.elicit`), default-deny on timeout/decline |
| credential_adjacent | type_text into `UIA_IsPasswordPropertyId=true` fields (read-only detectable), windows titled login/signin, text matching secret patterns | **hard server-side block**; human must type |

Rate limiting: token bucket, e.g. 20 actions/min burst 5, plus type_text char budget. Kill switches: (a) keep the corner failsafe but set `pyautogui.FAILSAFE_POINTS` to all four corners of **every** monitor (module-level list, patchable; default is a single primary corner, `__init__.py:573`); (b) global abort hotkey via `RegisterHotKey` (e.g. ctrl+alt+shift+F12) on a dedicated server thread → sets an abort flag checked at the top of every tool, force-releases held keys/buttons, requires human reset; (c) `session(abort)` tool. Audit JSONL (~300–500B/line, append-only in state dir): `{ts, session_id, seq, frame_id_before, frame_id_after, action, target_requested, target_resolved_px, monitor, risk_class, gate:{required,granted,method}, result:{ok,error}, verify:{pct,regions,fg_changed}, duration_ms}`.

## Verified-working (PROVED ON THIS MACHINE)

| Mechanism | Evidence |
|---|---|
| mss capture 34ms; pyautogui 48ms; mss+PIL 50ms | probe_b, 5 iters |
| Cursor overlay at true position, +1ms cost; visually confirmed | `cursor_overlay_crop.png` |
| GetCursorInfo visibility flags + **shape ID via handle comparison** (live IBEAM/ARROW) | probe_a/b |
| Clipboard format census without content reads; text-only detection | probe_cd |
| Clipboard save/set/verify/restore roundtrip 13.18ms, unicode+emoji exact, 438K-char restore byte-identical | probe_cd |
| SendInput INPUT/KEYBDINPUT structs (40/24B), UTF-16 surrogate-pair event array, marshal roundtrip | probe_cd (not invoked, by design) |
| pyautogui unicode silent-drop mechanism | source: `_pyautogui_win.py:246-247, 264-265, 305-306`; `__init__.py:1682-1690` |
| Scroll = raw dwData; 720 → 6 notches | source: `_pyautogui_win.py:539` + agent.py:560 |
| DPI awareness flip 0→1 at pyautogui import | probe_a |
| UIA pattern-availability census read-only, 1.53ms/element, Notepad fractions above; `UIAutomationInitializerInThread` clean (no STA warnings — pywinauto never imported) | probe_e |
| EnumWindows snapshot 0.8ms / diff 0.002ms | probe_e |
| Frame differ 52ms full / 41ms scaled; 0.0% identical-control; 64B summary; 1.7KB thumbnail | probe_f |
| v2 act schema parses; 4087B minified ≈ 1021 tok | `v2_action_schema.json` |

## Dead ends and failures

- **Multi-monitor claims are unproven here**: SM_CMONITORS=1. Everything about negative coords, mixed DPI, stitched-vs-per-monitor is source/API-derived analysis. Needs a 2-monitor test rig.
- **DPI mismatch experiment could not manifest**: at 100% scale, pre/post-import metrics are identical (2560x1440 both). The awareness flip was observed; the geometry hazard is asserted from API semantics only.
- **Packaged-app PID trap**: `Start-Process notepad -PassThru` returned PID 22304 which self-terminated (Win11 Notepad respawns); UIA lookup by that PID found nothing (census fell back to the foreground window — which was Notepad, so data is valid), and `Stop-Process` on the launcher failed. Real process (1288) had to be found by name. **v2 lesson: track windows/hwnds, never launcher PIDs.**
- **WM_CHAR path untested live** (would be input injection): only symbol/argtypes readiness shown. Its unreliability on modern frameworks remains an analytic claim.
- **Synthetic pointer, not true cursor bitmap**: overlay draws a glyph; `DrawIconEx(hCursor)` true-shape rendering is designed-only.
- Minor: `mss.mss` deprecation warning (use `mss.MSS`); a harmless dead placeholder loop shipped in `build_unicode_inputs` (does not affect results); probe_e window diff showed added=1/removed=1 from a title change between snapshots — title-hash-in-identity makes retitles look like add+remove, which the summary spec should label `retitled` instead.

## Design recommendation for v2

**Tool surface (5 tools):** `observe(monitor?, region?, include?: [screenshot|windows|focus])`, `act(action)` (schema below), `inspect(target)` (UIA detail; Agent 1's domain), `read_text(scope)` (Agent 1), `session(op: status|reset|abort)`. Fold semantic actions into `act` via `target.kind="element"` — one mutation entry point simplifies gating/audit.

**Action enum** (full JSON Schema written and measured at `...\agent4-actions\v2_action_schema.json`, 1021 tok minified — budget it into the tool listing; trim per client tier): `move`, `click{button: left|middle|right|x1|x2, count: 1|2|3, modifiers}`, `mouse_down`, `mouse_up`, `drag{path: Target[], duration_ms, modifiers}` (server auto-inserts intermediate motion samples — window dragging needs them), `scroll{direction, amount, unit: notches|pages, at: Target}` (1 notch = 120 dwData ≈ 3 lines; honest units, documented in-schema), `key{combo, repeat}` (use `plus` for literal `+`), `key_down`/`key_up` (server force-releases on error/abort/done), `type_text{text, mode: auto|per_char|paste, delay_ms}`, `wait{ms}`, `done{status: success|failure|infeasible, message}` (terminal: releases held inputs, clears view state, echoes status — never a no-op). `Target = point(physical signed virtual-desktop px) | grid(label + view_id binding it to the issuing frame — kills the POC's master/sub ambiguity and zoom-survives-click bug) | element(id)`.

**Backends:** own SendInput module (structs proven) for keys/unicode/x1x2/wheel; SetCursorPos for moves; pyautogui only as fallback; UIA patterns per the semantic rule; Per-Monitor-V2 DPI at startup; per-monitor mss capture with cursor overlay; raw cache as WEBP lossless (369KB < PNG, fixes lossy-cache defect).

**Every act returns the verified ActionResult** (~80 tok text; +27 tok optional thumbnail; full screenshot only on request): ok, cursor pos/shape, foreground change, window add/remove/retitle, frame-diff pct + regions + one-line summary. Post-action overhead ≈ 90–130ms + settle. Safety: five risk classes, elicitation on destructive, hard block on credential-adjacent, all-corner failsafe + global abort hotkey + audit JSONL.

## Open questions

1. **Boundary question for the team**: is reading the UIA `Name` of a click target for the destructive-lexicon gate acceptable under A1? (It is OS API text, not ML — I believe yes, but it makes gating language-dependent.)
2. Clipboard restore fidelity: adopt `OleGetClipboard` full-format snapshot (COM, more moving parts) or document text-only restore + skip-restore-when-nontext? Needs a decision before type_text ships.
3. Multi-monitor + mixed-DPI grid math must be validated on real hardware — none available here; coordinate round-trip (A4) on a 150% secondary monitor is the riskiest untested path.
4. Where do frame_ids live vs Agent 2/3's view/grid design — the `view_id` binding in Target assumes their observe pipeline issues stable ids.
5. Should `scroll unit=pages` resolve viewport height via the window under `at` (UIA BoundingRectangle) or monitor fraction? UIA is exact but adds a dependency on tree health.
6. Abort-hotkey scope: `RegisterHotKey` fails if another app owns the chord; need fallback chord negotiation at startup (designed, untested).