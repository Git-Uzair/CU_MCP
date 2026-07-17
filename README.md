# CU-MCP — a model-agnostic computer-use MCP server

Let **any** vision-or-text LLM operate a Windows machine, without an auxiliary
vision model on the server. The screen is read **accessibility-first** — as a text
list of on-screen elements with *exact* clickable rectangles — so even a
coordinate-blind text LLM can drive the computer. A labeled grid, a classical-CV
Set-of-Marks overlay, a zoom ladder, and a virtual-crosshair refinement loop give
pixel precision when accessibility falls short. Every action is content-hash
gated, safety-classified, and answered with a compact "what changed" summary
instead of a fresh screenshot.

The design is the result of a documented multi-agent research program; see
[`FINDINGS.md`](FINDINGS.md) for the full rationale, measurements, and the
alternatives that were ruled out.

> `agent.py` is the original grid-only proof of concept, kept for reference until
> the `cua/` package reaches full parity. New work lives in `cua/`.

## Why this exists

VLLMs are famously bad at emitting exact pixel coordinates. The POC worked around
this with a labeled grid, but that capped precision at a cell center and had a
class of silent coordinate-misroute bugs. `cua/` inverts the approach: most of a
modern OS is already machine-readable through UI Automation, so pixels become the
*fallback*, not the default — and the fallbacks are made rigorous.

## Architecture

| Layer | Module | What it does |
|-------|--------|--------------|
| Bootstrap | `cua/_bootstrap.py` | Latches Per-Monitor-v2 DPI awareness before any other lib can, so all coordinates are physical px. |
| Geometry | `cua/geometry.py` | Coordinate spaces, grid math, the corrected zoom ladder, direct-coord mode, the saccade state machine. Pure, unit-tested. |
| Capture | `cua/capture.py` | mss multi-monitor capture (correct BGRA→RGB), cursor overlay, content-hash `frame_id` (16×16 dHash). |
| Perception (primary) | `cua/uia_worker.py` | UI Automation on a dedicated MTA thread; bulk-cached element snapshots with exact rects → compact text. |
| Perception (fallback) | `cua/cv_marks.py` | Classical-CV (canny dual-level) Set-of-Marks proposals. No ML. |
| Calibration | `cua/grounding.py` | The "grounding exam" — measures a client's pointing ability and picks its interaction tier. |
| Actions | `cua/input_backend.py` | Win32 `SendInput`/`SetCursorPos` — unicode/emoji, all buttons, honest scroll. **Dry-run by default.** |
| Verification | `cua/verify.py` | Staleness gate + frame-diff change narration + `ActionResult`. |
| Safety | `cua/safety.py` | Risk classification: block credential fields, confirm destructive actions. |
| State | `cua/session.py` | Session state + target resolution (element / mark / grid / point). |
| Server | `cua/server.py` | The FastMCP tool surface. |

## Interaction tiers (works for any client)

At session start the client can take a **grounding exam** (`calibrate_start` →
`calibrate_submit`). The server shows synthetic images with server-known targets,
scores the answers, and selects:

- **T0 text-only** — element list + semantic/element actions only.
- **T1 VLLM** — grid labels + CV marks + zoom ladder.
- **T2 grounding VLLM** — direct pixel coordinates, with a saccade confirm for tiny targets.

## Tool surface

- `initialize_computer_session()` — boot + operating context (call first).
- `observe(monitor?, annotate=grid|marks|none, include_text?, screenshot?)` — the element map + window list + `frame_id` + annotated screenshot.
- `zoom(label, frame_id)` — magnified 7×7 sub-grid crop for precision.
- `refine(target?, action?, move?, step?, confirm?, cancel?)` — virtual-crosshair aiming (saccade): start on a candidate, nudge onto the exact pixel, confirm to click. Nothing fires until confirm.
- `act(action, target?, to?, text?, combo?, button?, count?, amount?, ms?, force_synthetic?, confirm_destructive?)` — one action; returns what changed.
- `read_text(scope)` — on-screen text via accessibility (no OCR).
- `calibrate_start()` / `calibrate_submit(direct_points, grid_cells)` — the grounding exam.
- `session_control(op=status|reset|dry_run_on|dry_run_off|abort)`.

`target` forms: `{"kind":"element","id":"e.."}`, `{"kind":"grid","label":"C4","frame_id":..}`,
`{"kind":"mark","id":"m3","frame_id":..}`, `{"kind":"point","view":[x,y]|"raw":[x,y],"frame_id":..}`.

## Safety

- **Dry-run when `CUA_DRY_RUN=1`** — actions are simulated, logged, and never touch the OS. Toggle live/simulated at runtime with `session_control`.
- Typing into password/credential fields is **hard-blocked** (a human must enter secrets).
- Destructive actions (delete/format lexicon, `alt+f4`, `rm -rf`-style text) require `confirm_destructive=true`.
- Content-hash staleness gate refuses to act on a screen that changed since you observed it.
- Pre-click hit-test guard flags occluded/moved targets.

## Install & run

```bash
uv sync                       # or: pip install -e .
# Windows only for the accessibility + input backends.

# Run the MCP server over stdio:
python -m cua.server          # or the console script:  cua-mcp

# Start in simulate-only mode:
CUA_DRY_RUN=1 python -m cua.server
```

Register it with an MCP client (e.g. Claude Desktop / Claude Code) as an stdio
server whose command is `cua-mcp` (or `python -m cua.server`).

### Tests

```bash
python -m pytest tests/ -q     # 17 deterministic tests, no OS input
```

Each module also has a read-only self-test: `python -m cua.<module>`
(e.g. `cua.geometry`, `cua.capture`, `cua.uia_worker`, `cua.input_backend`).

## Status

Phase 2 (Windows) is complete and **validated live** — real mouse, keyboard
(ASCII + unicode/emoji), and the saccade refine loop all verified end-to-end via
`tests/live_smoke.py`. Also passes a 4-agent correctness audit, 24 unit tests, and
a dry-run integration smoke. Pending (Phase 3/4): UIA semantic-action invocation
(Invoke/SetValue — currently synthetic input only), mixed-DPI multi-monitor
validation (dev rig is single-monitor @100%), and macOS/Linux perception backends.
See `FINDINGS.md` §16–§20 for the roadmap, audit, and live-validation record.
