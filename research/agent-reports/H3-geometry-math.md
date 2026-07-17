All empirical work is complete (Notepad killed and verified). I have everything needed: POC transform verification, the exact bug characterization, error-bound tables, display/DPI/scroll constants, dHash benchmarks, probe images, UIA scroll properties, and cross-platform scroll source evidence. Now compiling the full deliverable.

# Mission

Agent 3 (H3): produce the deterministic-geometry core of CU-MCP v2 — verified enumeration of every POC coordinate transform (incl. exact characterization of the zoom-while-zoomed bug), the v2 transform stack with closed-form composition and click-error bound r_k, a provably convergent crosshair-saccade protocol, direct-coordinate + multi-monitor/DPI math with measured constants from this machine, a reproducible calibration probe ("grounding exam"), rigorous scroll semantics, a content-addressed staleness spec with benchmarked dHash, and a token cost model. All empirical work read-only; no input injection.

# What I actually ran

All scratch files in `C:/Users/Uzair/AppData/Local/Temp/claude/D--Dev-Uzair-CU-MCP/c41765ad-f80e-4fb4-962a-bb0449280d24/scratchpad/agent3-geometry/`.

1. **Read ground truth**: `D:/Dev/Uzair/CU_MCP/agent.py` (582 lines, full), `.venv/Lib/site-packages/pyautogui/_pyautogui_win.py` (573 lines, full), `_pyautogui_osx.py` / `_pyautogui_x11.py` (scroll fns), `pyautogui/__init__.py` (click flow, lines 949–1001), `pyscreeze/__init__.py` (`_screenshot_win32`, line 532–538).
2. **`probe_display.py`** — ctypes, read-only: `SetProcessDpiAwarenessContext(-4)` (PMv2, process-local), `GetSystemMetrics(0,1,23,76,77,78,79,80)`, `GetDpiForSystem`, `EnumDisplayMonitors`+`GetMonitorInfoW`+`GetDpiForMonitor(MDT 0/1/2)`, `EnumDisplaySettingsW(ENUM_CURRENT_SETTINGS)`, `SystemParametersInfoW(SPI_GETWHEELSCROLLLINES=0x68, SPI_GETWHEELSCROLLCHARS=0x6C)`, `GetCursorPos`. Output reproduced under Measurements.
3. **`bench_hash.py`** — 10-iteration timing of `ImageGrab.grab()` and `mss` capture + 16×16 dHash (numpy); live-desktop drift at 0.5/1/2s; taskbar-masked variant; POC pipeline timing (capture→1456 resize→WEBP q80); WEBP q100 round-trip loss measurement; lossless WEBP/PNG byte sizes. Screenshots never left the process; none saved.
4. **`gen_probes.py`** — generated `probe_P1_direct.png`, `probe_P2_som.png`, `probe_P3_grid.png` + `probe_truth.json` (seed=42, all parameters fixed; ground truth printed under Measurements).
5. **`verify_transforms.py`** — pure math: re-implementation of agent.py's exact integer math; invariant checks over all 144 master cells; exact wrong-rectangle computation for the zoom-while-zoomed bug; r_k tables (3 resolutions × g∈{5,7} × k=0..4); 400px-floor information table; 2000-trial fuzz of closed-form composition vs iterative recurrence; VIEW↔RAW round-trip exhaustive check (all 1456 columns); POC scroll arithmetic.
6. **`probe_uia_scroll.py`** — launched `notepad.exe` (PID 23992) via subprocess, read-only UIA walk (`uiautomation`): pattern availability + `ScrollPattern` read-only properties; then `taskkill /PID 23992 /F` and verified `notepad_still_running: false`. No Invoke/SetValue/Scroll calls made.

# Measurements

### Machine constants (probe_display.py, PMv2-aware process)

| Constant | Value | Source call |
|---|---|---|
| Monitors | 1 (`\\.\DISPLAY2`, primary) | `EnumDisplayMonitors`, `SM_CMONITORS(80)` |
| rcMonitor | (0,0,2560,1440) physical | `GetMonitorInfoW` |
| rcWork | (0,0,2560,1392) → taskbar strip = 48 px bottom | `GetMonitorInfoW` |
| Virtual screen | origin (0,0), 2560×1440 | `GetSystemMetrics(76,77,78,79)` |
| Effective DPI | 96,96 → **display scale 1.0 (100%)** | `GetDpiForMonitor(MDT_EFFECTIVE=0)` |
| Angular / Raw DPI | 108,108 (physical panel density) | `GetDpiForMonitor(1 / 2)` |
| System DPI | 96 | `GetDpiForSystem` |
| Current mode | 2560×1440 @59 Hz, 32bpp, pos (0,0) | `EnumDisplaySettingsW(-1)` |
| Wheel scroll lines | **3** | `SPI_GETWHEELSCROLLLINES` |
| Wheel scroll chars | 3 | `SPI_GETWHEELSCROLLCHARS` |
| Buttons swapped | 0 | `SM_SWAPBUTTON(23)` |
| Cursor pos (read-only) | (933, 645) | `GetCursorPos` |

On this machine logical px == physical px (scale 1.0), so DPI bugs are latent, not observable here — designs below handle the general case analytically.

