# Agent 2 Report — H2: Model-Free Visual Parsing (classical-CV Set-of-Marks)

## Mission

Establish the maximum achievable deterministic (no neural nets, no ML OCR) visual element detection quality for Set-of-Marks (SoM) overlays, as the fallback perception layer for surfaces where accessibility APIs fail. Five candidate generators + merge stage, scored against read-only UIA ground truth on real frames from this machine (2560x1440, DPI 96/100%, single monitor), with per-frame runtime at full res vs 1456px, an actual rendered overlay judged for legibility, and an adversarial miss analysis.

## What I actually ran

All artifacts under `C:/Users/Uzair/AppData/Local/Temp/claude/D--Dev-Uzair-CU-MCP/c41765ad-f80e-4fb4-962a-bb0449280d24/scratchpad/agent2-cv/`.

1. Read `D:/Dev/Uzair/CU_MCP/agent.py` (ground truth on POC: 16x9 master grid, 5x5 sub-grid, cell-center clicks, WEBP q80, 1456px rule).
2. `capture_frame.py` — sets `SetProcessDpiAwarenessContext(-4)` (PerMonitorV2) *before* any capture, grabs primary monitor via `mss`, saves lossless PNG at 2560x1440 + bicubic 1456x819, then walks the target window with `uiautomation.WalkControl` (read-only: BoundingRectangle, ControlTypeName, IsEnabled, IsOffscreen, IsKeyboardFocusable only — no patterns invoked).
   - **frame1**: foreground window = an Electron chat app (`Chrome_WidgetWin_1`, rect −7,0,1287,1399), 570 UIA elements in 538 ms. mss capture 347 ms (first call) / 96–98 ms after.
   - **frame2**: `cmd //c start ms-settings:` **failed silently** — Settings never opened; frame2 is a duplicate desktop capture (kept as evidence).
   - **frame3**: `powershell Start-Process 'ms-settings:'` worked; captured with Settings as UIA root (`ApplicationFrameWindow`, rect 1344,175,2560,1116 — dark flat WinUI, **overlapping other windows**), 152 elements in 255 ms. Killed afterward: `Stop-Process -Name SystemSettings` → verified `SETTINGS CONFIRMED DEAD`.
3. `analyze.py` (round 1) and `analyze2.py` (round 2, tuned): 5 generators + merge, scored vs UIA-interactive GT at both resolutions.
4. `overlay_and_misses.py`: rendered numbered SoM overlays → `frame{1,3}_som.webp` (q80), listed + montaged every missed GT element (`missed_crops.png`, `frame*_debug_misses.png`), which I read back visually.

## Measurements

**Ground truth** (interactive UIA types: Button/CheckBox/ComboBox/Edit/Hyperlink/ListItem/MenuItem/RadioButton/Slider/Spinner/SplitButton/TabItem/TreeItem; enabled, not offscreen, clipped to window∩screen). Leaf = doesn't contain another GT element.

| frame | window | GT | leaf GT | walk ms |
|---|---|---|---|---|
| frame1 | Electron chat app (dense, dark) | 68 | 62 | 538 |
| frame3 | Settings (flat dark WinUI, overlapped) | 40 | 36 | 255 |

**Round-2 (tuned) pipeline scores.** `cH-leaf` = fraction of leaf GT with some proposal center inside it (the metric that matters — v2 clicks centers). `pcp` = fraction of proposals whose center lands in any GT (mark efficiency). `rec/prec@.5` = IoU≥0.5 one-to-one matching.

frame1 @1456 (GT=68, leaf=62):

| pipeline | raw | kept | rec@.5 | prec@.5 | cH-leaf | pcp | ms |
|---|---|---|---|---|---|---|---|
| canny (dual-level) | 828 | 69 | 0.368 | 0.362 | **0.613** | 0.652 | **13.1** |
| mser (dual-polarity) | 353 | 228 | 0.147 | 0.044 | 0.548 | 0.408 | 87.9 |
| adaptive (dual-polarity) | 373 | 65 | 0.059 | 0.062 | 0.468 | 0.492 | 14.4 |
| gradient | 233 | 45 | 0.147 | 0.222 | 0.323 | 0.533 | 16.5 |
| quant (posterize 512c) | 3059 | 275 | 0.0 | 0.0 | 0.258 | 0.367 | 109.1 |
| UNION (priority merge) | 4846 | 183 | 0.368 | 0.137 | 0.613 | 0.492 | 241.0 |

