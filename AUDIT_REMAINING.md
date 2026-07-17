# CU-MCP wiring audit — remaining work (not yet acted upon)

Generated 2026-07-17 from a multi-agent wiring/dead-code audit (16 finder agents +
adversarial verifiers). This file lists **only what has NOT been fixed yet**, so it
can be picked up cold in a later session. The already-applied fixes are listed once
at the top so they are not redone.

**Verification legend:** `[V]` verified by an adversarial verifier agent · `[H]`
verified by hand · `[F]` finder-reported only (not independently re-verified — confirm
before acting). Line numbers are as of this commit; **symbol names are the durable
anchor** (re-grep if the tree has moved).

Entry point is `cua.server:main`; the live server exposes 9 MCP tools: `act`,
`observe`, `zoom`, `read_text`, `refine`, `initialize_computer_session`,
`calibrate_start`, `calibrate_submit`, `session_control`. `agent.py` at the repo root
is a retained v1 POC (legacy — see §8). `FINDINGS.md` is the design source of truth.

---

## Already fixed (do NOT redo)

| Item | Where |
|------|-------|
| Destructive-key gate no longer bypassed for `key_down`/`key_up` (`act` passes `combo or key` to `safety.classify`) | `server.py`, `safety.py` |
| `active_monitor_id` follows the observed monitor (multi-monitor stale-frame livelock) | `session.py:88` |
| `calibrate_submit` robust to `null`/dict answers (`list(direct_points)` instead of `[tuple(p) …]`) | `server.py` |
| Dry-run `_LOG` drained per action (unbounded-growth leak) + events surfaced on dry-run | `server.py` |
| `last_snapshot_truncated` reset at snapshot entry + read transactionally | `uia_worker.py`, `server.py` |
| Focused field name now named in the credential block reason | `safety.py`, `server.py` |
| `calibrate_submit` returns `saccade_confirm_below_px` + guidance | `server.py` |
| `force_synthetic` annotation corrected to disclose it is a reserved no-op (see A1 below for the real wiring) | `server.py:361` |

---

## 1. Held feature-wiring — changes the `act`/`calibrate` tool schema (highest value)

These are **built-but-unexposed** capabilities: the backend implements them, but no MCP
tool parameter reaches them, so a client can never use them. Each changes the tool
contract the model sees — decide *wire vs. descope* for each.

### A1. `force_synthetic` has no effect — no UIA-pattern execution path exists — [V]
`cua/server.py:361` (param), intended wiring at the execute block (~`server.py:491`).
`act`'s `force_synthetic` is now honestly documented as a no-op, but the real feature is
missing: there is no UIA-pattern invocation anywhere, so the flag gates nothing. The
`observe` output even advertises each element's available UIA patterns
(`serialize_elements`, `uia_worker.py:408-414`) and `verify.py:100` reserves
`method='uia_pattern'` — a phantom affordance.
**Wire (Phase 3):** add a pattern-execute method to `UiaWorker` beside `refresh_element`
(`uia_worker.py`), and in `act` gate it on `element is not None and not force_synthetic`,
setting `method='uia_pattern'`. **Or** leave as the documented no-op until Phase 3.

### A2. `read_text(scope=...)` ignored — `'focused'` == `'window'` — [V]
`cua/server.py:718-719` (param `scope` never read in the body; contradicts the docstring
and `README.md:60`). Extend `UiaWorker._focused_info` (`uia_worker.py:346-366`) to also
return the focused element's `runtime_id`/`value`, then when `scope=="focused"` restrict
output to that element (return its value/name, or filter the snapshot subtree by
`runtime_id` before the role-whitelist loop at ~`server.py:726-732`).