### pyautogui source facts (venv, exact lines)

| Fact | Evidence |
|---|---|
| DPI awareness at import: `ctypes.windll.user32.SetProcessDPIAware()` (legacy SYSTEM-aware, not PMv2) | `_pyautogui_win.py` lines 16–19 |
| `_size()` = `GetSystemMetrics(0),(1)` → **primary monitor only** | lines 348–354 |
| `_position()` = `GetCursorPos` → virtual-screen physical px (negatives OK) | lines 335–345 |
| `_moveTo` = `SetCursorPos(x,y)` → virtual-screen, handles negative coords | lines 357–369 |
| `click(x,y)` calls `_mouseMoveDrag("move",…)` (→SetCursorPos) **then** `_click` | `__init__.py` lines 988→1001 |
| Button events: `mouse_event(ev, convertedX, convertedY, …)` **without** `MOUSEEVENTF_MOVE\|ABSOLUTE` → dx/dy ignored by Windows; the `65536*x//width+1` normalization (lines 497–500) is dead code; click lands at current cursor pos | lines 466–500 |
| `_scroll(clicks)` → `mouse_event(MOUSEEVENTF_WHEEL, …, dwData=clicks)` → **`clicks` = raw wheel-delta units, 120 per notch** | lines 507–541 |
| Scroll x/y args clamped to primary-monitor bounds (and then ignored anyway — no MOVE flag) | lines 520–536 |
| Keyboard: `keybd_event` + `VkKeyScanA` ASCII 32–127 only; unmapped keys **silently return** (unicode typing = silent no-op) | lines 246–247, 264–265 |
| macOS scroll: `CGEventCreateScrollWheelEvent(kCGScrollEventUnitLine, …)` in chunks of ±10 → unit = **lines** | `_pyautogui_osx.py` 305–325 |
| X11 scroll: button-4/5 click per unit → unit = **detents** | `_pyautogui_x11.py` 42–52 |
| `pyautogui.screenshot()` → pyscreeze `ImageGrab.grab(all_screens=False)` → **primary only** | `pyscreeze/__init__.py` 532–538 |

### Capture + hash benchmark (bench_hash.py, 10 iterations, 2560×1440)

| Operation | mean ms | min | max |
|---|---|---|---|
| `ImageGrab.grab()` | 44.69 | 41.41 | 48.71 |
| dHash 16×16 (PIL resize + numpy) | 4.44 | 3.95 | 5.64 |
| `mss` grab | 37.75 | 32.40 | 45.56 |
| mss→PIL convert + dHash | 12.26 | — | — |
| POC full pipeline (capture→1456 bicubic→WEBP q80) | 234.2 | — | — |

**Staleness check cost ≈ 42–50 ms end-to-end.**

Drift on live idle desktop (dHash hamming, bits changed):

| Interval | 8×8 (64 bits) | 16×16 (256 bits) | 16×16 taskbar-masked |
|---|---|---|---|
| 0.5 s | 0 | 0 | — |
| 1.0 s | 0 | 0 | — |
| 2.0 s | 0 | **6** | **3** |

Image encoding facts (same live frame):

| Encoding | Bytes |
|---|---|
| WEBP q80, 1456×819 (what POC sends) | 110,072 |
| PNG, 1456×819 | 570,495 |
| WEBP q100, 2560×1440 (POC raw cache) | 534,030 — **lossy: max channel delta 133, 84.03% of pixels changed on round-trip** |
| WEBP lossless, 2560×1440 | 365,526 (smaller than q100 and exact!) |
| PNG, 2560×1440 | 706,586 |

### UIA ScrollPattern probe (probe_uia_scroll.py, Win11 Notepad, read-only)

Document control `RichEditD2DPT` (DocumentControl): Scroll/Text/Value patterns all available. Read-only reads: `VerticalScrollPercent=59.236`, `VerticalViewSize=2.313` (%), `VerticallyScrollable=True`, `HorizontalViewSize=100.0`. Notepad killed and verified gone.

### Calibration probe artifacts (gen_probes.py, seed=42)

`probe_P1_direct.png` 13,888 B; `probe_P2_som.png` 17,985 B; `probe_P3_grid.png` 83,721 B (grid overlay inflates PNG 6×); `probe_truth.json` with 12 target centers (e.g. id1=(1369,174)→B16, id7=(125,90)→A2, …), 12 SoM shapes (sizes 16–48px), 8-icon row (16–48px) — full ground truth saved alongside.

# Analysis and calculations

## 1. POC transform enumeration and verification

Let RAW = (W,H) = primary-monitor physical px (because pyautogui import calls `SetProcessDPIAware()`, `ImageGrab.grab` returns physical size — verified capture_size 2560×1440).

