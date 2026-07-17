# Agent 5 — Adversarial Cross-Reference Report

Ground truth independently verified before attacking: I read `D:/Dev/Uzair/CU_MCP/agent.py` (582 lines) in full and spot-checked every load-bearing venv source citation: `pyautogui/_pyautogui_win.py:16-19` (`SetProcessDPIAware()` at import — confirmed), `:466-500` (`mouse_event` without `MOUSEEVENTF_MOVE|ABSOLUTE`, the `65536*x//width+1` dead code — confirmed), `:507-539` (scroll = raw dwData passthrough, x/y clamped to primary — confirmed), `uiautomation.py:66` (`RawViewWalker` — confirmed), `:2958` (`SetProcessDpiAwareness(PerMonitorDpiAware)` at import — confirmed), `pyscreeze/__init__.py:538` (`ImageGrab.grab(all_screens=False)` — confirmed). All agent.py line citations by Reports 3/4 (185, 437, 462-464, 505-506, 547, 553, 560, 565-571) check out exactly. The zoom-while-zoomed misroute, zoom-survives-click, `done` no-op, and 15s-comment/60s-code mismatch are all real.

---

## (a) Contradiction table

| # | Finding | Reports involved | Resolution |
|---|---|---|---|
| 1 | **VIEW dimensions / full-frame tokens: 1456×816 → "1,584 tok" vs 1456×819 → 1,590 tok** | R1 vs R2/R3/R4 | **R1 is wrong.** agent.py: `new_h = int(1440/(2560/1456))` = int(1440·1456/2560) = int(819.0) = **819** exactly (1440/2560 = 0.5625; 0.5625·1456 = 819.0). R1's baseline comparison ("S3 ~2k vs screenshot ~1.6k") survives; the dims/token figure does not. |
| 2 | **mss capture latency: 96–98 ms (R2) vs 37.75 ms (R3) vs 33.6–35.2 ms (R4)** | R2 vs R3, R4 | **R2's figure is mislabeled.** R3 and R4 independently agree at ~34–38 ms for the raw grab; R2's 96–98 ms almost certainly includes BGRA→PIL conversion and/or PNG encode inside the timed region. ~3× error. Doesn't change any design decision, but R2's "capture cost" must not be quoted as mss cost. |
| 3 | **Interactive-element count on the SAME Electron window (rect −7,0,1287,1399): 144 (R1) vs 68 GT (R2)** | R1 vs R2 | **Definitional, not factual — but dangerous.** R1 counts pattern-bearing elements broadly; R2 whitelists 13 control types + enabled + not-offscreen + clipped. A 2.1× disagreement on "what is interactive" between the two layers that the fusion design merges. UNRESOLVED until one canonical interactive predicate is specified (blocks the Element Map). |
| 4 | **Tree view used for R2's ground truth** | R1 vs R2 | R1 proved (source line 66, I verified) that the `uiautomation` package walks the **raw view**: 587 raw vs 352 control-view on this window. R2's `WalkControl` count of 570 ≈ raw view ⇒ **R2's GT was built on the inflated raw tree.** The phantom finding survives (pixel-verified), but R2's denominators (68/62 GT) are not comparable to R1's control-view numbers. Redo GT on control view for v2 calibration. |
| 5 | **UIA rect trustworthiness: "occlusion is the only lie" (R1) vs "23% of leaf interactive rects are phantoms" (R2)** | R1 vs R2 | **R2 wins — pixel evidence.** R1's "two mandatory guards" are incomplete: hit-testing catches occlusion and *some* phantoms (collapsed-sidebar rects containing other content) but not hover-only affordances that ARE hit-testable in the tree. v2 needs a third guard (visibility check). R1's headline verdict must be amended. |
| 6 | **UIA timing: 15–142 ms (R1) vs 125 ms/82 elems (R4) vs 255–538 ms (R2)** | R1, R2, R4 | Not a contradiction — **method difference that proves R1's architectural point**: bulk `BuildUpdatedCache` vs live per-node property reads is a 5–20× spread. Resolution: v2 must use bulk cache; treat R2/R4 walk timings as the anti-pattern's cost. |
| 7 | **pyautogui failsafe default: "FAILSAFE_POINTS = [(0,0)] only — one corner"** | R4 vs source | **R4 is wrong.** `__init__.py:2169-2171` (verified by me): `FAILSAFE_POINTS.extend([(0,_bottom-1),(_right-1,0),(_right-1,_bottom-1)])` — the default is **all four corners of the primary monitor**. R4's real point (primary-only, wrong on multi-monitor) stands; the stated default doesn't. |
| 8 | **DPI awareness of the probing process differed across experiments** | R1, R2, R3, R4 | R1 probed at 0/1/2; R2 ran PMv2(−4) *or* PM-v1 (depending on whether `uiautomation`'s import-time setter fired first — R2 never states import order); R3 PMv2; R4 0→1. **All produced identical geometry** — consistent only because the machine is 100%/single-monitor where every awareness mode is the identity. Resolved as consistent-but-vacuous; none of these numbers transfer to scaled rigs. |
| 9 | **R2 internal: "~3–4 chars/mark ≈ 495 tokens"** | R2 self | Arithmetic slip in prose: own data is 1,981 chars/150 marks = **13.2 chars/mark = 3.3 tokens/mark**. Totals (495 tok) correct; per-mark unit wrong (chars↔tokens confusion). |
| 10 | **"a11y text is ~2× cheaper than any visual tier" (R3) vs R1's measured dense-screen costs** | R3 vs R1 | Both right in their scope, jointly misleading: R3's 900 tok assumes ~60 elements; R1 measured 2,061 (Electron), 3,956 (Explorer), 10,547 (heavy page). A 100-element list ≈ 1.4k tok (see math below) — near frame parity, and dense screens **exceed** the frame. Resolution: cheapness claim holds only under scoping/pagination; must be stated conditionally. |
| 11 | **Tool surfaces conflict**: `read_screen`/`act(id)` (R1) vs `click(mark=N)` (R2) vs raw/view+frame_id actions (R3) vs `observe/act/inspect/read_text/session`, Target=point\|grid\|element (R4, no `mark` kind, no saccade verbs) | all four | UNRESOLVED as written — four incompatible schemas. Adjudicated below: R4's surface wins, Target extended with `mark`, all non-point targets frame-bound per R3, saccade added as an `observe` mode. |
| 12 | **Staleness mechanism**: UIA re-snapshot + RuntimeId diff (R1) vs dHash frame gate + TTL (R3) vs post-action settle+diff (R4) | R1, R3, R4 | Three overlapping gates, never reconciled. Resolution (adjudicated): dHash gate for pixel-space targets (point/grid/mark), UIA re-resolve for element targets, R4's diff for *post*-action verification. All three, each in its lane. |
| 13 | **Cursor overlay vs frame hash** | R3 vs R4 | Latent integration bug nobody caught: R4 wants a synthetic cursor drawn into every capture; R3's frame_id = dHash of the frame. If the hash is computed on the overlaid image, every cursor move flips bits → spurious `STALE_FRAME`. R3 even leans "exclude from hash" without noticing R4's overlay forces the ordering. Resolution: hash the pre-overlay buffer; overlay only the shipped image. |
| 14 | **mss BGRA vs PIL RGB channel order** | none | **No report addresses it.** R4 benchmarked "mss.grab + PIL frombytes" — done naively that yields red/blue-swapped images; R2's CV is grayscale-dominated (immaterial) but its color-dependent probes ("red triangle" exam in R3's P2, overlay chip colors) would break. Unexamined hazard; must be pinned in the capture module (`frombytes('RGB', size, bgra, 'raw', 'BGRX')`). |
| 15 | **comtypes STA/MTA / pywinauto "Revert to STA"** | none | All four agents *deliberately avoided* the hazard (fresh single-threaded processes, no pywinauto). Zero empirical characterization of the one threading regime v2 will actually run in (long-lived FastMCP async server). Consistent avoidance ≠ evidence of safety. UNRESOLVED, blocking. |
| 16 | **R4's "full 2560×1440 PNG = 4,915 tokens"** | R4 vs R3 | Formula applied past the provider cap: R3 correctly notes >1568-edge images get provider-downscaled, so nobody ever pays 4,915. Not wrong arithmetic (3,686,400/750 = 4,915.2), but a number that can't occur in production; don't budget with it. |