### A3. Set-of-Marks (P2) calibration leg fully built but never administered — [V]
`cua/grounding.py:355` (`generate_som_probe`) + `cua/server.py:764`
(`select_tier(dscore, None, gscore)`). `calibrate_start` issues only DIRECT+GRID and
`calibrate_submit` passes `som=None`, so the SOM branch (`grounding.py:577-586`),
`generate_som_probe`, `_draw_shape` (`:210`), `_draw_icon_row` (`:223`), `_som_bonus`
(`:303`), `SHAPES` (`:111`), `ICON_ROW_SIZES` (`:115`), and the `'SOM'` entry in
`tier_map` (`server.py:765`) are all unreachable in production. Design (H3 §5) specifies a
**conditional** P2 escalation, not a mandatory third probe.
**Wire:** in `calibrate_start` also build/store `_CALIB["som"] = gr.generate_som_probe(vw,vh)`
and return its image+queries; add a `som_ids` param to `calibrate_submit` and pass
`gr.score_ids(list(som_ids), _CALIB["som"].targets)` as `select_tier`'s 2nd arg.
**Or descope:** delete the dead `'SOM'` `tier_map` entry and record the cut in FINDINGS §18.
> Note: SOM and GRID_LADDER both map to session tier `T1`, so wiring P2 changes the
> *diagnosis + `saccade_confirm_below_px` guidance*, not the tier gate itself.

### A4. Modifier-click unreachable — [V]
`cua/input_backend.py:186` (`click(modifiers=...)`, implemented with stuck-key safety:
validate-all-before-press + always-release finally). `act` exposes no `modifiers` param,
so ctrl/shift-click is inexpressible despite `FINDINGS.md` L8 marking it SOLVED.
**Wire:** add `modifiers: list[str] | None = None` to `act` (~`server.py:346-363`), thread
through `_execute` (`server.py:546`; call site ~`:493`), pass into `inp.click(...)`
(`server.py`). Also applies to the alias actions `double_click`/`right_click`/`middle_click`.
Drag modifiers is deeper — `input_backend.drag()` (`:223`) has no `modifiers` param at all.

### A5. Horizontal scroll unreachable — [V]
`cua/input_backend.py:239` (`scroll(horizontal=...)` / the `ME_HWHEEL` branch at `:248`).
`act` flattened the designed `{up,down,left,right}` direction
(`research/v2_action_schema.json:18`) into a signed `amount`, which can't encode left/right.
**Wire:** add a `direction`/axis param to `act`, thread through `_execute`, and change the
`inp.scroll(...)` call (`server.py:567`) to pass `horizontal=<direction in (left,right)>`.

### A6. `type_text` modes + pacing unreachable; delivery method discarded — [V]
`cua/input_backend.py:326` (`type_text(mode=..., delay_ms=...)`; modes
`auto|type|per_char|paste`) and its return value. `act` calls `inp.type_text(text)` with
no overrides (`server.py:585`), so forced-paste, per-char pacing, and the per-char delay
branch (`input_backend.py:310-316`) are test-only. The `'auto'` clipboard fallback
(non-ASCII or >200 chars) *does* run, but its return (`'unicode'|'paste'`) is dropped, so
the model is never told the clipboard was clobbered (a real side effect).
**Wire:** add `mode`/`delay_ms` params to `act`, thread through `_execute` into the
`inp.type_text(...)` call, and surface the returned method in `ActionResult.method`.
Related cleanup: `safety.py:41` `_KEYBOARD_ACTIONS` lists a `"paste"` action that does not
exist in `ActionType` — the safety layer was pre-wired for this exposure.

---

## 2. Medium — dead code & internal wiring (no schema change)

- **M1. `window_diff` dead + regression** — [H] `cua/verify.py:75`. Never called (4
  finders flagged it). `act`'s inline window diff (`server.py`, `_verify_and_result`)
  computes added/removed but **not** `retitled`, regressing the documented "Agent 4"
  retitle fix. Wire `window_diff` into `_verify_and_result`, or fold retitle detection inline.
- **M2. `Probe.queries` / `meta['batch_query']` / most `Probe.meta` never posed to client** —
  [V] `cua/grounding.py:86`, `:349`. Server hand-writes the exam prompt; the `Target`
  docstring claims queries are "posed to the client." Resolve together with A3. If hand-written
  batching is intended, delete the dead `queries` (direct/grid), `meta['batch_query']`, and
  the never-read `meta` keys `sizes`/`bonus`/`scored_by` (`:348/:387/:388/:389`) + `_som_bonus`.