- **T1 capture**: RAW frame; cached to WEBP q100 (**lossy** — measured above). Primary monitor only.
- **T2 downscale**: s = W/1456 if W>H else H/1456, applied only if max(W,H)>1456; VIEW=(⌊W/s⌋,⌊H/s⌋)=(1456,819) here (1440·1456/2560 = 819 exact). `state.scale_factor` is stored **but never used in any click math** — all click math is done in normalized cell space against RAW dims, which is why T2 truncation is harmless: drawn-grid vs true-boundary mismatch ≤ (1/9) VIEW px.
- **T3 master label→RAW**: x=int(c·W/16+W/32), y=int(r·H/9+H/18). Verified over all 144 cells: truncation error **0.0 px at 2560×1440** (cells are exactly 160×160); general bound < 1 px (int truncates a positive real).
- **T4 zoom crop**: master cell rect ± β=0.2 cell padding, `int()`-truncated, clamped to frame. State stores offset=(crop_left,crop_top) and crop_w/h = **pre-upscale** size — correct choice.
- **T5 zoom display**: bicubic upscale u=400/min(crop_w,crop_h) if <400; 5×5 grid drawn on upscaled image. `upscale_factor` stored, never needed (sub-grid click math is normalized). Not a bug.
- **T6 sub label→RAW (zoomed)**: x=int(offset_x + c·crop_w/5 + crop_w/10). Exact for the stored rect, including edge-clamped (asymmetric) crops.
- **T7 execution**: `SetCursorPos` then buttons — coordinates exact; the 65536-normalization in `_sendMouseEvent` is dead code (no MOVE|ABSOLUTE flag).
- **T8 scroll**: `pyautogui.scroll(±int(H·0.5))` → dwData=±720 at 1440p = **exactly 6 wheel notches** = 18 text lines at wheelScrollLines=3. Docstring "scrolls exactly 50% of the screen height" is false; see §6. At 1080p it's 540 dwData = 4.5 notches — not a notch multiple; per-message-flooring apps drop the remainder.
- **T9 staleness**: wall clock 60 s (docstring/comment says 15 s in two places). Content-blind.

**Zoom-while-zoomed bug — exact characterization.** `process_zoom` (agent.py:185) always calls `get_label_indices(label, MASTER_GRID_COLS, MASTER_GRID_ROWS)` and crops from the full raw frame; it never consults `state.zoom`. The sub-grid label alphabet {A–E}×{1–5} is a strict subset of the master alphabet {A–I}×{1–16}, so a nested-zoom request **always parses successfully as a master-cell zoom — silent misroute, no error possible**. Computed example (2560×1440): model zoomed into master E8 → crop₁=(1088,608,1312,832); model asks zoom_in("C3") meaning sub-cell C3 of crop₁. Correct nested rect (with overbleed) = (1168.6, 688.6, 1231.4, 751.4) — a 62.8 px square inside crop₁. Actual rect produced = master C3 = (288,288,512,512). **Center displacement 861.6 px** (screen-diagonal scale error). Worst case over label C3 is when zoomed cell is I16: displacement ≈ ‖(2320,1200)−(400,400)‖ ≈ 2081 px. The bug then **overwrites** `state.zoom` with the wrong rect, so the follow-up sub-grid click lands inside the wrong master cell — a plausible-looking click in a wrong screen region, the most dangerous failure mode (vs. an exception). Second compounding defect verified in code: `execute_action` click does **not** reset zoom (only `get_screen_state`/`refresh_screen` do), so after click-while-zoomed, a subsequent master-grid label is parsed against the 5×5 sub-grid: labels F1+ / *6+ raise, but A1–E5 silently misroute again. Also confirmed: `done` matches no execution branch and returns "Action executed successfully" — a success-reporting no-op.

## 2. v2 transform stack

**Spaces.**
- **RAW**: virtual-screen physical px, origin (SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN) (signed; (0,0) here). The canonical space (§4).
- **VIEW**: per-capture downscale. Homogeneous affine VIEW→RAW: A_v = [[s,0,o_x],[0,s,o_y],[0,0,1]], p_raw = s·p_view + o, where o = capture-region origin (monitor rcMonitor top-left) and s = max(W_c,H_c)/1456 (=2560/1456=1.75824… here; s=1 if small). Inverse exists always (s>0).
- **CROP_k**: k-th nested zoom, rect (x_k,y_k,w_k,h_k) ⊂ RAW, displayed at scale d_k. CROP_k→RAW: p_raw = (x_k,y_k) + q/d_k. All rects kept as **floats server-side; round once, at execution** — this is what makes round-trips exact (A4).

**Ladder recurrence** (grid g×g on the crop, overbleed β, chosen cell (r,c)):

x_{k+1} = x_k + (c−β)·w_k/g,  w_{k+1} = (1+2β)·w_k/g  (y,h analogous; clamp to frame after).

**Closed form.** Let c₀=(W/16, H/9) be the master cell, ρ=(1+2β)/g, level-0 choice (R₀,C₀), sub-choices (r_j,c_j), j=1..k. Then the cell size at depth j is exactly c₀·ρ^j (since w_j = (1+2β)·c₀·ρ^{j−1} and s_j = w_j/g = c₀·ρ^j), and

**w_k = (1+2β)·c₀·ρ^{k−1}** (k≥1),  **x_k = c₀ₓ·[(C₀−β) + Σ_{j=1..k} (c_j−β)·ρ^j]** (y analogous).

Fuzz-verified against the iterative recurrence over 2000 random ladders, depth 1–4: max |Δ| = **4.5e−13** (float epsilon; formula exact).

**Click-error bound.** Assumptions: (i) the target point t lies inside the chosen cell at every level; (ii) click executes at cell center; (iii) no frame-edge clamping (interior); (iv) exact rendering. Then per-axis error ≤ half the depth-k cell:

**r_k = (c₀/2)·((1+2β)/g)^k**, radial worst case r_k·√2 for square cells (exact here: c₀=160×160). Convergence iff ρ<1 ⇔ **g > 1+2β** (g=5: ρ=0.28; g=7: ρ=0.20). The overbleed buys mis-selection tolerance: if the model picks a neighbor cell but t is within β·c_k of it, t remains inside the next crop and is recoverable — β trades convergence rate (1+2β numerator) for robustness margin β·c_k.

**r_k tables (computed, per-axis px; diag = ·√2):**

| Res | g | r₀ | r₁ | r₂ | r₃ | r₄ | min k: r_k≤2px |
|---|---|---|---|---|---|---|---|
| 1920×1080 | 5 | 60 | 16.8 | 4.70 | 1.32 | 0.37 | **3** |
| 1920×1080 | 7 | 60 | 12.0 | 2.40 | 0.48 | 0.10 | **3** |
| 2560×1440 (this) | 5 | 80 | 22.4 | 6.27 | 1.76 | 0.49 | **3** |
| 2560×1440 (this) | 7 | 80 | 16.0 | 3.20 | 0.64 | 0.13 | **3** |
| 3840×2160 | 5 | 120 | 33.6 | 9.41 | 2.63 | 0.74 | **4** |
| 3840×2160 | 7 | 120 | 24.0 | 4.80 | 0.96 | 0.19 | **3** |

Practical target test (radial bound vs half-size h of a 16-px icon, h=8): at 1440p g=5 needs k=3 (r₂·√2=8.87>8) while g=7 needs k=2 (4.53) — **g=7 saves one full zoom round trip for small targets and keeps 4K at k=3**. For 32–48 px targets, k=2 suffices at all listed resolutions/g.

**400px floor (2560×1440, g=5):**

| k | crop native px | upscale to 400 | native info px | shown px |
|---|---|---|---|---|
| 1 | 224.0 | 1.79× | 50,176 | 160,000 |
| 2 | 62.7 | 6.38× | 3,934 | 160,000 |
| 3 | 17.6 | 22.8× | 308 | 160,000 |
| 4 | 4.9 | 81.4× | 24 | 160,000 |

Native detail is exceeded already at **k=1** (224<400). Sampling-theory argument: bicubic interpolation is convolution with a fixed kernel; the output spectrum is contained in the source spectrum (small kernel sidelobes aside) — no energy is created above the source Nyquist frequency (0.5 cycles/native px). Upscaling relocates the same information onto more pixels: at k=2 the model pays for 160k px carrying 3.9k px of information (2.5% density); at k=3, 0.2%. Glyph strokes are 1–2 native px; at ≥6× they become smooth blobs — a VLM cannot "read" them better, only localize blob centroids. **Consequences**: (a) cap display upscale at ~3× (k=1: 1.79× fine; k=2: show at 3× = 188 px, 47 tokens, same information as 400px/213 tokens); (b) ladder depth beyond the k where c_k < ~2 native px is geometric theater — stop at k=2 and switch to the crosshair saccade, which magnifies from the RAW frame (true detail) rather than re-cropping an upscale.

## 3. Virtual-crosshair saccade protocol (aim-then-fire)

**Render**: server crops RAW (not VIEW, not cached-lossy) around candidate p: 128×96 RAW px, displayed at m=3× → 384×288 image (147 tokens), crosshair = 1-px lines with a 6-px central gap + 12-px ring so the point itself is never occluded. Response grammar (client): `CONFIRM` | `ABORT` | `MOVE <dir> <class>` with dir ∈ {N,NE,E,SE,S,SW,W,NW}, class ∈ {tiny,small,medium,large} — ≤5 tokens.

**Step vocabulary**: defined in **displayed-crop px** (the space the client actually perceives): tiny=2, small=8, medium=24, large=64 display px → at m=3: 0.67/2.67/8/21.3 RAW px. (The objective suggested VIEW px; I recommend display px because the client cannot be assumed to know m; the server owns the conversion. If VIEW px is kept for uniformity, divide by s·m: same math, worse ergonomics.) Coverage: large=64 display px = 21.3 RAW px; initial radius requirement R ≤ 64 display px is guaranteed by construction when the saccade follows DIRECT mode with median error ≤ 8 VIEW px (=14 RAW px = 42 display px < 64) or ladder k≥2 (r₂=6.3 RAW = 19 display px).

**Server rule (per axis)**: cap_a := large. On `MOVE`: step = min(requested, cap_a) per axis component; p ← p + step·dir; **if the direction's sign on axis a reverses vs. the last nonzero sign, cap_a ← max(tiny, cap_a/2) permanently** (anti-oscillation). Re-render from the same frame_id (deterministic; the world is re-checked at fire time by the staleness gate, §7). Terminate on CONFIRM/ABORT or N_max=6 corrections → return best p flagged low-confidence.