---

## (b) Axiom-violation audit

- **A1 (no server-side ML): PASS, no violations found.** R1: pure UIA property reads. R2: canny/MSER/adaptive-threshold/gradient/posterize + PIL — all classical; explicitly did **not** adopt `Windows.Media.Ocr`. R3: pure math, dHash (not ML). R4: Win32 APIs, struct marshaling. Bicubic resampling and dHash are deterministic signal processing, not models. **However:** three of four reports (R1 OQ7, R2 OQ2, R3 OQ2) independently escalate the Windows-built-in-OCR boundary question — that's not a violation, it's a governance hole. My ruling recommendation: **exclude it** (it is an ML model shipped by the OS; A1 says no server-side ML, not "no ML we didn't train"); canvas fallback = ship pixels to the client VLLM.
- **A2 (serve text-only → grounding VLLM): one silent gap, no design violation.** Every precision mechanism proposed for weak-perception situations requires vision: R2's SoM legend without pixels is "anchors with no semantics" (R2 admits it), R3's saccade requires the client to read a crop. Therefore **text-only client × a11y-dead surface (canvas, game, RDP) has NO perception path in any of the four designs** — the degraded mode is simply undefined. Also, R2's "13px chips legible for a Claude-class VLLM" quietly calibrates the SoM tier to a strong VLLM; acceptable only because R3's grounding exam gates the tier — the two must ship together.
- **A3: PASS** everywhere (server-side state, frame_id/view_id/mark maps).
- **A4: NOT VIOLATED but NOT SATISFIED.** Every coordinate claim in all four reports was made on a rig where logical px ≡ physical px (100%, one monitor). All DPI/multi-monitor content is source-derived analysis. All four say so honestly. A4 sign-off is hardware-blocked.
- **A6: PASS with two demerits** — R1's 1,584 figure (wrong dims) and R4's 4,915 figure (beyond provider cap) are the only unmeasured/misapplied token numbers.