- **M3. `Target.size` fictional on P1/P3 probes** — [V] `cua/grounding.py:339`, `:409`.
  `_draw_crosshairs` (`:199-207`) renders every target as an identical 13-px crosshair, so
  `score_direct`'s `per_size` medians returned to the model (via `calibrate_submit`
  structured_content) imply size-dependent data the image can't produce. Drop the fictional
  `size=ICON_SIZES[i % …]` and the `per_size` stratification on the direct path (keep real
  sizes only on the SOM probe), **or** render size-varied marks. (`Target.size` the field is
  genuine only on SOM.)
- **M4. `marks_legend` dead; marks unusable for text-only** — [V] `cua/cv_marks.py:382` +
  `server.py:265` (`if screenshot:` gate). Declared Public API "for text-only clients"
  (`__all__`, module docstring) but never called; `observe(annotate='marks', screenshot=False)`
  runs no marks pipeline at all, silently ignoring `annotate`. Either lift the marks branch
  out of the `if screenshot:` gate and append `cv.marks_legend(marks)` to the text parts, or
  remove `marks_legend` from Public API and make `observe` reject `annotate='marks'` +
  `screenshot=False` instead of silently ignoring it.
- **M5. `MAX_EDGE` canonical constant inert** — [V] `cua/geometry.py:27`. `capture.py`
  hardcodes `1456` (`capture()` `:156`, `capture_monitor()` `:196`) and passes it explicitly,
  so tuning `MAX_EDGE` changes nothing in production. Import `MAX_EDGE` into `capture.py` and
  use it as the default. (Also hardcoded at `server.py:733` calibrate fallback, `cv_marks.py`
  / `grounding.py` self-tests — those are self-test-only.)
- **M6. `UiaWorker.stop()` never called** — [V] `cua/uia_worker.py:146`. The only worker
  command with no sender; the `None`-sentinel break (`:163-164`) and `CoUninitialize`
  (`:170-173`) are unreachable (shutdown relies on `daemon=True` teardown, which also means
  `finally` never runs). Delete `stop` + the sentinel/uninit blocks, **or** wire `stop` into
  `main()` after `mcp.run()` + a best-effort `old.stop()` in the `get_worker()` recycle path.
- **M7. `session.audit` / `Session.log` write-only** — [F] `cua/session.py:62`. Entries
  appended (capped 500) from `observe`/`act` but never returned/persisted — only `len()` is
  surfaced by `session_control(op='status')`. Either expose an audit-dump op or drop the trail.
- **M8. `tier` never gates behavior; `T0` unreachable** — [F] `cua/session.py:50`. `tier`
  (T0/T1/T2) is stored/echoed but no server path branches on it; `calibrate_submit` maps every
  outcome to T1/T2, so the documented `T0` text-only tier (FINDINGS/README) can't be reached.
  Decide whether T0 gating (element-only + refuse-with-diagnosis) is in scope for v2.
- **Dead methods/functions** (all [V], no production caller):
  - `Rect.center` — `geometry.py:73` (consumers read `.cx/.cy`). Safe delete.
  - `Rect.contains` — `geometry.py:76` (bounds use `clamp_point`/`intersect`). Safe delete.
  - `Rect.to_int_ltrb` — `geometry.py:91`. Safe delete; **do NOT** wire into the crop sites —
    the floor-based `int()` boxes there are intentional (round() would shift crops ≤1px).
  - `direct_to_raw` — `geometry.py:218` (`resolve_target` re-implements it). Safe delete.
  - `Session.get_frame_rgb` — `session.py:114` (consumers use `current_frame.rgb`). Safe delete.
  - `Decision.to_dict` — `safety.py:61` (server reads attrs directly). Safe delete.
  - `format_grid_label` — `geometry.py:158` (renderers inline the format). Safe delete.
  - `cell_of_point` — `geometry.py:162` (only the dry-run smoke test uses it).
  - `min_zoom_depth` — `geometry.py:208` (self-test only; keep as the spec anchor for
    `LADDER_MAX_DEPTH`).
  - `ViewTransform.quantization_bound` — `geometry.py:118` (self-test only).

---

## 3. Low — unused imports / variables / params / fields (no behavior change)