frame3 @1456 (GT=40, leaf=36):

| pipeline | raw | kept | rec@.5 | prec@.5 | cH-leaf | pcp | ms |
|---|---|---|---|---|---|---|---|
| canny | 819 | 96 | 0.150 | 0.062 | **0.917** | 0.740 | **15.6** |
| mser | 341 | 55 | 0.100 | 0.073 | 0.639 | 0.618 | 87.7 |
| adaptive | 458 | 81 | 0.275 | 0.136 | 0.750 | 0.617 | 15.0 |
| gradient | 253 | 66 | 0.150 | 0.091 | 0.806 | 0.758 | 16.9 |
| quant | 3193 | 73 | 0.0 | 0.0 | 0.583 | 0.521 | 130.6 |
| UNION | 5064 | 117 | 0.150 | 0.051 | 0.917 | 0.692 | 265.8 |

**Full-res (2560x1440) vs 1456px** — downscale is *better and cheaper*:

| | canny cH-leaf | canny ms | union ms (pipelines) |
|---|---|---|---|
| frame1 full | 0.548 | 23.5 | 425 |
| frame1 1456 | 0.613 | 13.1 | 241 |
| frame3 full | 0.889 | 24.8 | 443 |
| frame3 1456 | 0.917 | 15.6 | 266 |

(Unoptimized pure-Python NMS/containment merge added 380–660 ms on union inputs — implementation artifact, vectorizable; canny-only merge was 19–27 ms.)

**Phantom-adjusted center-hit** (see Analysis): frame1 visible-leaf = 48, hit 38 → **0.79**; frame3 all misses real → **0.917**.

**Token/byte economy** (1456x819):

| item | bytes | ~tokens |
|---|---|---|
| plain frame WEBP q80 | 103,118 / 107,054 | 1590 (w*h/750) |
| SoM overlay WEBP q80 | 125,160 / 131,162 (**+21%** bytes) | 1590 (unchanged) |
| text legend, 150 marks `id:(cx,cy)` | 1,981 chars | ~495 |
| text legend, 117 marks | 1,650 chars | ~412 |
| marks per true leaf target | canny 1.4x (frame1) – 2.7x (frame3); union 3.1–3.3x | — |

## Analysis and calculations