---

## (c) Independent recomputation

**(1) Zoom error bound, 16×9 master, g=5, β=0.2.** Cell is square at all three resolutions: 1920/16 = 120 = 1080/9; 2560/16 = 160 = 1440/9; 3840/16 = 240 = 2160/9. Contraction ρ = (1+2β)/g = 1.4/5 = **0.28**. Per-axis bound r_k = (c₀/2)·ρᵏ:

- 1080p: r₀ = 60. r₁ = 60×0.28 = **16.8**. r₂ = 16.8×0.28 = 4.2 + 0.504 = **4.704**. r₃ = 4.704×0.28 = 1.176 + 0.14112 = **1.31712** ≤ 2 → **min k = 3**.
- 1440p: r₀ = 80. r₁ = 80×0.28 = **22.4**. r₂ = 22.4×0.28 = 5.6 + 0.672 = **6.272**. r₃ = 6.272×0.28 = 1.568 + 0.18816 = **1.75616** ≤ 2 → **min k = 3**.
- 4K: r₀ = 120. r₁ = 120×0.28 = **33.6**. r₂ = 33.6×0.28 = 8.4 + 1.008 = **9.408**. r₃ = 9.408×0.28 = 2.352 + 0.28224 = **2.63424** > 2. r₄ = 2.63424×0.28 = 0.6585 + 0.0790272 = **0.7375872** → **min k = 4**.

**Report 3's table is exactly right** (also its g=7 column: ρ = 1.4/7 = 0.2; 1440p: 16 / 3.2 / 0.64 ✓). I also re-derived its bug example: master E8 = (row 4, col 7) → cell (1120,640)–(1280,800), pad 32 → crop (1088,608,1312,832) ✓; nested C3 center (1200,720) vs master-C3 center (400,400): √(800² + 320²) = √(640000+102400) = √742400 = **861.63 px** ✓.