**Convergence theorem.** Assumptions: target within R display px of p₀ per axis; the client's reported direction is sign-correct per axis whenever that axis error exceeds a dead zone δ=1 display px (no magnitude accuracy assumed); server enforces the halving cap. Consider the pure server-scheduled variant (client contributes only signs; steps forced to d_i = R/2^{i+1}). Invariant: e_i ≤ 2d_i. Base: e₀ ≤ R = 2d₀. Step: moving by d_i in the correct direction gives e_{i+1} ≤ max(e_i − d_i, d_i − e_i) ≤ d_i = 2d_{i+1} (both cases use e_i ≤ 2d_i). Hence e_n ≤ R/2^n and e_n ≤ ε after **n = ⌈log₂(R/ε)⌉ rounds, +1 for CONFIRM = ⌈log₂(R/ε)⌉ + O(1)**. ∎ With client-chosen classes the cap makes worst case identical (caps decay at least as fast on reversals; between reversals monotone approach with bounded overshoot ≤ current cap) and the typical case faster, since a metrically-competent client jumps within σ_c of the target in round 1. Termination under oscillation: caps are monotone nonincreasing, strictly halve on every reversal, and floor at tiny → at most log₂(64/2)=5 reversals per axis before steps pin at 2 display px (0.67 RAW), after which either CONFIRM or N_max fires; total travel after the first reversal is ≤ Σ cap/2^i = 2·cap — no limit cycle.

**Expected rounds (stated noise model)**: initial pointing error per axis ~ N(0, σ²), σ = 10 VIEW px (range 5–15; = 17.6 RAW px at s=1.758); residual re-estimation noise on the 3× crop σ_c ≈ 2–5 display px (0.7–1.7 RAW px). Round 1: client issues the nearest class; residual ≈ max(σ_c, class-gap/2 ≈ 2–8 display px) ≈ 3–8 display px = 1–2.7 RAW px. Round 2: CONFIRM if residual within the client's dead zone against a ≥16-px target (P ≈ 0.8), else one tiny/small correction then CONFIRM. **E[rounds] ≈ 2.2–2.5 including CONFIRM** (~350–650 tokens); worst case 6 = ⌈log₂(64/2)⌉+1, matching N_max.

## 4. Direct-coordinate mode, DPI, multi-monitor

**VIEW→RAW**: x_raw = round(o_x + s·x_view). The client can only express integer VIEW px, so representable RAW points form a lattice of pitch s: quantization ≤ s/2 = **0.879 RAW px measured-s**; with model pointing error e_model (VIEW px), total error ≤ **0.5·s + s·e_model**. Exhaustive check over all 1456 columns: VIEW→RAW→VIEW round-trips with 0 error (round∘scale is a bijection onto the lattice for s>1). For s≤1 (small screens) error ≤ 0.5 px. Optional refinement: accept fractional VIEW coords ("x": 711.5) — eliminates the 0.5·s term at zero protocol cost.

**Canonical space (decision): RAW physical px in virtual-screen coordinates, signed.** Justification: (a) `SetCursorPos`/`GetCursorPos` operate in it natively including negative origins (pyautogui source, lines 335–369); (b) it is DPI-invariant — logical px are ambiguous under mixed per-monitor scaling, physical px are not; (c) mss monitor rects and `GetMonitorInfoW.rcMonitor` are physical under a PMv2 process (verified consistent here); (d) it round-trips to capture buffers exactly (mss grabs by physical rect). Every observation carries `{space:"virtual_raw", origin:[o_x,o_y], scale:s, monitor_id}`; every action accepts either `{raw:[x,y]}` or `{view:[x,y], frame_id}` — the server never guesses the space. v2 must call `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` at startup **before any capture/injection** (returned true on this machine); pyautogui's legacy `SetProcessDPIAware()` (system-aware) is correct only for the primary/system DPI and mis-scales metrics on mixed-DPI secondaries. Note the latent POC trap measured in source: capture is primary-only (`all_screens=False`) while `SetCursorPos` is virtual-screen-wide — the POC can click monitors it cannot see; on multi-monitor rigs with a negative-origin left monitor, naive "(0,0) is top-left of the screenshot" breaks (screenshot origin = primary origin, not virtual origin; with `all_screens=True` PIL grabs the virtual box and o = (SM_X, SM_Y)).

**Wheel-normalization footnote**: if v2 ever uses `SendInput` MOUSEEVENTF_ABSOLUTE, the correct mapping is nx = round(x·65535/(SM_CX−1)) (granularity 2560/65536 = 0.04 px, subpixel); pyautogui's `65536*x//width + 1` variant is biased ≤1 px but currently unreachable (no MOVE flag). Recommendation stays SetCursorPos (integer-exact) + SendInput button/wheel events without coordinates.

## 5. Calibration probe ("grounding exam")

Generated, reproducible (seed=42, canvas 1456×819 = VIEW of this machine, margin 60, min pairwise separation 120, 12 targets, palette/sizes fixed in `gen_probes.py`; ground truth in `probe_truth.json`):
- **P1 direct exam**: 12 black 13-px crosshairs with 2-px colored center dots and numbered badges offset (+18,−18). Query: "report center (x,y) of each id, JSON." → 12 error samples in one round trip. Score: median radial error in VIEW px.
- **P2 SoM exam**: same 12 positions, 4 shape types × 7 sizes (16–48 px) with id badges, plus an 8-icon row of 16–48 px boxed glyphs labeled A–H. Queries (6): "id of the red triangle", "id nearest top-right corner", "letter of the smallest icon in the bottom row", etc. Score: id accuracy (referent→id binding, no coordinates needed).
- **P3 grid exam**: P1 targets under the POC-style 16×9 labeled grid. Query: "grid cell of each id." Score: cell accuracy (ground truth includes e.g. id2=(111,341)→D2; note id2 sits 2 px from the D2 left boundary at x=91 — boundary-straddling cases are deliberately present).

