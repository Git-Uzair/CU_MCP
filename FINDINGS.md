# CU-MCP v2 — Research Findings & Design Log

> **Living document — single source of truth.** If a session is interrupted, resume from here.
> Last updated: 2026-07-17 (session 1 complete: hypotheses → 4 empirical agents + adversarial cross-reference → adjudicated architecture).
> Phase 1 (research) is DONE. Next: Phase 2 (implementation) — see §16 Roadmap and §15 ranked blockers.

---

## 0. Mission

Redesign the grid-based computer-use MCP (`agent.py` POC) into a **standard MCP server attachable to any VLLM** that can:

1. Perform real actions on the user's machine,
2. Perceive the screen **either** through annotated screenshots **or** a text representation the LLM can reason over,
3. Return **exact clickable coordinates** for any target,
4. Do it **without any auxiliary vision/ML model server-side** — the only intelligence in the loop is the client VLLM.

## 1. Axioms (with post-research rulings)

- **A1 — Sole-intelligence.** No server-side neural nets/ML OCR/embeddings. **Audit result: PASS — no agent needed one.** Ruling (Agent 5, adopted): `Windows.Media.Ocr` is EXCLUDED (OS-shipped but still an ML model); canvas fallback = ship pixels to the client VLLM.
- **A2 — Client heterogeneity.** Text-only LLM → grounding-trained VLLM, adapted per client by the Grounding Exam (§11 N1). Declared degraded mode: text-only client × accessibility-dead surface = **refuse with diagnosis** (no silent failure).
- **A3 — Transport.** MCP tool calls returning text+images; all session state server-side. PASS everywhere.
- **A4 — Coordinate unity.** Exact physical-pixel round-trips; DPI/multi-monitor first-class. **Status: designed and analytically satisfied, HARDWARE-BLOCKED for sign-off** — every empirical result in this program came from a 2560×1440, 100%-scale, single-monitor rig where all DPI modes are the identity. Mixed-DPI 2-monitor validation is the Phase-2 gate.
- **A5 — Pixels-are-fallback.** CONFIRMED empirically: UIA covered every tested app class (§5).
- **A6 — Token economy.** All costs measured (§14). Frames dominate; the biggest lever is fewer/cheaper observations, not smaller crops.
- **A7 — Trust.** Five risk classes + elicitation + hard blocks (§13).
- **A8 — Decay.** Content-addressed staleness (16×16 dHash, 42–50 ms/check) replaces wall-clock as the primary gate (§11 N4).

## 2. POC limitation inventory → v2 resolution map