**Unused imports** (all [V]):
- `dataclasses.field` — `geometry.py:24`, `session.py:16`.
- `json` — `agent.py:1`; `grounding.py:624` (inside the `__main__` self-test).
- `import ctypes.wintypes` re-import inside `_selftest` — `uia_worker.py` (already imported at top `:24`).

**Unused variables / dead stores** (all [V] unless noted):
- `max_err` — `geometry.py:318` (self-test vestigial accumulator).
- `m = self._mod` local in `_hit_test` — `uia_worker.py:~328` (never used).
- `Session.started_at` — `session.py:60` (set, never read; `status` op surfaces no uptime).
- `Frame.captured_at` — `capture.py:92` (`default_factory=time.time`, never read; Frame never serialized).
- `Session.elements_frame_id` — `session.py:57` + write at `server.py:240` (superseded by
  RuntimeId re-resolution; the "bind for staleness" comment is misleading). Delete field + write.
- `_bootstrap.py:87` `REPORT = apply()` — [F] the DPI report dict is never read, so a
  downgraded/failed DPI setter is invisible. Either surface it (e.g. in `initialize` output) or drop the binding.

**Unused parameters** (all [V]):
- `_execute(target=...)` — `server.py:546` (positions arrive pre-resolved; drag re-resolves
  `to`). Delete the param + the 4th positional arg at both call sites (`act`, `refine`).
- `serialize_elements(interactive_only, include_offscreen)` — `uia_worker.py:386` (no caller
  passes them; under defaults the offscreen/zero-size gates are redundant with `Element.interactive`).
- `encode_webp(lossless=...)` — `capture.py:259` (never True; lossless branch unreachable —
  the "lossless raw cache" is served by in-RAM numpy frames instead). [F]
- `draw_cursor(pos_raw=...)` — `capture.py:240` (never supplied; always falls back to live
  `cursor_pos_raw()`). [F]
- `draw_grid(font_size=22)` — `render.py:39`; `draw_crosshair(gap=6, ring=12)` — `render.py:19`
  (no caller overrides; FINDINGS's "6-px gap" is effectively a constant). [F]

**Unused/dead fields** (all [V] unless noted):
- `Element.depth` — `uia_worker.py:66` (set on every node, never read; FINDINGS §5 rejected
  indented serialization). Delete field + the `depth=depth` kwarg at `:260`; keep the
  `_element_of` `depth` param (feeds the uid fallback).
- `Element.hwnd` — `uia_worker.py:67` (never read; the snapshot cache fetches
  `UIA_NativeWindowHandlePropertyId` at `:190` only to fill it). Delete field, the kwarg at
  `:260`, and drop the property from the **snapshot** cache request `:190` — **keep** it in
  `_list_windows` (`:305`) for `Window.hwnd`.
- `ActionResult.error` — [H] `verify.py:106` (never assigned; the `if self.error` guard in
  `to_dict` is permanently False). Delete field + guard.
- `_hit_test` returned `'role'` key — `uia_worker.py:344` (every caller reads only
  ok/runtime_id/name). Delete the key + the now-orphaned `ct = int(el.CurrentControlType)` at `:339`.
- `_focused_info` returned `'role'` key — `uia_worker.py:366` (still dropped after the H10 fix,
  which consumes only `is_password`+`name`). Drop the key, or use it in the block reason too.
- `Decision.allow` — `safety.py:56` (server derives permission from `hard_block`/`require_confirm`;
  only tests read `.allow`).
- `GridFrame.kind` — `session.py:40` (written by both constructors, never branched on).
- `Probe.kind` double-write — `grounding.py:83` + `meta['kind']` (`:346/:386/:423`) carry the
  same value; drop the `meta` copies (keep the field as the exported discriminator).

---

## 4. Dead / unreachable branches (all [V])

- Launcher hint `'Darwin'` + `.get()` fallback — `server.py:184`. Module is win32-only
  (`ctypes.windll` at import), so `platform.system()` is always `'Windows'`. Keep as Phase-4
  forward-compat; optionally add a one-line comment so future audits don't re-flag it.
- `safety._READONLY_ACTIONS` / `_KEYBOARD_ACTIONS` lexicon — `safety.py:41,46`. Most members
  (`observe`,`inspect`,`read_text`,`zoom`,`saccade`,`session`, and `paste`) never reach
  `classify` in the live system (only `done` is a real `ActionType`). Intentional forward-compat;
  the `"paste"` entry ties to A6.
- `classify(target_is_password=...)` half — `safety.py:83`. The server only resolves an element
  for pointer actions, never keyboard, so the `or target_is_password` half of the keyboard
  credential block can't fire from the live path (focus flag does the work). Harmless.
- `_norm` `None` sentinel — `grounding.py:505`. **Keep** — defensive; the `score_ids` `:540`
  None-guard is load-bearing for the JSON-null path from `calibrate_submit`.

---

## 5. Doc & metadata mismatches

- Server module docstring omits `refine` — [H] `server.py:3-4` lists 8 of the 9 live tools.
- `safety.py:6` module docstring + `Decision.require_confirm` comment claim confirmation is
  "MCP elicitation" — [F] no elicitation exists; the server gates via a `confirm_destructive`
  re-issue. Reword.
- `paste_text` header/docstring "Clipboard paste (explicit opt-in only)… never touches the
  clipboard" — [V] `input_backend.py:357-363` is false: `mode='auto'` (the only mode the
  caller uses) routes non-ASCII / >200-char text to the clipboard. Reword (fix docs, keep code).
