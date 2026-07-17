# Agent 1 — H1: Accessibility-Tree Textualization (UIA as primary perception channel)

## Mission

Determine empirically, on this machine (Windows 11 Pro, 2560x1440, 100% scale), whether the Windows UI Automation tree can serve as the PRIMARY perception channel for a v2 computer-use MCP server — a text representation of the screen with exact clickable rectangles, zero vision models (axiom A1), exact physical-pixel round-trip (A4), token-measured (A6).

**Verdict up front: YES, with two mandatory guards.** UIA delivers named interactive elements with valid physical-pixel rects across every app class tested (Win32, XAML/UWP, Electron, Chromium web content, shell), in 15–142 ms per window snapshot, at 0.2k–2.1k tokens per typical window (vs ~1,584 tokens for the POC's 1456x816 screenshot). The two guards: (1) occlusion is invisible in the tree — a pre-click `ElementFromPoint` hit-test is required; (2) native list virtualization means the tree shows only rendered items (44 of 4,850 in Explorer).

## What I actually ran

All scripts under `C:\Users\Uzair\AppData\Local\Temp\claude\D--Dev-Uzair-CU-MCP\c41765ad-f80e-4fb4-962a-bb0449280d24\scratchpad\agent1-a11y\` (kept: `uialib.py`, `probe_enum.py`, `probe_win.py`, `probe_edge.py`, `probe_dpi.py`, `probe_occlusion.py`, `probe_hittest.py`, `probe_text_rid.py`, samples `sample_*.txt`, raw JSON outputs `*.json`). Interpreter: `D:/Dev/Uzair/CU_MCP/.venv/Scripts/python.exe`. Read `D:\Dev\Uzair\CU_MCP\agent.py` first.

Core technique: `IUIAutomationElement.BuildUpdatedCache` with a CacheRequest carrying 22 properties (Name, ControlType, BoundingRectangle, RuntimeId, IsOffscreen, IsEnabled, AutomationId, ClassName, Value.Value + 12 `Is*PatternAvailable` props), `TreeScope=Subtree`, `TreeFilter=ControlViewCondition` — one cross-process bulk call, then a purely local walk of `GetCachedChildren`. No Invoke/SetValue/Toggle was ever called; no synthetic input of any kind. Apps launched for coverage (Notepad, Calculator, Settings, Explorer window, Edge with isolated `--user-data-dir`) were all verified killed afterward (`FINAL-CLEANUP-OK`; the Explorer window closed via `Shell.Application.Quit()` on my window only; Edge killed by PID filtered on my profile dir; user's pre-existing VS Code/Explorer untouched).

Key command outputs (abridged, real):
- `probe_dpi.py unaware/aware2/pyautogui` → `awareness_at_start: 0`; `awareness_after_import_uiautomation: 2`; `awareness_after_import_pyautogui: 1`; `GetDpiForMonitor: [96,96]`, `GetScaleFactorForMonitor: 100`, `SM_CMONITORS: 1`; UIA taskbar rect `[0,1392,2560,1440]` == `GetWindowRect` == mss == pyautogui.size() 2560x1440.
- `probe_enum.py` (foreground = an Electron-class `Chrome_WidgetWin_1` window) → full numbers below.
- `probe_win.py` on Notepad / Settings / Explorer(System32) / taskbar / VS Code; `probe_edge.py` on my test page and a generated 1,100-control heavy page.
- Library source check: `.venv/Lib/site-packages/uiautomation/uiautomation.py` line 66 `self.ViewWalker = self.IUIAutomation.RawViewWalker`, line 2958 `SetProcessDpiAwareness(ProcessDpiAwareness.PerMonitorDpiAware)` executed at import.

## Measurements

### Coverage matrix (all real, this machine)

| Surface | Framework | Nodes (control view) | Interactive | Named % | Non-zero rect % | Snapshot time (BuildCache + local walk) | Serialized (S3) tokens |
|---|---|---|---|---|---|---|---|
| Foreground app window | Electron/Chromium | 352 | 144 | 69.4 | 100 | 29 ms + 27 ms | 2,061 (1,107 interactive-only) |
| Notepad (Win11) | XAML | 64 | 32 | 96.9 | 96.9 | 38 ms | 566 |
| Settings (ms-settings:) | UWP/XAML | 119 | 44 | 100 | 90.9 | 48 ms | 813 |
| File Explorer @ System32 | Win32/DirectUI | 326 | 294 | 98.0 | 99.3 | 112 ms | 3,956 |
| Taskbar (`Shell_TrayWnd`) | XAML | 20 | 14 | 100 | 100 | 21 ms | 235 |
| VS Code (user's, read-only) | Electron | 163 | 96 | 75.0 | 99.0 | 15 ms + 12 ms | 1,142 |
| Edge — my test page | Chromium web | 62 | 30 | 86.7 | 96.7 | 20 ms | 403 |
| Edge — heavy page (1,100 controls + 500-cell table) | Chromium web | 2,250 | 1,720 | 94.1 | 99.9 | 142 ms + 169 ms | 10,547 viewport-only / 27,264 with offscreen |

Desktop root children (window list): 6 windows, 27 ms + 4 ms props. Z-order = root-children order (verified: freshly foregrounded app listed above the others; taskbar first).

### Coordinate space audit (A4)

| Source | Value | Notes |
|---|---|---|
| GetDpiForMonitor (effective) | 96,96 | 100% scale — **this machine cannot differentiate logical vs physical** |
| GetScaleFactorForMonitor | 100 | |
| SM_CMONITORS | 1 (Samsung SAM761C primary only) | multi-monitor untestable here |
| GetSystemMetrics / mss / pyautogui.size / UIA root rect | all exactly 2560x1440 | identity transform confirmed at 100% |
| UIA taskbar rect vs GetWindowRect(Shell_TrayWnd) | `[0,1392,2560,1440]` both, in unaware AND aware2 processes | byte-identical outputs (diff showed only the SetProcessDpiAwareness lines) |
| Foreground window UIA rect | `(-7, 0, 1287, 1399)` | **-7 = invisible Win32 resize border**; window rects ≠ visible bounds |
| Process awareness at python start | 0 (unaware) | |
| after `import uiautomation` | **2 (per-monitor)** — library calls SetProcessDpiAwareness at import (source line 2958) | first setter wins; later calls fail |
| after `import pyautogui` | **1 (system-aware)** — pyscreeze calls SetProcessDPIAware | agent.py imports pyautogui first → server is stuck at system-aware |

### Stability / identity (same window, two snapshots, no UI change)

| Metric | Value |
|---|---|
| Node count run1/run2 | 352 / 352 |
| RuntimeId stable | 99.7% (1 of 352 changed — live app) |
| Rect stable / Name stable | 100% / 100% |
| Snapshot time run1/run2 | 28.7 ms / 26.9 ms (no client-side caching effect; just consistently fast) |
| RuntimeId across two SEPARATE processes | **bit-identical** (taskbar `Start`=42.66458.4.53, `Search`=42.66458.4.16 in both) |
| sha1(role\|name\|rect) collision rate within snapshot | 3.7% duplicates (339 unique / 352) |

### Pattern availability census (read-only queries, % of interactive elements)

| Pattern | Electron fg | Notepad | Settings | Explorer | Edge page | Taskbar |
|---|---|---|---|---|---|---|
| LegacyIAccessible | 100 | 100 | 100 | 100 | 100 | 100 |
| ScrollItem | 100 | 65.6 | 88.6 | 31.6 | 100 | 100 |
| Invoke | 59.0 | 65.6 | 54.5 | 27.9 | 46.7 | 50.0 |
| Value | 2.1 | 6.2 | 4.5 | **87.8** | 36.7 | 0 |
| SelectionItem | — | 21.9 | 43.2 | 22.4 | 10.0 | 0 |
| ExpandCollapse | 20.1 | 15.6 | 4.5 | 11.9 | 30.0 | 0 |
| Toggle | 4.9 | 0 | 4.5 | 16.0 | 3.3 | 21.4 |
| Text | 1.4 | 3.1 | 2.3 | 0.7 | 16.7 | 0 |

### Serialization pruning ladder (Electron foreground window)

| Stage | Lines | Chars | Est. tokens |
|---|---|---|---|
| S0 everything incl. containers | 334 | 18,581 | 4,645 |
| S1 interactive + named text | 307 | 17,581 | 4,395 |
| S2 + onscreen & non-zero-rect filter | 152 | 8,311 | 2,078 |
| S3 + dedup (role,name,rect) | 150 | 8,245 | **2,061** |
| S4 interactive-only (no text nodes) | 85 | 4,429 | 1,107 |
| S3 indented variant | — | 9,436 | 2,359 (+14% for hierarchy — not worth it) |

POC comparison: master-grid screenshot 1456x816 ≈ w*h/750 ≈ **1,584 tokens** and contains zero machine-readable text; S3 text of the same window is ~2k tokens, lossless names/values/rects.

## Analysis and calculations

1. **Speed is a non-issue.** One `BuildUpdatedCache(Subtree)` call fetches an entire window with 22 properties per node: 15–48 ms for normal windows, 112 ms for Explorer, 311 ms total for a pathological 2,250-node page. Full-desktop sweep (6 windows) would be < 0.5 s sequential. The naive per-node approach (`GetChildren` live walk: 587 raw-view nodes in 160 ms, plus per-property cross-proc calls after) is 5–20x slower and is what makes people think UIA is slow — bulk caching is the design-critical choice. Also: the `uiautomation` package walks the RAW view (source line 66), inflating trees ~1.7x (587 raw vs 352 control-view) — v2 must use control view.
2. **Rects round-trip.** UIA rects matched `GetWindowRect`/mss/pyautogui exactly, in both DPI-awareness modes, at 100% scale. The documented UIA contract is physical screen px; unverifiable-under-scaling here (flagged in Open questions). Two real coordinate hazards found anyway: the −7 px invisible resize border on window rects, and elements with zero-size rects (1/352 on-screen).
3. **Web content is fully exposed, lazily.** My authored page serialized completely — every button/link/edit/checkbox/radio/combobox/slider/ARIA-div-button, disabled state, and **current values via ValuePattern** (`'prefilled'`, `'multiline text area'`, combobox `'Red'`, slider `'30'`, address bar URL) — no OCR anywhere. First probe ~5 s after launch already had full content (the UIA window search itself trips Chromium's AT detection); tree settled by attempt 2 (~8 s post-launch). Chromium exposes the ENTIRE DOM (no virtualization): 1,720/1,720 interactive found on the heavy page, 1,321 flagged offscreen — so `IsOffscreen` filtering is what keeps token cost sane (27.3k → 10.5k on the pathological page; real pages have far fewer than 400 visible interactive elements).
4. **Occlusion is the big lie in the tree.** With Calculator overlapping Notepad: occluded Notepad elements still return valid rects and `IsOffscreen=False` (verified on an element fully inside the overlap). `IsOffscreen` means scrolled-out/clipped only (the scrolled-out button on my test page WAS correctly flagged). Mitigation exists and is cheap: `ElementFromPoint` hit-test resolved to a full ancestor chain at the overlap point (mechanism verified; one comtypes POINT hiccup fixed via `auto.ControlFromPoint`). Z-order is also directly readable from root-children order.
5. **Native virtualization is real.** Explorer @ System32: 44 ListItems exposed vs 4,850 items (status bar text itself said "4,850 items" — readable from the tree). The model must be told "N items rendered; list is scrollable (Scroll pattern present)" rather than believing it sees everything.
6. **IDs: RuntimeId is a solid cross-frame key.** 99.7% stable across back-to-back snapshots, bit-identical across separate client processes. The 0.3% churn and app restarts need a fallback; (role,name,rect) hash has 3.7% in-snapshot collisions, so use RuntimeId primary + hash+ordinal secondary.
7. **Token economics.** Typical windows: 0.2k–2.1k tokens (S3), i.e., at or under the ~1.6k-token screenshot, and under the 3k target. Outliers: Explorer details view (3.9k — 178 per-row "edit" cells at 4–5 per file row; a dataitem roll-up would cut ~60%), dense web pages (10.5k viewport — needs region scoping/pagination). Flat format beats indented (+14% for little gain); name cap 60 chars worked well.
8. **Text channel:** static text arrives as `text` node Names everywhere including Chromium; input values via ValuePattern; TextPattern (rich document text) available on Notepad's editor but **NOT on the Chromium document by default** (tiered accessibility — pattern query returned null even though the census property was sometimes advertised). So a "read this document" tool works natively for Win32/XAML edit controls, but for browsers the paragraph-level Names are the channel.

## Verified-working (proved on THIS machine)

- `BuildUpdatedCache(TreeScope=Subtree, ControlViewCondition)` bulk snapshot with 22 cached props: 15–142 ms per window, no hangs, on Win32, XAML/UWP, Electron, Chromium, shell/taskbar.
- Named interactive elements with valid non-zero physical-pixel rects on ALL tested app classes (named: 69–100%, non-zero rect: 90.9–100%).
- Web-content exposure in Edge incl. ARIA roles, disabled state, and live form values via ValuePattern (no OCR, no injection). Chromium a11y activates from the probe's own UIA traffic within ≤5–8 s of launch.
- `IsOffscreen` correctly flags scrolled-out content (browser + native), and correctly does NOT flag occlusion.
- Z-order via desktop root-children order; occluded windows remain fully enumerable; `ControlFromPoint` hit-testing returns the correct leaf + ancestor chain.
- RuntimeId stability within session and across client processes; rect/name 100% stable across back-to-back snapshots.
- Pattern-availability census via cached `Is*PatternAvailable` (no invocation): Invoke 28–66%, LegacyIAccessible 100% everywhere (uniform fallback metadata channel).
- Serialization S3 (flat, one line/element, offscreen+zero-size filtered, deduped): 235–2,061 tokens for every normal window tested.
- DPI-awareness side effects of `uiautomation` (→2) and `pyautogui` (→1) imports, first-setter-wins — confirmed in output AND library source.
- Virtualization detection signal: exposed-item count (44) vs status-bar text ("4,850 items"), Scroll pattern present on the container.

## Dead ends and failures (explicit)

- **Raw `iuia.ElementFromPoint(POINT(x,y))` via comtypes failed**: `TypeError: expected POINT instance instead of POINT` (ctypes.wintypes.POINT ≠ comtypes-generated tagPOINT). Workaround: `uiautomation.ControlFromPoint`. Evidence: `occlusion.json` `hit_test_error`.
- **TextPattern on Chromium document: unavailable** (`GetTextPattern()` → None on my own test page's document). Document-text extraction from browsers must use text-node Names instead. Evidence: `textpat_run1.json`.
- **DPI transform could NOT be differentiated**: machine is at 100% scale (DPI 96), single monitor — unaware vs per-monitor-aware processes produced byte-identical geometry. The claim "UIA rects are physical px under any client awareness" is UNPROVEN here; only consistency at scale=1.0 is proven. A scaled/multi-monitor rig is required.
- **Occlusion hit-test rerun ambiguity**: my re-test launched Notepad+Calculator simultaneously and didn't re-capture Z-order in the same run, so I proved the hit-test mechanism (correct leaf chain, top-level resolution) but not a top-vs-bottom window discrimination in that specific run (the first run did capture Calculator-above-Notepad Z-order).
- **Heavy-page serialization blew the 3k budget**: 10.5k tokens even viewport-filtered (399 dense elements × ~26 tokens/line). Viewport filtering alone is insufficient for pathological pages; needs region scoping/pagination (Explorer details view similarly hit 3.9k via per-row cell explosion).
- **Live per-node walking (`GetChildren` recursion) is the wrong architecture**: 160 ms just for structure on a 587-node raw-view tree, before reading any properties; and raw view inflates counts 1.7x. Documented so v2 avoids it.
- **One leftover process**: hit-test-rerun Notepad survived its kill window (launch race); caught in final cleanup sweep and killed. All other launches verified dead; user's pre-existing VS Code/Explorer/browser untouched.
- **Nothing hung**: worst call observed 311 ms (2,250-node cache+walk); global search timeout 3 s never fired.

## Design recommendation for v2

UIA-first perception, screenshot-second, per client tier (A2):

1. **`read_screen(scope=...)` tool** returns: window list (Z-ordered, ~100 tokens) + serialized S3 element list of target window: `[id] role 'name' (x,y,w,h) patterns flags ='value'`. Server keeps `id → (RuntimeId, rect, pattern set, hwnd)` in session state (A3). Measured cost: 0.2k–2.1k tokens, 15–142 ms. Text-only LLMs (tier 0) operate on this alone; VLLM tiers get screenshot + the same ids for cross-reference; grounding-trained tiers may use raw coords which the server validates against element rects.
2. **`act(id, action)` instead of grid labels**: server clicks the stored rect center (or pattern-informed point). This kills the POC's cell-center precision defect outright — rects are exact. Patterns tell the model what's legal (Invoke/Toggle/Value/ExpandCollapse/SelectionItem availability measured 28–66/5–22/2–88/5–33/10–43%).
3. **Mandatory pre-click hit-test guard**: `ElementFromPoint(target center)`, walk to top-level, compare RuntimeId/window; mismatch ⇒ occluded ⇒ auto re-snapshot and report. Empirically required (occlusion invisible in tree) and cheap (<5 ms).
4. **Re-snapshot instead of staleness timer**: at ≤142 ms/window, refresh the tree before EVERY action and diff by RuntimeId (99.7% stable) — replaces the POC's 60 s wall-clock guard with actual change detection (rect/name equality check on the target).
5. **Process bootstrap order (A4)**: set per-monitor-v2 DPI awareness explicitly at server start, BEFORE importing pyautogui/uiautomation (both flip awareness as import side effects; first wins; agent.py's current pyautogui-first import locks system-aware). At 100%/single-monitor this is latent; on mixed-DPI it will corrupt every coordinate.
6. **Token controls**: control view only (raw view +70% nodes); IsOffscreen + zero-size filters (−75% on Electron window: 4.6k→2.1k); dedup; 60-char name cap; per-container roll-up for repeated dataitem cells (Explorer 3.9k case) and `+N offscreen/virtualized items (scrollable)` summaries instead of listing.
7. **Text perception channel**: text-node Names (all frameworks) + ValuePattern for inputs (proven) + TextPattern only for native documents; explicitly no OCR needed for these surfaces. Screenshot fallback remains necessary for canvas-rendered content (e.g., editors/games) — the VS Code editor body exposed only a single document node (75% named overall), the known weak spot of H1.

## Open questions

1. **UIA rect space under real scaling (125/150%) and mixed-DPI multi-monitor** — untestable on this rig (100%, 1 monitor). Must be re-run on scaled hardware before A4 sign-off; everything else in this report is scale-independent mechanics.
2. **Chromium full accessibility**: can TextPattern/complete AXMode be requested without flags or input injection (e.g., `--force-renderer-accessibility` on our own launches only)? Affects "read whole article" tooling.
3. **Locale robustness**: my window locators used English names ("Settings", "Calculator"); production needs class/PID-based locators (ApplicationFrameWindow disambiguation by child class or process).
4. **Tray overflow + transient surfaces** (context menus, flyouts, tooltips): enumerating them requires them to be open; interaction ordering (snapshot-after-open) untested since opening requires input.
5. **COM threading under FastMCP's async loop**: probes ran single-threaded per process with zero COM errors (never imported pywinauto, so never saw its STA-revert quirk); a long-lived server needs a dedicated UIA worker thread (UIA clients shouldn't run on STA UI threads) — policy untested.
6. **RuntimeId churn sources**: the observed 0.3% flip and behavior across app restarts/page navigations needs quantifying before promising clients durable ids beyond one frame.
7. **Boundary question for the team (per A1)**: Windows built-in OCR was NOT needed for any tested surface and I did not adopt it; decide whether canvas-content fallback is "screenshot to client VLLM" (my recommendation — keeps A1 clean) or a server-side OCR exception.