**(2) Direct-coordinate rounding at 2560×1440, 1456 view.** s = 2560/1456: 1456×1.75 = 2548; remainder 12; 12/1456 = 0.0082418; **s = 1.7582418**. Worst-case quantization = s/2 = **0.8791 px**. Report 3's 0.879/0.88 ✓. (And VIEW height: 0.5625×1456 = 819.0 exact — the 819-vs-816 tiebreaker against R1.)

**(3) Token figures.**
- Full frame 1456×819: 1456×819 = 1456×800 + 1456×19 = 1,164,800 + 27,664 = 1,192,464; /750 = **1,589.95 ≈ 1,590**. R2/R3/R4 correct; **R1's 1,584 wrong** (from 816: 1456×816 = 1,188,096; /750 = 1,584.1).
- Zoom crop at the 400px floor: 400×400 = 160,000; /750 = **213.3 ≈ 213** ✓. Native k=1 crop: (1+0.4)×160 = 224; 224² = 50,176; /750 = **66.9 ≈ 67** ✓. k=2 crop 224/5×1.4 = 62.72 native, at 3× = 188; 188² = 35,344; /750 = **47.1 ≈ 47** ✓ (R3's whole floor-vs-3× argument recomputes clean).
- 100-element a11y list: R1's measured S3 density = 8,245 chars / 150 lines = **54.97 chars/line**; 100 lines → 5,497 chars; /4 = **≈1,374 tokens**. Cross-check vs R3's estimator (15 tok/elem → 1,500): consistent. **Consequence both reports under-stress: a 100-element window costs ~86% of a full frame** — a11y text is only "2× cheaper" when filtered scope keeps element counts near ~60.
- R3's 3-click task sums re-verified: 4×1590+6×213+300 = 6,360+1,278+300 = 7,938 ✓; 4×1990+100 = 8,060 ✓; 4×1590+3×177+100 = 6,991 ✓; 4×900+100 = 3,700 ✓.

---

## (d) Risk register — top 10 for v2

| # | Risk | Evidence | Mitigation |
|---|---|---|---|
| 1 | **A4 unproven off this rig**: every coordinate result was captured at 100%/1 monitor where all DPI modes coincide; mixed-DPI/negative-origin behavior is analytic only | All four reports' dead-ends sections | Mixed-DPI 2-monitor rig test is the Phase-2 gate; every frame carries `{space, origin, scale, monitor_id}`; refuse actions when awareness ≠ PMv2 |
| 2 | **Import-order DPI trap**: `pyautogui`→system-aware, `uiautomation`→PM-v1, first-setter-wins; agent.py's current order locks system-aware | R1 probe + my source verification | `SetProcessDpiAwarenessContext(-4)` as literal first statement; startup assertion of awareness after all imports; CI check |
| 3 | **UIA phantom rects** (~23% of Electron leaf interactive) poison the Element Map and silently swallow CV gap-filler marks | R2 pixel-verified crops | Visibility gate: center hit-test chain match + Z-aware merge; demote unverified rects to "unconfirmed" flag |
| 4 | **COM threading under FastMCP async unexercised** (STA/MTA, pywinauto revert-to-STA) — all agents dodged it | R1 OQ5, R3/R4 dead-ends | Dedicated MTA UIA worker thread with a request queue; ban pywinauto; characterize before the server skeleton freezes |
| 5 | **Token blowup on dense surfaces**: 10.5k viewport-filtered heavy page, 3.9k Explorer, ~1.4k per 100 elements | R1 measured; my recompute | Per-window default scope, dataitem roll-ups, pagination, 150-mark cap, region re-observe from dHash diff |
| 6 | **Zoom/label state-machine bug class** (proven 861.6 px silent misroute; zoom-survives-click) | R3 arithmetic, verified in agent.py by me | Labels valid only with their issuing `frame_id`; disjoint sub-grid alphabet; auto-reset zoom after any executed action |
| 7 | **Virtualized lists**: tree shows 44 of 4,850 items | R1 Explorer probe | Emit `+N virtualized (scrollable)` annotation; ScrollPattern percent navigation; never claim completeness |
| 8 | **Hover-only/transient UI invisible to every passive layer** (UIA phantom subset + CV can't see it by definition) | R2 miss analysis | Gated active-probe tier (hover + frame-diff, cursor-shape oracle — R4 proved shape reads); explicitly out of scope for passive perception |
| 9 | **Text injection fidelity**: pyautogui silently drops all non-ASCII; clipboard path races user in ~15 ms window | R4 source citations (verified) + live clipboard roundtrip | Own SendInput KEYEVENTF_UNICODE module (structs proven); clipboard census+save/verify/restore for bulk; never pyautogui.write |
| 10 | **Staleness gate integration**: cursor overlay vs dHash ordering (contradiction #13); video regions blind the hash | R3+R4 designs collide | Hash pre-overlay buffer; taskbar + dynamic masks; TTL as second gate; UIA re-resolve for element targets |

---

## (e) Adjudicated v2 architecture (one page, winners picked)

**Bootstrap:** `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` first line; then imports; assert awareness; dedicated MTA UIA worker thread (risk #4 characterization is a prerequisite). Canonical space: **signed virtual-screen physical px** (R3 wins). Raw cache: RAM numpy or WEBP-lossless (R3/R4 agree; q100 is proven lossy). Capture: mss per-monitor, BGRX-correct conversion, no stitching (R4 wins).

**Perception (layered, one Element Map):**
- **L0** window census: EnumWindows + Z-order (0.8 ms).
- **L1** UIA bulk snapshot per target window: `BuildUpdatedCache`, **control view**, 22 cached props (R1's method wins outright — 15–142 ms). Entries get durable IDs `e#` keyed RuntimeId (99.7% stable) + hash/ordinal fallback. **Visibility gate before admission**: center hit-test ancestor match (occlusion + gross phantoms); failures flagged, not listed as targets.
- **L2** CV gap-filler: canny dual-level only, on the 1456 frame, 13–16 ms (R2 wins; MSER/quant/gradient/adaptive are dead). Marks emitted **only where the pixel is not owned by a visible L1 rect** (Z-aware, else phantom-poisoning). IDs `m#` are per-frame nonces. Anchors, never extents.
- **L3** frame render: S3-style indexed text (all tiers) + numbered overlay image (VLLM tiers), both from the same map; `frame_id` = dHash-derived, pre-overlay.
- **L4** precision: zoom ladder **g=7, cap k=2, ≤3× display upscale (no 400px floor)**, then **crosshair saccade** (R3 wins all three calls; step units = display px, server owns conversion).

**Client tiers (A2), selected by R3's grounding exam at session start:** T0 text-only → text map + element actions only; T1 VLLM → overlay + marks + ladder; T2 grounding VLLM → direct coords, saccade confirm mandatory for targets < 40 px. Declared degraded mode: T0 × a11y-dead surface = refuse with diagnosis (no OCR per A1 ruling above).

**Interaction (R4's surface wins, extended):** `observe / act / inspect / read_text / session`; `Target = element(e#) | mark(m#,frame_id) | grid(label,frame_id) | point(raw|view,frame_id)`. Fallback ladder per act: UIA pattern (if verb-mapped & re-resolved) → synthetic input at rect center with pre-click hit-test guard → saccade-confirmed point. Injection backend: own SendInput module; SetCursorPos for moves; pyautogui demoted to nothing load-bearing.

**Verification loop:** every act passes the fire-time gate (recapture + 16×16 dHash τ=8 masked, 42–50 ms; element targets additionally re-resolve RuntimeId) and returns R4's ActionResult (~80 tok: cursor pos/shape, foreground/window diff, frame-diff regions + summary; thumbnail +27 tok on demand). Full re-frame only on request — ~95% verify-token saving over POC.

**Safety:** R4's five risk classes verbatim; elicitation on destructive lexicon; hard block on `IsPassword` fields; all-corner all-monitor failsafe + RegisterHotKey abort + audit JSONL.

---

## (f) Consolidated dead-end list

| Approach | Why it failed | Evidence |
|---|---|---|
| Live per-node UIA walk (`GetChildren` recursion) | 5–20× slower than bulk cache; raw view inflates nodes 1.7× | R1: 160 ms structure-only vs 27 ms bulk; corroborated by R2 (538 ms) & R4 (125 ms) walk timings |
| `uiautomation` package's default walker for GT/serialization | Walks RAW view (source line 66, verified) | R1 + my grep; contaminated R2's GT denominators |
| Indented tree serialization | +14% tokens, no accuracy gain | R1 S3 ladder |
| Raw comtypes `ElementFromPoint(POINT)` | ctypes/comtypes POINT type clash | R1 `occlusion.json` |
| TextPattern on Chromium documents | Null without special AX mode | R1 `textpat_run1.json` |
| Color-quantization detector | 0.0 IoU recall, ≤0.58 center-hit, poisons union merge | R2 both frames |
| MSER | 0.55–0.64 center-hit at 6× canny's cost | R2 |
| 5-generator union | Ties canny alone at 15× compute, 2.6× marks | R2 measured |
| Keep-smaller NMS merge | Made union worse than best member | R2 round 1 |
| IoU@0.5 scoring of CV vs UIA extents / CV boxes as extents | Structurally capped at 0.37; CV yields anchors only | R2 |
| Full-res (2560px) CV | Worse recall AND slower than 1456 | R2: 0.548 vs 0.613 |
| 8×8 dHash | 0/64 bits on a live desktop over 2 s — blind | R3 bench |
| WEBP q100 as archival cache | Lossy: 84.03% pixels changed; lossless is smaller | R3 measured |
| 400px zoom floor at k≥2 / ladder beyond k=2 | 3× token cost for zero information above source Nyquist | R3 sampling argument + table |
| pyautogui as the injection backend | Silent non-ASCII drop, no x1/x2, deprecated APIs, dead coord code, primary-only size/failsafe/scroll-clamp | R4 + my source verification |
| Launcher-PID tracking for packaged apps | Win11 Notepad respawns; PID dies | R4 probe_e |
| `cmd //c start ms-settings:` from git-bash | Silent no-op | R2 frame2 |
| Stitched virtual-screen view | 0.28 effective scale, unreadable; 585 tok buys nothing | R4 (analytic) |
| POC state machine as-is (`done` no-op, zoom-survives-click, zoom-while-zoomed, 60s wall-clock staleness) | Verified silent misroutes up to ~2,081 px | R3/R4 + my read of agent.py |

---

## (g) Open questions ranked by Phase-2 blockage

1. **A4 hardware validation** — mixed-DPI multi-monitor rig: do UIA rects, mss, SetCursorPos, and PMv2 agree on a 150% secondary with negative origin? Blocks the coordinate contract itself (all four reports).
2. **COM threading model** — MTA worker vs FastMCP event loop; pywinauto/comtypes STA interference. Blocks the server skeleton; nobody has data.
3. **Canonical "interactive element" predicate + visibility/phantom gate spec** — reconciles contradiction #3/#5. Blocks the Element Map schema.
4. **A1/A2 ruling**: is `Windows.Media.Ocr` excluded (my recommendation: yes), and what exactly does a text-only client get on a11y-dead surfaces? Blocks the tier matrix.
5. **Protocol schema freeze**: frame_id vs view_id naming, Target kinds incl. `mark`, saccade step units (display px vs VIEW px). Blocks tool definitions (contradictions #11/#13).
6. **RuntimeId churn across app restarts/page navigations** — bounds the durable-ID promise (only 0.3% intra-session measured).
7. **Chromium full accessibility** (`--force-renderer-accessibility` on own launches) — determines `read_text` coverage for browsers.
8. **dHash τ under real workloads** (video/ads) and dynamic-mask calibration — staleness gate reliability.
9. **Clipboard restore policy** (OleGetClipboard full-format vs text-only + warn) — blocks `type_text(paste)` shipping.
10. **Locale robustness** — destructive-lexicon gate and window locators are English-bound; needed before safety gating is trustworthy off en-US, but stubbable for Phase 2.