**Protocol**: 1 round trip (P1+P3 batched, 2 images ≈ 3180 tokens) or 2 (P2 added when SoM tier is a candidate). **Tier selection**: median direct error ≤ **8 VIEW px** → DIRECT (+saccade confirm for targets < 40 raw px); elif SoM accuracy ≥ **90%** (≥11/12; prefer 24 queries: P(pass | true acc 0.75) drops from 15.8% to ~1%) → SOM; elif grid-cell accuracy ≥ 90% → GRID_LADDER; else GRID_LADDER with mandatory saccade confirm on every click. **Threshold justification** from UI hit-target statistics (16–48 px: Win11 caption buttons ≈46×32, taskbar icons 24–32, checkboxes/links 16–20): model radial error as Rayleigh(σ); median m=1.1774σ. m=8 VIEW px → σ=6.79 → P(hit) = 1−exp(−h²/2σ²): 48-px target (h=13.65 VIEW) **87%**, 32-px (9.1) 59%, 16-px (4.55) 20%. So m=8 makes DIRECT reliable stand-alone only for ≥40 px targets — exactly why the tier is DIRECT+confirm, with the saccade absorbing the 16–32 px tail (§3 converges from R=64 display px ≫ residuals). A stricter m≤4 would allow confirm-free DIRECT for ≥32 px, at the cost of demoting most current VLMs to ladder — measurable per-client by this exam, which is the point.

## 6. Scroll semantics

**Exact meaning today**: `pyautogui.scroll(n)` on Windows = `mouse_event(MOUSEEVENTF_WHEEL, dwData=n)` — n is raw **wheel-delta units**; WHEEL_DELTA=120 = one notch; classic controls scroll wheelScrollLines (**3 measured**) text lines per notch; the POC's `scroll(±int(H·0.5))` = ±720 dwData at 1440p = exactly 6 notches ≈ 18 lines — not "50% of screen height" (and 540 at 1080p = 4.5 notches, dropped remainder in per-message-flooring apps). **Cross-platform break (from venv sources)**: the same call is 6 notches on Windows, **720 lines** on macOS (kCGScrollEventUnitLine, ±10-line chunks), **720 detents** on X11 (button 4/5 presses) — a 120× semantic discontinuity; macOS "lines" and X11 detents are further reinterpreted by inertial/acceleration layers (uncertainty flagged: exact per-app multipliers unverifiable here). **Why pixel-exact wheel scrolling is ill-posed**: the notch→px mapping is chosen by each recipient (browsers ≈100–120 px/notch, editors = 3 lines × font-dependent line height, some apps zoom on wheel) and is not observable server-side without app-specific state; the server controls only dwData. **Ranking for v2**: (1) UIA `ScrollPattern.SetScrollPercent` — deterministic 0–100% with viewport size exposed (`VerticalViewSize`), availability + current % **verified read-only on Win11 Notepad on this machine** (59.236%, view 2.313%); (2) keyboard PageDown/PageUp/Home/End — viewport-quantized, near-universal in documents/lists; (3) wheel in **integer notches** (API: `scroll(notches)`; Win dwData=120n, mac 3n lines, X11 n detents) as the honest coarse fallback. Every scroll of any kind is followed by re-observation — never assume a scroll landed anywhere specific.

## 7. Content-addressed staleness

**Spec**: every observation returns `frame_id` (12-hex of SHA-1 over the 256 dHash bits ‖ monotonic counter) + capture time. Every action call must name `target_frame_id`. Server pipeline at fire time: recapture (37–45 ms) → 16×16 dHash (4.4 ms) → hamming vs. the named frame. ≤ τ → execute; > τ → refuse with `STALE_FRAME` + fresh observation. Measured cost ≈ **42–50 ms per action** — negligible vs. the 234 ms full observation pipeline. **Threshold (chosen: masking + fixed τ, justified)**: mask the taskbar strip (rcWork gives it deterministically: y ≥ 1392 here) plus an optional per-session dynamic mask (cells flipping in >30% of idle frames — deterministic, no ML), then **τ = 8/256 bits**. Justification from measurement: idle drift = 0–6 bits unmasked / 3 bits masked over 2 s (clock tick + stray animation), so τ=8 sits ≈2.7× above measured masked noise, while a genuine UI change spans ≥2×2 of the 16×16 cells (each cell = 160×90 px) and flips ≥10–16 gradient bits. 8×8 dHash is rejected on evidence: it measured **0 bits changed even at 2 s** on a live desktop — too coarse to notice small dialogs at all. Residual risk: full-screen video defeats content addressing (mask grows to cover it → hash goes blind there); fall back to wall-clock TTL (keep 60 s) as a second gate — both gates, not either.

## 8. Token cost model