- `refine(action, button)` honored only on START — [F] `server.py:604-606`. On confirm the
  values stored at start are used, so `refine(confirm=true, action='double_click')` silently
  ignores the new action. Document, or re-read on confirm.
- `README.md:69` documents dry-run as opt-in via `CUA_DRY_RUN=1` and never mentions `CUA_LIVE` —
  [F] code is fail-safe (simulated unless `CUA_LIVE=1`). An operator following the README expects
  live input and gets dry-run. Fix the README (and the "simulated, logged" wording per H8).
- `README.md:59` tool signatures drift — [F] `act(...)` omits `key`; `refine(...)` omits
  `button`/`confirm_destructive`.
- `README.md:49` documents a `T0` tier that is unreachable (see M8) — [F].
- Test-count drift — [F] `FINDINGS.md:248` says "17 pytest cases" but there are 24
  (`FINDINGS.md:289` and `README.md:104` already say 24). Reconcile `:248`.
- `FINDINGS.md:206` §13 draft still lists an `inspect(target)` tool + richer `observe`/`act`
  sub-params never built — [V]. §18 calls the schema "frozen"; reconcile the draft or annotate.
- `'diskpath'` typo — [H] `safety.py:33` is a typo-duplicate of the adjacent `'diskpart'` in
  `_DESTRUCTIVE_TEXT`; matches no real command. Delete the alternative.
- `Window.z` comment "0 = topmost" — [F] `uia_worker.py:96` is wrong (it's UIA
  root-children enumeration order, which puts the taskbar first); the field is also dropped
  before reaching the model (see below). Fix the comment or drop the field.
- `Window.rect` / `Window.z` dropped — [F] `uia_worker.py:95-96`. `observe` serializes only
  role/title/foreground marker, so the FINDINGS §12 L0 "EnumWindows + Z-order" data never
  reaches the model. Decide whether to surface or stop computing them.

---

## 6. Dependencies (`pyproject.toml`)

- **`uiautomation>=2.0.20` is unused** — [H] `pyproject.toml:12`. Never imported; v2 uses
  `comtypes` + `GetModule("UIAutomationCore.dll")` directly (`uia_worker.py:32,153`). Remove the
  dep. The `_bootstrap` comments warning about `uiautomation` import order (`__init__.py:9`,
  `_bootstrap.py:1,6`) are now stale — update or drop them too.
- **`pydantic` lacks a "POC only" marker** — [V] `pyproject.toml:10`. Imported only by the
  unpackaged `agent.py` POC (no `cua/` module imports it), yet unlike `pyautogui` (`:17`) it has
  no comment, so it reads as a v2 runtime dep. Add a "POC only" comment or move it.
- `pyautogui` (`:17`) is correctly marked POC-only and is **not** imported by any `cua/` module
  (verified) — no action.