| # | Limitation (all verified, line-cited) | v2 resolution | Status |
|---|---|---|---|
| L1 | Cell-center precision ceiling (±60/±80/±120 px raw at 1080p/1440p/4K) | Element-rect targeting (exact rects) + ladder g=7 capped k=2 (±3.2 px @1440p) + saccade (±0.67 raw px) + direct fractional coords | SOLVED |
| L2 | Zoom-while-zoomed silent misroute — **proven 861.6 px error, worst ~2,081 px** | Labels valid only with their issuing `frame_id`; disjoint sub-grid alphabet; verified closed-form transform stack | SOLVED |
| L3 | Master/sub label ambiguity | Same frame-binding mechanism | SOLVED |
| L4 | `done` no-op reporting success (agent.py:274, falls to :569) | `done{status,message}` terminal semantics: releases held inputs, clears state, echoes status | SOLVED |
| L5 | Scroll contract false: `scroll(±H/2)` = raw dwData → 6 notches ≈ 18 lines @1440p, not "50% of screen"; 120× cross-platform discontinuity | Honest units (`notches`), UIA `ScrollPattern.SetScrollPercent` (verified working), PageDown/End; mandatory re-observe | SOLVED |
| L6 | Docstring 15 s vs code 60 s | Rewritten docs | SOLVED |
| L7 | Primary-monitor-only capture while `SetCursorPos` is virtual-screen-wide (POC can click monitors it can't see) | mss per-monitor capture + `monitor` selector + signed virtual-desktop physical px everywhere | SOLVED* |
| L8 | No hover/drag/middle/x1/x2/triple/key-hold/modifier-click/unicode | Full action enum (§13); own SendInput module (unicode structs proven incl. emoji surrogates) | SOLVED |
| L9 | Zoom state survives clicks → stale-crop clicks | Auto-reset after any executed action + frame-bound targets | SOLVED |
| L10 | Raw cache WEBP q100 **proven lossy: 84.03% pixels changed on round-trip** | WEBP lossless — measured 365 KB vs q100's 534 KB (smaller AND exact) | SOLVED |
| L11 | 1,590-token screenshot forced per verify step | ActionResult ≈ 80 tokens (cursor/foreground/window-diff/frame-diff summary) — **~95% saving** | SOLVED |
| L12 | No safety gating | 5 risk classes, MCP elicitation on destructive, hard block on `IsPassword` fields, all-corner failsafe, abort hotkey, audit JSONL | SOLVED (spec) |
| L13 | DPI fragility; import-order trap (pyautogui→system-aware, uiautomation→PM-v1, first setter wins) | `SetProcessDpiAwarenessContext(-4)` as literal first statement + post-import assertion | SOLVED* |
| L14 | Cursor invisible; no position/shape feedback | Overlay at true pos (+1 ms, proven); shape oracle via handle compare (IBEAM/ARROW proven live); hash computed pre-overlay | SOLVED |
| L15 | No text perception channel | UIA S3 serialization: 0.2k–2.1k tokens for every normal window tested | SOLVED |
| L16 | Wall-clock timeout races model latency | Content hash is primary gate; TTL demoted to second gate | SOLVED |
| L17 | Shared state file races concurrent sessions | Per-session state keyed by session id (Phase-2 detail) | PLANNED |
| L18 | *(new, Agent 4)* `press_key` splits on `+` → literal `+`/`ctrl++` unpressable (agent.py:553) | `plus` keyword in combo grammar | SOLVED |

\* = design complete; multi-monitor/mixed-DPI hardware validation pending (§15 Q1).

## 3. Hypotheses → verdicts

| Hypothesis | Verdict | One-line basis |
|---|---|---|
| H1 Accessibility-tree textualization | **ADOPTED AS PRIMARY** (with 3 guards: hit-test, visibility, virtualization annotation) | Named elements w/ exact rects on ALL app classes, 15–142 ms, 0.2k–2.1k tok |
| H2 Classical-CV Set-of-Marks | **ADOPTED AS GAP-FILLER ONLY** — canny dual-level alone; other 4 generators dead | 0.61–0.92 center-hit (0.79–0.92 phantom-adjusted), 13–16 ms; anchors, never extents |
| H3 Geometric protocols | **ADOPTED** — ladder g=7 capped at k=2, saccade as universal precision layer, direct mode w/ fractional coords | Closed form verified to 4.5e−13; saccade convergence proven; 400px floor rejected on sampling-theory grounds |
| H4 Closed-loop verification | **ADOPTED** — dHash gate + ActionResult + differ | 42–50 ms gate; 41–52 ms differ; 80-tok result |
| H5 Semantic action channel | **ADOPTED WHERE AVAILABLE** (Invoke 28–66%, Value 2–88% availability by app) | Pattern availability measured; ScrollPercent verified; never the only path |
| Fusion (Element Map) | **VIABLE WITH CHANGES** (Agent 5): needs canonical interactive predicate + visibility gate before merge | 2.1× disagreement on "interactive" between layers must be resolved first |

## 4. Methodology (as executed)

4 empirical agents + 1 adversarial cross-referencer; 487k tokens, 105 tool uses, ~23 min wall. All probes read-only (screenshots, UIA reads, source reading, struct marshaling) — **zero synthetic input injected**; launched test apps (Notepad, Settings, Edge w/ isolated profile, Calculator) all verified killed. Machine: Win11 Pro, 2560×1440 @ 100% (eff. DPI 96, raw DPI 108), 1 monitor, wheelScrollLines=3. Scratch artifacts: session scratchpad `agent{1..4}-*/` + `reports/`.

---

## 5. Agent 1 — UIA as primary perception (H1) — key results

**Verdict: YES** (amended by Agent 5: three guards, not two).

- **Method that wins**: one `BuildUpdatedCache(TreeScope=Subtree, ControlViewCondition)` call with 22 cached properties, then local walk. 15–48 ms normal windows; 112 ms Explorer; 311 ms on a pathological 2,250-node page. The naive per-node live walk is **5–20× slower** and walks the RAW view (1.7× node inflation) — the `uiautomation` package's default walker does this (source line 66).
- **Coverage** (nodes/interactive/named%/nonzero-rect%): Electron 352/144/69/100 · Notepad 64/32/97/97 · Settings 119/44/100/91 · Explorer 326/294/98/99 · taskbar 20/14/100/100 · VS Code 163/96/75/99 · Edge test page 62/30/87/97 · Edge heavy page 2,250/1,720/94/100. **Chromium exposes the entire DOM** (a11y activates from the probe's own UIA traffic, ≤5–8 s after launch); web form values readable via ValuePattern — no OCR anywhere.
- **Serialization** (S3: flat one-line-per-element, offscreen+zero-size filtered, deduped): 235–2,061 tokens per normal window; Explorer details 3,956 (per-row cell explosion → needs roll-up); heavy web page 10,547 viewport-filtered (needs scoping/pagination). Indented variant +14% for nothing.
- **Guards required**: (1) **occlusion is invisible** — occluded elements return valid rects, `IsOffscreen=False`; `ControlFromPoint` hit-test is the fix (<5 ms); `IsOffscreen` only means scrolled-out/clipped. (2) **visibility/phantoms** (from Agent 2, see §6). (3) **virtualization** — Explorer exposed 44 of 4,850 items; must annotate `+N virtualized (scrollable)`.
- **IDs**: RuntimeId 99.7% stable across snapshots, bit-identical across processes; (role,name,rect) hash has 3.7% collisions → RuntimeId primary + hash/ordinal fallback.
- **Import-order DPI trap (load-bearing)**: process starts unaware; `import uiautomation` → PM-v1-aware (source :2958); `import pyautogui` → system-aware (:16–19); **first setter wins**. POC imports pyautogui first → locked system-aware.
- TextPattern: available on native edit controls (Notepad), **null on Chromium documents** — browser text arrives as text-node Names.

## 6. Agent 2 — Classical-CV SoM fallback (H2) — key results

**Verdict: good enough as fallback, with quantified limits.**

- **Canny dual-level alone wins**: 3×3-dilated edge boxes + 25-px horizontal-close line boxes = 0.613 (dense dark Electron) / 0.917 (flat dark WinUI Settings) leaf center-hit at 13–16 ms per 1456px frame. The 5-generator union **ties it** at 15× compute and 2.6× marks. MSER/adaptive/gradient/color-quant: zero marginal coverage (color-quant: 0.0 IoU recall outright).
- **Downscaling improves CV**: 1456px beats 2560px full-res on both quality (+0.03–0.07) and cost (half). Run CV on the VIEW frame; map back with one scale factor.
- **CV boxes are click anchors, not extents** — IoU@0.5 vs UIA extents is structurally capped at 0.37. Never use them for drag-select bounds.
- **THE cross-cutting discovery — UIA phantom rects**: 14 of 24 "missed" elements were UIA-reported leaf interactive elements **not visually present** (collapsed-sidebar buttons whose rects contain unrelated pixels; hover-only affordances) — **~23% of the Electron app's interactive leaf rects**, all reporting `IsOffscreen=False, IsEnabled=True`. Phantom-adjusted CV center-hit: 0.79/0.92. Consequence: H1's element list and H5's semantic actions must pass a **visibility gate** or they offer invisible targets.
- Real CV misses cluster in 4 classes: in-body-text links, low-contrast small icon buttons (19–31 px), tiny dense rows (14–16 px), dim flat text controls. All become detectable at 3–5× zoom → **zoom + re-run canny = two-stage detector** with no new machinery.
- SoM overlay: 13-px numbered chips legible at 1456px/WEBP q80 (verified by reading the rendered overlay back); ~150 marks practical ceiling; +21% image bytes, +0 image tokens; 150-mark text legend ≈ 495 tokens.
- Caveat (Agent 5): Agent 2's ground truth was built on the RAW view (570 ≈ raw count) — phantom finding stands (pixel-verified), but denominators aren't comparable to control-view numbers; redo GT on control view in Phase 2 calibration.

## 7. Agent 3 — Geometry, math, protocols (H3) — key results

All arithmetic independently recomputed and confirmed by Agent 5.

- **POC transforms**: T3/T6 click math exact for the stored rect (0.0 px truncation error at 1440p, 144/144 cells); `scale_factor` stored but provably unused. The bug is not arithmetic — it's the state machine.
- **Zoom-while-zoomed, exact**: zoomed at master E8, request "C3" (meaning sub-cell) → correct nested rect (1168.6, 688.6, 1231.4, 751.4); actual rect produced = master C3 (288,288,512,512); **center displacement 861.6 px**; worst case (I16) ≈ 2,081 px; silent for all 25 sub-labels; the wrong rect then overwrites zoom state, and because clicks don't reset zoom, the *next* master-grid label gets parsed as sub-grid — misroute compounds.
- **Ladder closed form** (β=0.2 overbleed, g×g sub-grid): cell at depth k = c₀·ρᵏ, ρ=(1+2β)/g; error r_k=(c₀/2)·ρᵏ; converges iff g>1+2β. Fuzz-verified vs recurrence: max |Δ| = 4.5e−13 over 2,000 random ladders.
- **r_k table** (per-axis px; min k for ≤2 px):

  | Res | g=5: r₀…r₄ | min k | g=7: r₁…r₃ | min k |
  |---|---|---|---|---|
  | 1920×1080 | 60 / 16.8 / 4.70 / 1.32 / 0.37 | 3 | 12.0 / 2.40 / 0.48 | 3 |
  | 2560×1440 | 80 / 22.4 / 6.27 / 1.76 / 0.49 | 3 | 16.0 / 3.20 / 0.64 | 3 |
  | 3840×2160 | 120 / 33.6 / 9.41 / 2.63 / 0.74 | 4 | 24.0 / 4.80 / 0.96 | 3 |

  **g=7 reaches 16-px targets at k=2 for ≤1440p and keeps 4K at k=3** — one fewer round trip than g=5.
- **400px floor rejected (sampling theory)**: native crop detail is exceeded at k=1 already (224 px native < 400 shown); at k=2 the model pays 160k px for 3.9k px of information (2.5%); bicubic adds no energy above source Nyquist. Replace with ≤3× display upscale (k=2 crop at 188 px = 47 tokens, same information as 400 px = 213 tokens). **Cap ladder at k=2, hand off to saccade** (which magnifies from RAW, i.e. true detail).
- **Saccade protocol (N2), proven**: 128×96 RAW crop shown at 3× (384×288 = 147 tokens); crosshair with 6-px central gap; replies `CONFIRM | ABORT | MOVE dir class` (≤5 tokens), dir ∈ 8 compass points, steps tiny/small/medium/large = 2/8/24/64 **display px** (server owns magnification conversion). Anti-oscillation: per-axis cap halves permanently on sign reversal. **Theorem**: with sign-correct client directions and server step-halving, error ≤ R/2ⁿ → convergence in ⌈log₂(R/ε)⌉+O(1) rounds; no limit cycles (caps floor at tiny, ≤5 reversals/axis); N_max=6. Expected 2.2–2.5 rounds (~350–650 tokens) under σ=10 VIEW px pointing noise.
- **Direct mode**: s = 2560/1456 = 1.7582; quantization ≤ s/2 = 0.879 px; **fractional VIEW coords eliminate it at zero protocol cost**. VIEW↔RAW round-trip 0-error over all 1456 columns.
- **Canonical space (decision)**: signed **virtual-screen RAW physical px**. SetCursorPos/GetCursorPos native in it; DPI-invariant; mss-exact. Every frame carries `{frame_id, space, origin, scale, monitor_id}`; every action names its space + `target_frame_id`. Rects float server-side; **round exactly once, at execution**.
- **Grounding Exam (N1), generated & reproducible** (seed=42, canvas 1456×819, artifacts saved): P1 = 12 numbered crosshair targets (direct-coord exam); P2 = shapes 16–48 px + icon row (SoM id-binding exam); P3 = P1 under the 16×9 grid (grid exam). Tier gates: median direct error ≤ 8 VIEW px → DIRECT (+saccade confirm for targets < 40 raw px); elif SoM id accuracy ≥ 90% → SOM; elif grid accuracy ≥ 90% → GRID_LADDER; else GRID_LADDER + mandatory saccade. Justification via Rayleigh model: median 8 px ⇒ σ=6.79 ⇒ P(hit): 48-px target 87%, 32-px 59%, 16-px 20% — hence DIRECT-alone only for ≥40 px targets. Cost: 1–2 round trips ≈ 3.2k tokens.
- **Scroll semantics**: `pyautogui.scroll(n)` = raw dwData (WHEEL_DELTA 120/notch) on Windows, but **lines** on macOS, **detents** on X11 — 120× discontinuity in the same API call. POC's `scroll(±720)` @1440p = exactly 6 notches ≈ 18 lines. Pixel-exact wheel scrolling is ill-posed (recipient chooses notch→px). v2: `scroll(notches)` honest units; `scroll_to_percent` via UIA ScrollPattern (verified live on Notepad: VerticalScrollPercent=59.236, ViewSize=2.313%); PageDown/End for documents; always re-observe.
- **Staleness (N4), benchmarked**: capture 37–45 ms + 16×16 dHash 4.4 ms ⇒ **42–50 ms gate per action**. Idle drift 0–6/256 bits (2 s), 3/256 taskbar-masked ⇒ τ=8 masked ≈ 2.7× noise; real changes flip ≥10–16 bits. **8×8 dHash rejected on evidence** (0/64 bits changed — blind). Masks: taskbar strip from rcWork (y≥1392 here) + dynamic mask (cells flipping >30% idle). TTL 60 s stays as second gate. Hash the **pre-overlay** buffer (see contradiction #13).

## 8. Agent 4 — Action layer & verification (H4+H5) — key results

- **New POC bugs found** (beyond inventory): `press_key` `+`-split bug (L18); `type` at interval=0.01 = 100 chars/s (5 s per 500 chars); scroll target x/y clamped to primary monitor and then ignored anyway (no MOVE flag).
- **pyautogui demoted to nothing load-bearing** (all source-cited, cross-verified): unicode silently dropped (`VkKeyScanA` ASCII-only, `_keyDown` returns early on unmapped); deprecated `mouse_event`/`keybd_event` throughout; button events carry no coordinates (position comes solely from prior SetCursorPos; the 65536-normalization is dead code); no x1/x2 buttons; `size()`/failsafe/scroll-clamp primary-only. *(Agent 5 correction: default FAILSAFE_POINTS is all four corners of the primary — not one corner as first reported; the multi-monitor gap stands.)*
- **Unicode typing, layered (proven at struct level)**: (1) SendInput + `KEYEVENTF_UNICODE`, UTF-16 incl. surrogate pairs — "Aé中😀" → 10 down/up events, 400-byte INPUT array, marshal-verified (not fired, by research rule); (2) clipboard for bulk: format census read-only → text-only clipboards get save/set/verify/restore, **13.18 ms roundtrip, byte-identical restore of a 438,662-char clipboard, emoji exact**; non-text clipboards → OleGetClipboard snapshot (designed) or warn-per-policy; (3) WM_CHAR: niche background-window path, never default. Rule: ≤128 chars → SendInput; >128 → clipboard; `per_char`/`paste` overrides.
- **Capture**: mss 33.6–35.2 ms (primary or virtual) vs pyautogui 48 ms; **per-monitor views win over stitching** (two 1440p stitched → 1456×409 at 0.28 scale = unreadable); cursor overlay +1 ms at true GetCursorPos position (sample verified visually); **cursor shape readable via handle comparison** — live IBEAM/ARROW discrimination proven = free clickability oracle.
- **Verification loop (N5), benchmarked**: frame differ (absdiff→threshold→morph→components→bboxes) 52 ms full-res / 41 ms scaled; natural 1-s desktop drift = 0.109% pixels, 6 regions; identical frames = exactly 0.0%. EnumWindows snapshot 0.8 ms, diff 0.002 ms. **Default ActionResult ≈ 80 tokens**: `{ok, cursor{x,y,shape,visible}, foreground{changed,title_changed}, windows{added,removed,retitled}, frame{pct_changed, regions, largest_bbox, summary}}` + optional 27-token thumbnail of largest changed region. Post-action overhead 90–130 ms + settle (click 150 / type 100 / app-launch 1000 ms). **~1,500 tokens saved per action vs POC (~95%)** with strictly more signal.
- **Semantic actions**: even stock WinUI exposes Invoke on only ~29% — semantic can never be the only path, but where available it's strictly better (occluded/background windows, zero focus-steal, deterministic ScrollPercent). Rule: element target + verb-mapped pattern + fresh RuntimeId re-resolve + no `force_synthetic` → pattern; else synthetic at rect center with pre-click hit-test.
- **Packaged-app PID trap**: Win11 Notepad launcher PID dies (app respawns) — track hwnds, never launcher PIDs.
- **Safety spec**: read_only / benign / mutating / destructive / credential-adjacent; destructive (delete-lexicon names, alt+f4, drag-to-recycle-bin, `rm -rf` text) → MCP elicitation, default-deny; credential-adjacent (`UIA_IsPasswordPropertyId`, login-titled windows) → **hard server-side block**; token-bucket rate limit; all-corner-all-monitor failsafe + RegisterHotKey abort (with chord-negotiation fallback) + append-only audit JSONL.

## 9. Agent 5 — Adversarial cross-reference — verdicts

Independently re-verified every load-bearing source citation (all of agents' agent.py/pyautogui/uiautomation line cites check out) and recomputed all key math digit-by-digit (§14 numbers are post-verification).

**Corrections issued** (all accepted into this document):
1. Agent 1's frame-token baseline was wrong: VIEW is 1456×**819** (819.0 exact), ≈1,590 tokens — not 816/1,584.
2. Agent 2's "mss 96–98 ms" mislabeled (includes conversion/encode); true mss grab ≈ 34–38 ms (two independent measurements agree).
3. Agent 4's failsafe-default claim wrong (default is 4 corners of primary; primary-only point stands).
4. Agent 2's GT used the raw view (inflated denominators); phantom finding survives on pixel evidence.
5. "a11y is 2× cheaper" holds **only under scoping**: measured S3 density = 55 chars/element ⇒ 100 elements ≈ 1,374 tokens ≈ 86% of a frame; dense screens exceed the frame. State it conditionally.

**Unresolved contradictions (Phase-2 blockers)**: canonical "interactive element" predicate (Agent 1 counted 144, Agent 2's GT 68 on the same window — 2.1× definitional gap; blocks the Element Map schema); COM threading under FastMCP's async loop (all four agents deliberately dodged it — "consistent avoidance ≠ evidence of safety").

**Latent integration bugs caught before they shipped**: cursor overlay vs frame-hash ordering (hash pre-overlay buffer, overlay only the shipped image); mss BGRA vs PIL RGB channel order unpinned (must be `frombytes('RGB', size, bgra, 'raw', 'BGRX')` — would have broken color-dependent exams and overlay chips).

**Axiom audit**: A1 PASS (bicubic/dHash are signal processing, not models); A2 one silent gap (now the declared degraded mode); A3 PASS; A4 not violated but not satisfied (hardware-blocked); A6 pass with the two token-figure demerits above.

## 10. Dead ends (documented failures — keep so we never re-try them)

| Approach | Why it failed | Evidence |
|---|---|---|
| Live per-node UIA walk | 5–20× slower than BuildUpdatedCache; raw view inflates 1.7× | A1 160 ms structure-only vs 27 ms bulk; A2/A4 walk timings corroborate |
| `uiautomation` default walker for serialization | Walks RAW view (source :66) | A1 + A5 verification |
| Indented tree serialization | +14% tokens, no gain | A1 |
| Raw comtypes `ElementFromPoint(POINT)` | ctypes/comtypes POINT type clash | A1 (workaround: `ControlFromPoint`) |
| TextPattern on Chromium documents | Null without special AX mode | A1 |
| Color-quantization CV detector | 0.0 IoU recall; poisons union merge | A2, both frames |
| MSER | 0.55–0.64 center-hit at 6× canny cost | A2 |
| 5-generator CV union | Ties canny alone at 15× compute, 2.6× marks | A2 measured |
| Keep-smaller NMS merge | Made union worse than best member | A2 round 1 |
| CV boxes as element extents | IoU capped at 0.37 structurally | A2 |
| Full-res (2560px) CV | Worse recall AND slower than 1456px | A2: 0.548 vs 0.613 |
| 8×8 dHash | 0/64 bits changed on live desktop over 2 s — blind | A3 bench |
| WEBP q100 as archival cache | Proven lossy (84% pixels change); lossless smaller | A3 measured |
| 400px zoom floor / ladder beyond k=2 | 3× token cost, zero information above source Nyquist | A3 sampling argument |
| pyautogui as injection backend | Unicode silent-drop, deprecated APIs, dead coord code, primary-only assumptions | A4 + A5 source verification |
| Launcher-PID tracking (packaged apps) | Win11 Notepad respawns; PID dies | A4 |
| `cmd //c start ms-settings:` from git-bash | Silent no-op | A2 |
| Stitched virtual-screen view | 0.28 effective scale — unreadable | A4 analytic |
| POC state machine as-is | Verified silent misroutes up to ~2,081 px | A3/A4/A5 |

## 11. Novel algorithms — post-validation status

- **N1 Grounding Exam** — VALIDATED SPEC. Probe images generated (seed=42) + ground-truth JSON; thresholds derived from Rayleigh hit-probability vs real Win11 target sizes; 1–2 round trips (~3.2k tok). The mechanism that makes the MCP "standard for any VLLM": measure the client, pick the tier.
- **N2 Saccade Loop** — PROVEN. Convergence theorem (⌈log₂(R/ε)⌉+O(1), no limit cycles), E[rounds] 2.2–2.5, 147 tok/round, zero OS mutation until commit. Universal precision layer under every tier.
- **N3 Element Map (fused perception)** — VIABLE WITH CHANGES. UIA-primary (bulk cache, control view) + canny gap-filler only where pixels aren't owned by a *visible* UIA rect; blocked on the canonical interactive predicate + visibility gate (phantom problem). IDs: `e#` (RuntimeId-keyed, durable) and `m#` (per-frame nonces).
- **N4 Content-addressed staleness** — VALIDATED. frame_id + 16×16 dHash, τ=8 with taskbar/dynamic masks, 42–50 ms; hash pre-overlay; TTL second gate.
- **N5 Change narration** — VALIDATED. 80-token ActionResult replaces the 1,590-token verify screenshot (~95% saving); differ + window-diff + cursor oracles all benchmarked.

## 12. Adjudicated v2 architecture (Agent 5, accepted)

**Bootstrap**: `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` as the literal first statement → imports → awareness assertion → dedicated MTA UIA worker thread (characterize COM threading first, §15 Q2). Canonical space: signed virtual-screen physical px. Raw frame cache: RAM numpy or WEBP-lossless. Capture: mss per-monitor, BGRX-correct conversion, cursor overlaid on shipped images only.

**Perception layers (one Element Map per observation)**:
- L0 window census: EnumWindows + Z-order (0.8 ms).
- L1 UIA bulk snapshot of target window (control view, 22 props, 15–142 ms) → elements `e#` behind a **visibility gate** (center hit-test ancestor match; failures flagged `unconfirmed`, not offered as targets).
- L2 CV gap-filler: canny dual-level on the 1456px frame (13–16 ms) → marks `m#` only where pixels aren't owned by a visible L1 rect; anchors, never extents.
- L3 render: S3 indexed text (all tiers) + numbered overlay image (VLLM tiers), same map; `frame_id` from pre-overlay dHash.
- L4 precision: ladder g=7, cap k=2, ≤3× display upscale → saccade.

**Client tiers (selected by Grounding Exam at session start; re-run on model change)**:
- T0 text-only → text map + element/semantic actions only; a11y-dead surface ⇒ refuse with diagnosis.
- T1 VLLM → overlay + marks + ladder (+saccade).
- T2 grounding VLLM → direct coords (fractional allowed); saccade confirm mandatory for targets < 40 raw px.

**Interaction**: 5 tools (§13); `Target = element(e#) | mark(m#, frame_id) | grid(label, frame_id) | point(raw|view, frame_id)`. Per-act fallback: UIA pattern (verb-mapped + re-resolved) → synthetic input at rect center with pre-click hit-test → saccade-confirmed point. Injection: own SendInput module; SetCursorPos for moves; pyautogui not load-bearing.

**Verification**: fire-time gate (recapture + dHash τ=8 masked, 42–50 ms; element targets also RuntimeId re-resolve) → execute → settle → ActionResult (~80 tok; thumbnail +27 on demand; full frame only on request).

**Safety**: five risk classes; elicitation on destructive; hard block on credential-adjacent; all-corner all-monitor failsafe + abort hotkey + audit JSONL.

## 13. v2 tool surface (draft, to freeze in Phase 2)

1. `initialize_session()` → OS context, tier negotiation kickoff (Grounding Exam images), capability report.
2. `observe(monitor?, scope?, include?: [elements|screenshot|windows|focus], region?)` → Element Map text (+ overlay image per tier) + `frame_id` + window census. Region re-observe (crop of dHash-changed cells) for cheap re-checks.
3. `act(action, target?, target_frame_id)` → ActionResult. Action enum: `move, click{button:l|m|r|x1|x2, count:1..3, modifiers}, mouse_down, mouse_up, drag{path[], duration_ms, modifiers}, scroll{direction, amount, unit:notches|pages|percent, at}, key{combo, repeat}, key_down, key_up, type_text{text, mode:auto|per_char|paste, delay_ms}, wait{ms}, done{status:success|failure|infeasible, message}`. (Full JSON schema measured at 1,021 tokens minified — trim per tier.)
4. `inspect(target)` → deep UIA detail for one element (patterns, states, value, legacy info).
5. `read_text(scope)` → document text channel: TextPattern (native docs) / text-node names (web) / ValuePattern (inputs).
6. `session(op: status|reset|abort)` + `zoom`/`saccade` folded into `observe` modes.

## 14. Math appendix (all verified by independent recomputation)

- **Ladder**: cₖ = c₀·ρᵏ, ρ=(1+2β)/g; r_k=(c₀/2)·ρᵏ; converges iff g>1+2β. Closed-form position: x_k = c₀ₓ·[(C₀−β) + Σⱼ(cⱼ−β)ρʲ]; fuzz-verified 4.5e−13. Table in §7. Overbleed β buys neighbor-mis-selection tolerance of β·cₖ.
- **Saccade**: e_n ≤ R/2ⁿ under sign-correct directions + step-halving caps ⇒ ⌈log₂(R/ε)⌉+O(1); caps floor at tiny ⇒ ≤5 reversals/axis, no limit cycle; N_max=6.
- **Direct mode**: s=E/1456 (1.7582 here); error ≤ 0.5s + s·e_model; fractional coords remove the 0.5s term; VIEW↔RAW bijective on the lattice (0-error round-trip, all columns).
- **Grounding-exam thresholds**: Rayleigh(σ), median=1.1774σ; median 8 VIEW px ⇒ σ=6.79 ⇒ P(hit 48px)=87%, P(32px)=59%, P(16px)=20%.
- **Scroll**: Windows dwData (120/notch, wheelScrollLines=3 here); macOS lines; X11 detents — same pyautogui call differs 120× across platforms. POC ±720 = 6 notches ≈ 18 lines @1440p.
- **Staleness**: 16×16 dHash, 4.4 ms; capture 37–45 ms; idle drift ≤6/256 bits (3 masked); τ=8; TTL 60 s second gate.
- **Tokens** (Anthropic ≈ w·h/750; frames >1568 edge get provider-downscaled — never budget above it): full VIEW 1456×819 = 1,590; zoom crop @400 = 213 vs @native-3× = 47–67; saccade crop 384×288 = 147; ActionResult ≈ 80; SoM legend (150 marks) ≈ 495; a11y S3 ≈ 55 chars/element ⇒ 60 elems ≈ 900 tok, 100 elems ≈ 1,374 tok.
- **Representative 3-click task**: a11y-text-only ≈ 3.7k; direct no-confirm ≈ 6.5k; direct+saccade ≈ 7.0k; grid ladder ≈ 7.9k; SoM ≈ 8.1k (half the round trips of ladder — latency win). Frames dominate all budgets.

## 15. Open questions ranked by Phase-2 blockage (Agent 5's ranking, adopted)

1. **A4 hardware validation** — mixed-DPI ≥2-monitor rig: UIA rects vs mss vs SetCursorPos vs PMv2 on a 150% secondary with negative origin. Blocks the coordinate contract sign-off (not the implementation).
2. **COM threading** — MTA worker vs FastMCP async loop; pywinauto/comtypes STA interference. Blocks the server skeleton. (Ban pywinauto; use comtypes/uiautomation in a dedicated worker; characterize first.)
3. **Canonical interactive predicate + visibility gate spec** — reconciles the 144-vs-68 disagreement + 23% phantoms. Blocks the Element Map schema.
4. **A1/A2 ruling ratification** — Windows OCR excluded (recommended: yes); T0 × a11y-dead = refuse-with-diagnosis. Blocks tier matrix docs.
5. **Protocol schema freeze** — frame_id/view_id naming, Target kinds incl. mark, saccade step units (display px, server-owned). Blocks tool definitions.
6. RuntimeId churn across app restarts/page navigations (only 0.3% intra-session measured).
7. Chromium full accessibility (`--force-renderer-accessibility` on own launches) for `read_text` coverage.
8. dHash τ under video/ads workloads; dynamic-mask calibration.
9. Clipboard restore policy: OleGetClipboard full-format snapshot vs text-only+warn.
10. Locale robustness: destructive lexicon + window locators are English-bound.

## 16. Roadmap

- **Phase 1 — research: DONE** (this document).
- **Phase 2 — implementation: DONE (Windows, dry-run verified)** — see §18.
- **Phase 3 — validation**: LIVE-input smoke on a real app — *deferred: firing input on the user's active desktop needs authorization; server is ready and dry-run-gated*; mixed-DPI/multi-monitor rig (Q1); real-workload dHash calibration (Q8); accuracy benchmarks vs POC.
- **Phase 4 — portability**: macOS (AX) / Linux (AT-SPI) perception parity; provider image-size profiles; locale-robust safety lexicon; UIA semantic-action invocation (currently synthetic-only).

## 18. Phase 2 build log (session 2 — implementation)

**Blockers resolved:**
- **Q2 (COM threading) — RESOLVED by spike.** A dedicated **MTA** worker thread with a submit/Future queue runs all UIA; ~17 ms/snapshot, stable, no STA warnings (pywinauto banned). MTA chosen per Microsoft's UIA-client guidance.
- **Q3 (interactive predicate + visibility) — DECIDED & implemented.** Interactive = enabled + on-screen non-zero rect + (whitelisted control type OR *named* actionable pattern); unnamed pattern-only containers excluded (removed the Electron `Group '' invoke` noise). Visibility confirmed by a pre-click center hit-test.
- **Q5 (schema freeze) — DONE** in `cua/server.py` (§13).

**Package `cua/`** (every module has a read-only self-test; 17 pytest cases pass ~0.16 s):
`_bootstrap` (PMv2 DPI first) · `geometry` (transforms/ladder/saccade — r_k table & closed-form verified live to fp-epsilon; VIEW↔RAW 0-error; E8→(1200,720) exact) · `capture` (mss multi-monitor, BGRA→RGB, cursor overlay, 16×16 dHash frame_id) · `uia_worker` (MTA worker, bulk `BuildUpdatedCache` control-view snapshot + serialization + hit-test) · `cv_marks` (canny dual-level SoM; ~150 marks/~15 ms; use `min_side_px=6` for validated coverage) · `grounding` (Grounding Exam N1; deterministic; perfect client→DIRECT) · `input_backend` (SendInput/SetCursorPos; unicode+emoji surrogates; **dry-run default**) · `verify` (staleness gate + diff narration + ~80-tok ActionResult) · `safety` (5 risk classes; password block, destructive confirm) · `render` (grid overlay) · `session` (state + target resolution) · `server` (FastMCP: initialize/observe/zoom/act/read_text/calibrate/session_control).

**Verified end-to-end in DRY-RUN** (`tests/smoke_dryrun.py`, no real input fired): initialize → observe(grid & marks) → click element → grid click (E8→1200,720) → zoom → sub-grid click → unicode type ("Hello 世界 😀" → 11 UTF-16 units) → ctrl+s → destructive-confirm flow → grounding(perfect→T2) → status. Live UIA read gave 29–234 interactive elements on real windows in ~40 ms.

**POC bugs fixed & proven:** all of L1–L18 (see §2). L2 zoom-misroute killed by frame-bound label parsing; L5 scroll = honest notches; L8 unicode via SendInput; L10 raw crops from in-RAM lossless frame; L11 ~80-tok results; L18 `+`-combo fixed via `plus`.

**Deliberately NOT done (needs authorization/hardware):** firing real input (would disrupt the user's active desktop; unset `CUA_DRY_RUN` or call `session_control(dry_run_off)` to go live); UIA semantic Invoke/SetValue; mixed-DPI/multi-monitor.

## 17. Housekeeping log

- 2026-07-17: dependencies now declared in `pyproject.toml` (v0.2.0): comtypes + uiautomation (win32-gated), opencv-python, numpy, mss, pyperclip, plus pytest as a dev extra; pyautogui kept only for the POC `agent.py`. **pywinauto dropped** per the Q2 ruling (its import forces STA and warns "Revert to STA COM threading mode"). Console script `cua-mcp` → `cua.server:main`.
- Durable research artifacts copied into the repo at `research/`: the five full agent reports (`research/agent-reports/H1..H5*.md`), the reproducible Grounding-Exam generator + ground truth (`research/gen_probes.py`, `research/probe_truth.json`, seed=42 — PNGs regenerable), and the measured v2 action schema (`research/v2_action_schema.json`). Transient probe scripts/screenshots remain in the session scratchpad (`agent1-a11y/`, `agent2-cv/`, `agent3-geometry/`, `agent4-actions/`) and may be garbage-collected — nothing load-bearing lives only there.
- All apps launched during research verified killed; no synthetic input was ever injected; no repo code modified. `FINDINGS.md` is the only repo change.
- Known env quirks for Phase 2: `mss.mss` deprecation (use `mss.MSS`); pywinauto import warns "Revert to STA COM threading mode" (one reason it's banned); `cmd //c start ms-settings:` silently fails from git-bash (use PowerShell `Start-Process`).

## 19. Correctness audit (session 3 — adversarial code review + fixes)

Ran a 4-agent adversarial review (geometry/session, input backend, UIA/capture, server/safety), each read-only (no live input), plus independent traces. **Verified CORRECT with evidence:** nested-zoom round-trip (E8 crop (1088,608,224,224); A1/D4/G7 → (1104,624)/(1200,720)/(1296,816); L2 bug genuinely fixed — `C3` = (400,400) master vs (1168,688) zoom); SendInput struct sizes (INPUT=40), `scroll(-3)` two's-complement wire value, `U+1F600` surrogate order, dry-run gating airtight; BGRA→RGB pixel-exact vs PIL; UIA rect extraction vs GetWindowRect; hit_test RuntimeId comparison sound (the Electron mismatch is a true phantom, not a bug); dHash 256-bit + hash-before-overlay.

**Bugs found and FIXED (all now covered by tests or dry-run smoke):**
- **CRITICAL — stale element rect:** element clicks used the last-observe rect; a localized reflow moves the element under the dHash gate's radar → wrong (possibly destructive) click. FIX: re-resolve the element's CURRENT rect by RuntimeId (`uia_worker.refresh_element`) before every element action; `element_gone` if absent.
- **HIGH — credential block bypass:** the block was window-title-only and never consulted `IsPassword` for keyboard input (and was bypassable via `key`). FIX: query the focused element's `IsPassword` (`uia_worker.focused_info`) for all keyboard-bearing actions (type_text/key/key_down/key_up) and hard-block.
- **HIGH — foreground title wrong:** `_foreground_title()` returned `list_windows()[0]` = the Taskbar (root-child order ≠ z-order). FIX: use `GetForegroundWindow`+`GetWindowTextW`; window-change detection uses `GetForegroundWindow`/`EnumWindows`.
- **MED-HIGH — destructive coverage gaps:** right/middle-click, drag (+ its destination name), held keys, and many command patterns (rd/s, deltree, dd, mkfs, diskpart, DROP/TRUNCATE, `git push --force`) weren't gated. FIX: broadened the classifier.
- **MED — occlusion only warned:** the visibility guard noted a mismatch then clicked anyway. FIX: element clicks now ABORT when the target center is under a different top-level window (true occlusion, via `WindowFromPoint`+`GetAncestor`); benign intra-window (Electron) mismatches only annotate.
- **MED — verify could double-fire:** a post-action capture/diff error surfaced as action failure → client retries a non-idempotent action. FIX: the whole verify stage is exception-guarded; the action is always reported `ok=True` with a "verification unavailable" note.
- **MED — snapshot truncation silent:** the walk stopped at a node cap dropping late subtrees with no signal. FIX: breadth-first walk, cap raised to 1200, and `observe` surfaces a truncation note.
- **Input backend hardening:** `move()` now checks `SetCursorPos` (raises on failure instead of clicking at the stale cursor) and rounds (not truncates); `click()` releases modifiers in `finally` (no stuck keys) and validates names first; clean `ValueError` (not `KeyError`) on bad key/button; `type_text` default is SendInput-unicode at any length (clipboard only on explicit `mode='paste'`, avoiding the clipboard clobber/consume race); `use_last_error=True` for accurate diagnostics; `release_all()` for abort/done.
- **Other:** point targets validate shape (clean ValueError) and clamp to the frame/desktop; CV marks keyed by `frame_id` (no cross-frame misroute); staleness `b""` treated as missing; uid hash-collision disambiguated; taskbar mask primary-only via real work area (`SPI_GETWORKAREA`); view downscale uses BOX (matches the CV-validated INTER_AREA); zoom depth capped at k=2 and monitor-mismatch guarded; zoom→RAW transform uses the integer crop box; UIA worker recycles if a call wedges; `done` releases held inputs; **fail-SAFE default — input is simulated unless `CUA_LIVE=1`**.

**Deferred (documented, not bugs):** ~~saccade refine loop~~ — NOW WIRED as the `refine` tool (start→nudge→confirm; validated dry-run + live, §20) and surfaced in the manifesto as small-target guidance. Still deferred: UIA semantic Invoke/SetValue (synthetic-only — a distinct optimization, not a gap); multi-monitor/mixed-DPI (hardware-blocked); macOS/Linux backends.

**Live validation path:** `tests/live_smoke.py` (guarded by `CUA_LIVE_OK=1`) opens a dedicated empty temp file in Notepad, clicks into the editor and types via the real armed pipeline, reads the text back via clipboard ground-truth, and force-closes without saving (clipboard + temp file restored/removed).

## 20. Live validation (session 3 — user-authorized) — PASSED

Ran the live validator on the real machine (user authorized, stepped away). **Result: PASS — live mouse click + keyboard verified end-to-end.** A synthetic click focused the Notepad editor, then a mixed string typed and round-tripped intact via clipboard readback: `cu_mcp_live_roundtrip_OK_abc123 unicode:e-acute=é cjk=中 emoji=😀` — ASCII, accented, CJK, and astral emoji all correct. Notepad force-closed unsaved; nothing persisted.

**Bug the live run caught (unicode delivery) — FIXED:** the first live run typed the ASCII part perfectly but corrupted the non-ASCII tail to repeated `U+DE00`. Diagnosis (per-character live diagnostics): individual chars and short strings of every class (ASCII/accent/CJK/emoji) delivered correctly, and pure-ASCII delivered correctly at 64 chars, but a **large batch of `KEYEVENTF_UNICODE` events containing non-ASCII (BMP + surrogate mix) is corrupted by the target's input processing** — a real Windows synthetic-input limitation, invisible to dry-run and to short-string tests. Clipboard paste was measured 100% reliable for the same unicode string. **Fix:** `type_text(mode='auto')` now routes pure-ASCII (≤200 chars) through SendInput (no clipboard clobber, the common case) and any non-ASCII / very long text through clipboard paste; `mode='type'` forces SendInput, `mode='paste'` forces clipboard. Covered by new regression tests (method routing + single-batch assertion).

Test count: **24 deterministic pytest cases + dry-run integration smoke + the passing live validator**, all green. This is the lesson that only live execution finds: the pipeline was correct in every static/dry-run check yet had a real input-delivery bug that surfaced only against a real edit control.

**Saccade refine tool (N2) wired + validated (session 4).** The last built-but-unintegrated piece is now the `refine` tool: start on a candidate point → magnified crosshair crop → nudge with compass+step (caps halve on reversal, converges) → confirm to click, with zero OS mutation until confirm, a staleness check at commit, and safety classification of whatever is under the refined point. Verified dry-run (start→move→confirm, state cleared) AND live (appended to `tests/live_smoke.py`: **PASS — mouse + keyboard + saccade end-to-end**). `saccade_confirm_below_px` is now surfaced in the manifesto as small-target guidance (no longer dead). Tool surface is now: initialize / observe / zoom / refine / act / read_text / calibrate_start / calibrate_submit / session_control.