Anthropic-class: tokens ≈ w·h/750, max useful edge ~1568 (larger inputs are provider-downscaled — keep VIEW ≤1456 so what the model sees is exactly what the server measures). Provider variance flagged: OpenAI high-detail ≈ 85 + 170/(512² tile) → 1456×819 (prescaled to ≤2048/768-short-side = 1365×768) = 3×2 tiles = 1105 tok; Gemini ≈ 258/tile of 768² (≈4 tiles ≈ 1032) — both approximate, not load-bearing.

| Artifact | Size | Tokens (Anthropic) | Bytes (measured/est) |
|---|---|---|---|
| Full VIEW frame | 1456×819 | **1590** | 110 KB webp80 (measured) |
| Zoom crop at 400 floor | 400×400 | 213 | ~15–25 KB |
| k=1 crop at native (no floor) | 224×224 | 67 | — |
| k=2 crop at 3× native | 188×188 | 47 | — |
| Crosshair saccade crop | 384×288 | 147 | — |
| SoM frame + 40-elem legend | 1456×819 + text | ~1990 | — |
| a11y text dump, 60 elements | text only | ~900 | ~3.6 KB |
| Saccade reply / action result | text | 5–30 | — |

**Representative 3-click task** (initial observe + 3 × [aim + click + verify-observe]):

| Tier | Image round trips | Total tokens (approx) |
|---|---|---|
| Grid ladder, k=2 avg | 13 (4 frames + 6 zooms) | 4·1590 + 6·213 + ~300 text ≈ **7.9k** |
| SoM element-id | 7 (4 frames) | 4·1990 + ~100 ≈ **8.1k** |
| Direct + saccade confirm | 10 (4 frames + 3 crops) | 4·1590 + 3·(147+30) + ~100 ≈ **7.0k** |
| Direct, no confirm (grounding-strong VLM) | 7 | 4·1590 + ~100 ≈ **6.5k** |
| a11y-text-only | 0 images, 7 calls | 4·900 + ~100 ≈ **3.7k** |

Conclusions: (a) **frames dominate** — the biggest lever is fewer/cheaper observations (a11y text, or delta-masked re-observation), not smaller crops; (b) a11y-text is ~2× cheaper than any visual tier and is the right default for coordinate-blind text LLMs (A2) when targets exist in the UIA tree; (c) SoM's token cost ≈ grid ladder but with half the round trips (latency win), worth it only if the exam shows ≥90% id binding; (d) the 400px floor triples k≥2 crop cost for zero information gain — replace with ≤3× display scaling (§2).

# Verified-working (on THIS machine)

- PMv2 awareness settable per-process (`SetProcessDpiAwarenessContext(-4)` → true); physical metrics: 1 monitor, (0,0,2560,1440), eff. DPI 96, raw DPI 108, 59 Hz, taskbar 48 px, wheelScrollLines=3, virtual screen = primary.
- pyautogui: import-time `SetProcessDPIAware()` (win module lines 16–19); clicks = SetCursorPos + coordinate-ignoring mouse_event; `scroll(n)` = raw dwData; screenshot = primary-only ImageGrab; ASCII-only keyboard with silent skip of unmapped chars.
- POC click math T3/T6 exact for the rect stored (0.0 px truncation error at this resolution, 144/144 cells); scale_factor provably unused in click paths.
- Zoom-while-zoomed misroute reproduced in exact arithmetic: sub-label C3 while zoomed at E8 → crop (288,288,512,512) instead of (1168.6,688.6,1231.4,751.4); center off by 861.6 px; silent for all 25 sub-labels.
- Closed-form ladder composition ≡ iterative recurrence to 4.5e−13 over 2000 random depth-1..4 ladders; VIEW↔RAW round-trip 0-error over all 1456 columns at s=1.7582.
- Capture+dHash staleness check 42–50 ms (10-iter benchmark); idle drift 0–6/256 bits (2 s), 3/256 taskbar-masked; POC observation pipeline 234 ms.
- WEBP q100 cache proven lossy on a real frame (84.03% pixels changed, max Δ133); WEBP lossless is smaller (365 KB) than q100 (534 KB).
- UIA read-only on Win11 Notepad: ScrollPattern/TextPattern/ValuePattern available; VerticalScrollPercent/ViewSize readable; app launched and killed cleanly (PID 23992, verified terminated).
- 3 reproducible probe images + ground-truth JSON generated (seed 42, parameters in `gen_probes.py`).

# Dead ends and failures