- `__version__` (`0.2.0` in `__init__.py`/`cua/server`?) vs `pyproject version = "0.2.0"` — in
  sync; no action.

---

## 7. Tests & research artifacts

- `tests/live_smoke.py:119` — [F] `uni_ok` (accent/CJK/emoji round-trip) is computed but excluded
  from the PASS verdict (`ok = ascii_ok and refine_ok`), so a unicode-delivery regression — the
  exact bug this file exists to catch — would still report PASS. Include `uni_ok` in the verdict.
- `tests/live_smoke.py:96` — [F] `results` dict written once (`results["type_ok"]`) but never read.
- `tests/live_smoke.py:112` — [V] dead store: first `rf = s.refine(...)` is overwritten at `:115`
  before use.
- `tests/test_core.py:33` — [V] `picks` list built and appended but never read (dead accumulator).
- `tests/test_core.py:67` — [F] `test_overbleed_width` assertion is vacuous w.r.t. the behavior
  its comment describes (the clamp bound is satisfied trivially). Tighten or re-scope.
- `research/probe_truth.json`, `research/v2_action_schema.json`, `research/gen_probes.py` — [V]
  consumed by no code and `gen_probes.py` is executed by nothing, **but** all three are declared
  durable research artifacts referenced by `FINDINGS.md`. **Keep** (intentional).
- `cua/cv_marks.py:415` self-test `out_dir` — [V] hardcodes a machine/session-specific
  `C:\Users\Uzair\…\scratchpad\…` path; `python -m cua.cv_marks` fails with `PermissionError` on
  any other user/machine. Replace with the portable pattern used by `capture.py:288` /
  `grounding.py:630` (`TEMP`/`tempfile.gettempdir()`).

---

## 8. `agent.py` — v1 POC (legacy; judge intent before deleting)

Retained proof-of-concept, superseded by `cua/`. Dead code here may be acceptable, but these
were flagged; confirm the POC is still wanted before investing:
- `import json` unused (`:1`) — [V].
- `SessionState.action_count` incremented in 3 tools, never read (`:54`, writes `:392/:417/:566`) — [V].
- `SessionState.scale_factor` written (`:162/:165`), never read (`:56`) — [V].
- `ZoomState.upscale_factor` written (`:223`), never read (`:42`) — [V].
- `ActionType "done"` declared in the tool schema but `execute_action` has no handler (`:275`) — [F].
- `image_to_webp_base64` does no base64 — returns raw WEBP bytes; misleading name (`:233`) — [F].
- "15-second timeout" comments (`:366`, `:462`) but the code enforces 60.0s (`:464`) — [F].

---

## 9. Do NOT touch (intentional / verifier-refuted)

- Win32 struct fields that must be **set** for the ABI even though Python never reads them
  (e.g. `cbSize` in `capture.py`, `INPUT`/`MOUSEINPUT`/`KEYBDINPUT` fields in `input_backend.py`).
- `comtypes` COM-config attributes / `TreeScope`/`TreeFilter` assignments in `uia_worker.py`
  (they configure COM behavior; not dead).
- `ME_MOVE` (`input_backend.py:33`) and `KE_SCANCODE` (`:46`) — unused Win32 flag constants;
  low priority. Delete for tidiness **or** keep with a "retained for header completeness" comment;
  movement is via `SetCursorPos` and scancode injection is an accepted non-feature (FINDINGS §8).
- `_norm` None sentinel + `score_ids` None-guard (see §4) — defensive, load-bearing.
- `min_zoom_depth`, `quantization_bound` — self-test/spec anchors; keep unless removing the specs.

---

## 10. Pending from the audit run (not completed)

- ~74 lower-value candidates were finder-reported but **not** individually run through an
  adversarial verifier before the run was stopped (marked `[F]` above). The high-value tail was
  hand-verified (`[H]`). Re-verify any `[F]` item before acting if confidence matters.
- The **completeness-critic pass** (the "what did the audit miss?" phase — unreachable code after
  return/raise, near-duplicate implementations, swallow-and-break except handlers, default-value
  mismatches between layers, `v2_action_schema.json` vs the live `act` schema) never ran. Worth a
  dedicated pass.