- **Center-hit is the only honest metric; IoU@0.5 recall maxes at 0.37.** CV boxes are glyph-cluster/edge-blob sized; UIA extents are full row/control bounds. CV-SoM proposals are *click anchors*, not element extents. Any v2 op needing true extents (drag-select, bounding checks) cannot come from this layer.
- **Canny (dual-level: 3x3-dilated edge boxes + 25px horizontal-close line boxes) dominates.** It alone equals the 5-pipeline union's coverage on both frames (0.613/0.917) at 1/15th the compute and 1/2.6th the marks. MSER, adaptive, quant, gradient added **zero** coverage on top of it. Union with naive keep-smaller NMS was actively *worse* in round 1 (0.875 vs canny 0.95 cH-all on frame3) because tiny junk fragments displaced good boxes — fixed only by priority-ordered NMS, and even then union merely ties canny.
- **GT contamination discovery (matters beyond H2):** of frame1's 24 missed leaf elements, I visually verified via raw-pixel crops that **14 are UIA phantoms** — 8 collapsed-sidebar buttons whose rects contain completely different rendered content ("Customize", "Recents": body text renders there), and 6 hover-only affordances ("Copy message", "Pin as chapter", "Move") invisible at capture. All report `IsOffscreen=False, IsEnabled=True`. So ~**23% of this Electron app's "interactive" UIA leaf rects were unclickable-as-seen**. This inflates CV miss rates and — more importantly — will poison H1 accessibility textualization and H5 semantic actions with invisible targets.
- **Real misses (10 on frame1, 3 on frame3) cluster in exactly 4 classes:** (1) in-body-text hyperlinks/link-buttons (88x19px "FINDINGS.md" x2 — the horizontal line-merge swallows the link into a longer text-line box whose center falls outside the link); (2) low-contrast icon-only buttons 19–31px (titlebar sidebar/search icons, unnamed 24px Settings icon); (3) tiny dense list rows 14–16px tall inside a flyout; (4) dim small flat text controls ("Rename" gray-on-dark hyperlink; a bottom-edge-clipped 419x20 flat button).
- **Downscaling to 1456px improves quality** (+0.03–0.07 cH-leaf) while halving cost — morphology kernels cover proportionally more UI at 1456, and it's the frame v2 ships anyway. Full-res CV is strictly worse. **Run CV on the 1456 frame, map to physical via one scale factor.**
- Overlay legibility (I read both overlays back): 13px numbered chips are legible at 1456px for a Claude-class VLLM on both light and dark content, at 117–150 marks. Failure mode: in icon strips and thumbnail grids the chip **occludes the very element it marks**; dense text areas get crowded but stay readable. 150 is a practical ceiling; frame1 hit my cap.
- Mark efficiency: pcp 0.65–0.74 for canny means ~1/3 of marks sit on non-interactive text/decoration — tolerable for a perception layer (text lines are legitimate read targets), but marks-per-target 1.4–2.7x means the model must still *choose* among near-duplicates.

## Verified-working (on THIS machine)

- `SetProcessDpiAwarenessContext(-4)` + `mss` capture: exact 2560x1440 physical pixels, 96–98 ms/frame steady-state; `GetDpiForSystem()=96`; single monitor; **mss frames contain no cursor** (cursor was at (1260,56) per `GetCursorPos`, absent from pixels).
- Read-only `uiautomation.WalkControl` with per-element property reads: 570 elements/538 ms (Electron), 152/255 ms (WinUI Settings) — no COM errors, no STA warnings from `uiautomation` itself.
- Canny dual-level generator: 13–16 ms at 1456x819, 0.61–0.92 leaf center-hit (0.79–0.92 phantom-adjusted).
- End-to-end SoM overlay render (PIL) + WEBP q80 export: 125–131 KB, legible numbered marks.
- Launch/kill of Settings via PowerShell `Start-Process 'ms-settings:'` / `Stop-Process -Name SystemSettings` (kill verified).

## Dead ends and failures

- **`cmd //c start ms-settings:` from git-bash silently did nothing** — 5 s wait, no window, no process; frame2 wasted (evidence: frame2 root = same Electron window, `walk_ms` 5495 including the failed 5 s `Exists()` search). PowerShell launch required.
- **Color-quantization (posterize-512 + per-color CC) is a failure as a detector**: 15k–48k raw boxes, 80–347 ms, 0.0 IoU-recall, ≤0.58 center-hit, and in round 1 its fragments actively degraded the union under keep-smaller NMS. Dark flat themes quantize into a handful of giant sheets plus noise.
- **MSER underperforms its reputation on real desktop frames**: single-polarity found only 119–129 regions at full res on dark theme; dual-polarity fixed detection but line-merged blobs still hit only 0.55–0.64 leaf center-hit at 6x canny's cost (88–249 ms).
- **Union of all five generators is not better than canny alone** — measured tie at 2.6x mark count and 15x compute. "More generators = more recall" is false here.
- **IoU≥0.5 scoring vs UIA extents is structurally unwinnable for CV** (max 0.37) — reported as evidence, not tuned away.
- Round-1 naive merge (keep-smaller NMS, aggressive containment collapse) made the union *worse* than its best member — merge policy is not a detail.
- Pure-Python O(n²) merge cost up to 660 ms — unshippable as written; needs vectorization.

## Design recommendation for v2