- **8×8 dHash is useless for this purpose**: 0/64 bits changed across 2 s on a live desktop — it cannot even see the drift that 16×16 sees (6/256), so it would miss small dialogs. Evidence-based rejection; use 16×16.
- **Mixed-DPI and negative-origin claims are analytically derived, not machine-verified**: this box has one monitor at 100% scale (eff DPI 96 = raw scale 1.0), so DPI virtualization and negative virtual origins produce no observable differences here. Flagged, not silently assumed.
- **macOS/Linux scroll**: venv source gives exact injected units (lines / detents) but per-app pixel outcomes and macOS inertial post-processing are unverifiable from this machine — ranking for those OSes carries stated uncertainty.
- **OpenAI/Gemini token formulas** are approximations from provider docs knowledge; only the Anthropic w·h/750 model is used for load-bearing numbers.
- **Notepad probe wrinkle**: Win11 Notepad restored a prior session (VerticalViewSize 2.3% — long document), so scroll percents are from live personal state; only numeric scroll metrics were read and reported, no content. Also `mss.mss()` emits a DeprecationWarning (use `mss.MSS`) — noted for v2 pinning.
- **pywinauto COM/STA quirk not exercised**: I deliberately used `uiautomation` in a fresh subprocess (no warning observed); the known 'Revert to STA' interaction when co-importing pywinauto+comtypes remains for the UIA-focused agent to characterize.
- **Icon-row placement in P2** overlaps the y-range where a taskbar would sit in a real screenshot (y=779 of 819); harmless on synthetic canvas, but real-screen exams should keep 60 px clear of rcWork boundaries — parameter noted in gen_probes.py.

# Design recommendation for v2

1. **One canonical space**: virtual-screen RAW physical px (signed ints), pinned by PMv2 awareness at startup. Every image reply carries `{frame_id, space, origin, scale, monitor_id}`; every action names its space and `target_frame_id`. Keep all crop rects as floats server-side; round exactly once at `SetCursorPos`. Error budget: quantization ≤ 0.5s (0.88 px here) + s·e_model.
2. **Zoom ladder fixes**: parse labels against the CURRENT level's grid (state machine keyed by frame_id kills the ambiguity structurally — a label is only valid with the frame that displayed it); crop from a **lossless** cache (WEBP lossless — measured smaller than the current broken q100 — or RAM numpy); make sub-grid label alphabet disjoint from master (e.g. master `A1..I16`, sub `z1..z25` or two-letter) as defense in depth; auto-reset zoom after any executed action. Use **g=7** sub-grid (k=2 covers 16-px targets at ≤1440p; 4K needs k=3 not 4); replace the 400px floor with ≤3× display upscale; cap ladder at k=2 and hand off to the saccade.
3. **Saccade confirm** (§3) as the universal precision layer: 147-token crop, ≤5-token replies, provable ⌈log₂(R/ε)⌉+O(1) rounds, permanent step-cap halving on reversal, N_max=6. Require it for any click on targets < 40 raw px in DIRECT tier and after ladder k=2 in GRID tier when the target half-size < r_k√2.
4. **Tier selection by the grounding exam** (§5) at session start: DIRECT / SOM / GRID_LADDER via median-error and accuracy gates (8 VIEW px; 90%); re-run on model change. 1–2 round trips, ~3.2k tokens.
5. **Scroll**: expose `scroll(notches:int)` (Win dwData=120n; mac lines=3n; X11 n detents), `scroll_to_percent(element, pct)` via UIA ScrollPattern when available, and PageDown/End as the document-navigation primitive; mandatory re-observe after every scroll.
6. **Staleness**: frame_id + 16×16 dHash gate (τ=8 masked) on every action, plus 60 s TTL as the second gate; 42–50 ms cost.
7. **Token economy**: a11y-text-first for text-only clients (≈2× cheaper end-to-end); frames are the cost center — offer region re-observation (crop of changed cells from the dHash diff, deterministic) instead of full frames on verify steps.

# Open questions

1. **Mixed-DPI ground truth** (A4): needs a ≥2-monitor rig with different scale factors to verify that PMv2 + mss physical rects + SetCursorPos agree on secondaries and negative origins; my math says yes, my hardware can't say.
2. **Boundary question for the tier ladder**: Windows.Media.Ocr (built-in OCR) is an ML model — excluded from my design per A1, but the a11y-text tier's coverage gaps (Chromium without accessibility flags, games, RDP) have no deterministic fallback for *reading* pixels; is UIA TextPattern (verified available on Notepad) considered sufficient, or does the standard need an explicit "no text channel" degraded mode?
3. **Cursor in captures**: neither ImageGrab nor mss composites the cursor. Drawing a synthetic cursor at GetCursorPos into observations is deterministic and cheap — should frame_id hash include it or exclude it (it moves without UI meaning; I lean exclude-from-hash, include-in-image)?
4. **dHash τ under real workloads**: my drift numbers come from an idle desktop; a browser with ads/video will need the dynamic mask — the 30%-flip idle-calibration heuristic needs a session-length study.
5. **Saccade vocabulary units**: I specified display-crop px against the objective's VIEW-px suggestion (client shouldn't need to know magnification); needs a cross-agent decision since it touches the shared protocol schema.
6. **Non-16:9 and portrait monitors**: master 16×9 grid gives non-square cells (e.g. 1920×1200 → 120×133 px); r_k math holds per-axis but the "square cell" diagonal shortcut doesn't; consider deriving grid dims from aspect (round(16·AR):9) at capture time.

Artifacts: `probe_display.py`, `bench_hash.py`, `gen_probes.py`, `verify_transforms.py`, `probe_uia_scroll.py`, `probe_P1_direct.png`, `probe_P2_som.png`, `probe_P3_grid.png`, `probe_truth.json` — all under `C:/Users/Uzair/AppData/Local/Temp/claude/D--Dev-Uzair-CU-MCP/c41765ad-f80e-4fb4-962a-bb0449280d24/scratchpad/agent3-geometry/`.