1. **Adopt CV-SoM as tier-3 fallback only** (after UIA/H1, before blind grid): single **canny dual-level** generator on the 1456px frame (13–16 ms), size/aspect filters in physical space (min side ~12 phys px, max 40% screen, AR ≤25), vectorized NMS\@0.55 + containment collapse, cap ~150 marks. Skip MSER/quant/gradient/adaptive — measured zero marginal coverage.
2. **Server holds `mark_id → physical center` map** (A3); expose `click(mark=N)`. Image overlay for VLLM tiers; for text-only tiers emit the legend instead of the image (~3–4 chars/mark ≈ 495 tokens for 150 marks vs 1590+ for the image) — though without pixels a text-only client gets anchors with no semantics, so pair legend entries with UIA text when available.
3. **Marks are per-frame nonces** — regenerate on every capture, reject stale ids (fixes the POC's zoom-survives-click class of bugs by construction).
4. **Zoom synergy**: after `zoom_in`, re-run the same canny pass on the zoomed crop; the 4 real-miss classes (small icons, dim links, 14px rows) all become detectable at 3–5x magnification. This turns CV-SoM + existing zoom ladder into a two-stage detector with no new machinery.
5. **Gap-fill hybrid**: on surfaces where UIA works partially, only emit CV marks whose centers fall *outside* all UIA rects — cuts mark count and reserves numbers for the blind spots.
6. **Treat CV boxes as anchors, never extents** (IoU evidence above).
7. **For H1/H5 (cross-hypothesis, from the phantom finding): UIA rects must be visibility-checked before being offered as targets** — `IsOffscreen` is insufficient on Electron; ~23% of leaf interactive rects were visually absent.
8. **Active probes (design-only, NOT executed — they inject input):** (a) cursor-shape sampling: programmatic hover over a candidate center, read `GetCursorInfo` handle (IDC_HAND→link, IBEAM→text, ARROW→inert) — would deterministically resolve the in-text-link and flat-button miss classes; (b) hover screenshot-diff to reveal hover-only affordances (also the phantom detector). Both mutate cursor state → must sit behind v2's safety gating tier.

**Verdict: yes, good enough as a fallback, with quantified limits.** 92% leaf coverage on flat dark WinUI, ~79% (visible-adjusted) on a dense Electron app, at 13–16 ms/frame with ~1.4–2.7 marks per true target — but it will systematically miss dim icon buttons and in-text links until zoomed, and it cannot see hover-only UI at all (nothing passive can). Best recall-per-proposal-per-millisecond: canny dual-level alone.

## Open questions

1. **The unmeasurable core case**: canvas/games/remote desktops have no UIA GT *by definition* — the domain this fallback exists for couldn't be scored here. Needs human-labeled frames or click-outcome telemetry in v2.
2. **Boundary question (flagging, not adopting)**: `Windows.Media.Ocr` is an OS-shipped ML model. It would directly fix the in-text-link miss class via word boxes. Does A1 exclude it?
3. Label placement optimization — chips occluded small icons in dense strips; needs a collision-aware placer (offset/leader-line), untested.
4. Both frames were dark-theme with the desktop mostly covered; light theme and icons-on-busy-wallpaper remain unmeasured (expect canny to do *better* on light theme — higher text contrast).
5. Mark overflow policy: frame1 hit the 150 cap on half a screen; region-scoped SoM ("marks within master cell C4 only") or two-pass coarse→fine needs a protocol decision.
6. Frame1's UIA walk (538 ms) ran ~1–2 s after capture on a live app — minor GT drift possible; Settings frame is drift-free. Worth re-running with capture+walk interleaved per-window in v2 calibration.

Artifacts: `capture_frame.py`, `analyze.py`, `analyze2.py`, `overlay_and_misses.py`, `frame{1,2,3}_{full,1456}.png`, `frame{1,3}_uia.json`, `frame{1,3}_{full,1456}_results{,2}.json`, `frame{1,3}_som.webp`, `frame{1,3}_debug_misses.png`, `missed_crops.png` — all in `C:/Users/Uzair/AppData/Local/Temp/claude/D--Dev-Uzair-CU-MCP/c41765ad-f80e-4fb4-962a-bb0449280d24/scratchpad/agent2-cv/`.