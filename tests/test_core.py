"""Deterministic unit tests for CU-MCP v2 (no OS input; safe to run anywhere).

Run: python -m pytest tests/ -q   (from the repo root)
"""
import math

import numpy as np

from cua import geometry as geo
from cua import safety, verify
from cua import capture as cap
from cua import cv_marks as cv
from cua import grounding as gr


# ── geometry ─────────────────────────────────────────────────────────────────
def test_rk_table_matches_findings():
    # 1440p, g=5: r0=80, r1=22.4, r2=6.272 (FINDINGS §7, Agent 5 recomputation)
    assert geo.click_error_bound(160, 5, 0) == 80
    assert abs(geo.click_error_bound(160, 5, 1) - 22.4) < 1e-9
    assert abs(geo.click_error_bound(160, 5, 2) - 6.272) < 1e-9
    # g=7 reaches a 16px target (half=8) at k=2 for 1440p, per the study
    assert geo.min_zoom_depth(160, 7, 8.0) == 2


def test_closed_form_matches_recurrence():
    import random
    rng = random.Random(7)
    base = geo.Rect(0, 0, 2560, 1440)
    for _ in range(500):
        rect, cols, rows = base, geo.MASTER_COLS, geo.MASTER_ROWS
        depth = rng.randint(1, 4)
        picks = []
        for _lvl in range(depth):
            r, c = rng.randrange(rows), rng.randrange(cols)
            picks.append((r, c, cols, rows))
            rect = geo.cell_crop(rect, r, c, cols, rows)
            cols = rows = geo.SUB_GRID
        # width after k levels: c0*(1+2b)*rho^(k-1), rho=(1+2b)/g
        beta = geo.OVERBLEED
        c0 = 2560 / geo.MASTER_COLS
        rho = (1 + 2 * beta) / geo.SUB_GRID
        expected_w = (1 + 2 * beta) * c0 * rho ** (depth - 1)
        assert abs(rect.w - expected_w) < 1e-6


def test_view_roundtrip_exact():
    vt = geo.compute_view_transform(geo.Rect(0, 0, 2560, 1440))
    assert vt.view_w == 1456 and vt.view_h == 819
    for vx in range(0, vt.view_w, 7):
        rx, _ = vt.view_to_raw(vx, 0)
        vx2, _ = vt.raw_to_view(rx, 0)
        assert round(vx2) == vx


def test_cell_center_exact():
    # E8 on 2560x1440 master grid -> (1200, 720) exactly
    r, c = geo.parse_grid_label("E8", 16, 9)
    x, y = geo.cell_center(geo.Rect(0, 0, 2560, 1440), r, c, 16, 9)
    assert (x, y) == (1200.0, 720.0)


def test_overbleed_width():
    rect = geo.Rect(0, 0, 1600, 900)
    crop = geo.cell_crop(rect, 0, 0, 16, 9, beta=0.2, bounds=rect)
    # cell is 100 wide; +20% each side but clamped at the left edge to bounds
    assert crop.w <= (1 + 2 * 0.2) * 100 + 1e-9


def test_grid_label_frame_binding():
    # The POC's L2 bug: 'C3' is valid in BOTH grids but maps to different cells.
    # v2 fix: the caller supplies the grid dims of the issuing frame, so there is
    # no ambiguity — the same label resolves per-frame.
    assert geo.parse_grid_label("C3", 16, 9) == (2, 2)
    assert geo.parse_grid_label("C3", 7, 7) == (2, 2)
    center_master = geo.cell_center(geo.Rect(0, 0, 2560, 1440), 2, 2, 16, 9)
    center_sub = geo.cell_center(geo.Rect(1088, 608, 224, 224), 2, 2, 7, 7)
    assert center_master != center_sub  # same label, different frame -> different point


def test_grid_label_validation():
    import pytest
    with pytest.raises(ValueError):
        geo.parse_grid_label("Z9", 16, 9)   # row out of range
    with pytest.raises(ValueError):
        geo.parse_grid_label("A99", 16, 9)  # col out of range
    with pytest.raises(ValueError):
        geo.parse_grid_label("4", 16, 9)    # malformed


def test_saccade_converges():
    target = (33.0, -21.0)
    st = geo.SaccadeState(0.0, 0.0)
    for _ in range(geo.SACCADE_MAX_ROUNDS):
        dx, dy = target[0] - st.x, target[1] - st.y
        if abs(dx) < 2 and abs(dy) < 2:
            break
        d = ("E" if dx > 0 else "W") if abs(dx) >= abs(dy) else ("S" if dy > 0 else "N")
        st.apply_move(d, "large")
    assert math.hypot(st.x - target[0], st.y - target[1]) < 4.0


def test_point_view_on_zoom_frame_inverts_display_upscale():
    # Regression: a zoom crop shown magnified must invert the upscale for view
    # coords, else a point/view click on a zoom frame lands at the wrong pixel.
    from cua.session import Session, GridFrame
    crop = geo.Rect(1088, 608, 224, 224)          # E8 crop on 2560x1440
    disp = 672                                     # displayed at 3x (224*3)
    view = geo.ViewTransform(scale=crop.w / disp, origin_x=crop.x, origin_y=crop.y,
                             view_w=disp, view_h=disp, region=crop)
    s = Session()
    s.grids["z"] = GridFrame("z", crop, 7, 7, "zoom", 1, b"", 1, view=view)
    # center of the displayed image -> center of the crop (== E8 center)
    x, y, _e, _f = s.resolve_target({"kind": "point", "view": [disp / 2, disp / 2], "frame_id": "z"})
    assert (round(x), round(y)) == (1200, 720)
    # top-left of displayed image -> crop origin
    x0, y0, _e, _f = s.resolve_target({"kind": "point", "view": [0, 0], "frame_id": "z"})
    assert (round(x0), round(y0)) == (1088, 608)


def test_saccade_anti_oscillation():
    st = geo.SaccadeState(0.0, 0.0)
    st.apply_move("E", "large")
    cap_after_east = st.cap_x
    st.apply_move("W", "large")  # reversal -> cap must halve
    assert st.cap_x == cap_after_east / 2.0


# ── safety ───────────────────────────────────────────────────────────────────
def test_safety_password_hard_block():
    d = safety.classify("type_text", target_is_password=True, text="secret")
    assert d.hard_block and not d.allow


def test_safety_destructive_confirm():
    assert safety.classify("click", target_name="Delete file").require_confirm
    assert safety.classify("type_text", text="rm -rf /").require_confirm
    assert safety.classify("key", combo="alt+f4").require_confirm


def test_safety_destructive_coverage_gaps_closed():
    # right/middle-click and drag on destructive targets must also confirm
    assert safety.classify("right_click", target_name="Remove").require_confirm
    assert safety.classify("middle_click", target_name="Uninstall app").require_confirm
    # drag destination name is inspected, not just the source
    assert safety.classify("drag", target_name="report.doc", dest_name="Recycle Bin").require_confirm
    # held-key destructive path
    assert safety.classify("key_down", combo="delete").require_confirm
    # broadened text lexicon
    assert safety.classify("type_text", text="git push --force").require_confirm
    assert safety.classify("type_text", text="DROP TABLE users").require_confirm


def test_safety_credential_block_paths():
    # focused password field blocks ALL keyboard-bearing actions, not just type_text
    assert safety.classify("type_text", focus_is_password=True, text="x").hard_block
    assert safety.classify("key", focus_is_password=True, combo="a").hard_block
    assert safety.classify("key_down", focus_is_password=True, combo="a").hard_block
    # credential-titled window blocks keyboard even without the focus flag
    assert safety.classify("key", combo="a", window_title="Sign in - Bank").hard_block


def test_safety_benign_allow():
    assert safety.classify("click", target_name="Save").allow
    assert safety.classify("scroll").allow
    assert safety.classify("observe").risk == safety.READ_ONLY


# ── verify + capture hashing ─────────────────────────────────────────────────
def test_diff_regions():
    a = np.zeros((200, 300, 3), dtype=np.uint8)
    b = a.copy()
    b[20:60, 40:160] = 255
    r = verify.diff_regions(a, b)
    assert r["regions"] == 1 and r["pct_changed"] > 0
    assert verify.diff_regions(a, a.copy())["regions"] == 0


def test_staleness_gate():
    a = np.zeros((300, 400, 3), dtype=np.uint8)
    b = a.copy()
    b[50:120, 100:300] = 255
    ha, hb = cap.compute_dhash(a), cap.compute_dhash(b)
    assert cap.hamming(ha, ha) == 0
    assert verify.is_stale(ha, ha)[0] is False
    assert verify.is_stale(ha, hb)[0] is True


# ── cv marks (determinism) ───────────────────────────────────────────────────
def test_cv_marks_deterministic_and_finds_boxes():
    img = np.zeros((400, 600, 3), dtype=np.uint8)
    for (x, y) in [(50, 50), (200, 120), (400, 300)]:
        img[y:y + 40, x:x + 80] = 220
    m1 = cv.detect_marks(img, min_side_px=6)
    m2 = cv.detect_marks(img, min_side_px=6)
    assert len(m1) >= 3
    assert [(m.x, m.y, m.w, m.h) for m in m1] == [(m.x, m.y, m.w, m.h) for m in m2]


# ── input backend (clean errors, no partial state; all dry-run) ──────────────
def test_input_clean_errors_not_keyerror():
    import pytest
    from cua import input_backend as inp
    assert not inp.is_armed()  # tests must never arm
    with pytest.raises(ValueError):
        inp.key_down("bogus")
    with pytest.raises(ValueError):
        inp.key_down("")
    with pytest.raises(ValueError):
        inp.press("ctrl+bogus")
    with pytest.raises(ValueError):
        inp.mouse_down(0, 0, "nope")
    with pytest.raises(ValueError):
        inp.type_text("x", mode="bad")


def test_type_text_method_routing():
    # Evidence-based routing (validated live): ASCII short -> SendInput unicode;
    # non-ASCII or very long -> clipboard paste (SendInput corrupts bulk unicode).
    from cua import input_backend as inp
    assert not inp.is_armed()
    assert inp.type_text("hello world", mode="auto") == "unicode"      # ascii short
    assert inp.type_text("café 中\U0001F600", mode="auto") == "paste"  # non-ascii
    assert inp.type_text("x" * 250, mode="auto") == "paste"            # very long
    assert inp.type_text("café", mode="type") == "unicode"        # forced SendInput
    assert inp.type_text("hi", mode="paste") == "paste"                # forced clipboard
    import pytest
    with pytest.raises(ValueError):
        inp.type_text("x", mode="bogus")


def test_type_unicode_batches_events():
    # The bulk-unicode fix: default path emits ONE batched SendInput (not one call
    # per character, which overran the target and corrupted the stream).
    from cua import input_backend as inp
    inp.drain_log()
    inp.type_unicode("abcdef中\U0001F600")   # dry-run
    log = inp.drain_log()
    assert len(log) == 1 and log[0][1].startswith("uni_batch")


def test_input_bad_modifier_leaves_nothing_pressed():
    import pytest
    from cua import input_backend as inp
    inp.drain_log()
    with pytest.raises(ValueError):
        inp.click(100, 100, modifiers=["ctrl", "bogus"])  # must validate before pressing
    log = inp.drain_log()
    # No modifier-down should have been emitted (validation happens first).
    assert not any("mod_down" in d for _k, d in log)


# ── grounding (determinism + tier selection) ─────────────────────────────────
def test_grounding_deterministic():
    p1 = gr.generate_direct_probe(1456, 819, seed=42)
    p2 = gr.generate_direct_probe(1456, 819, seed=42)
    assert [(t.cx, t.cy) for t in p1.targets] == [(t.cx, t.cy) for t in p2.targets]


def test_grounding_tier_selection():
    p = gr.generate_direct_probe(1456, 819)
    perfect = [(t.cx, t.cy) for t in p.targets]
    assert gr.select_tier(gr.score_direct(perfect, p.targets), None, None)["tier"] == "DIRECT"
    import random
    rng = random.Random(1)
    rand = [(rng.randint(0, 1456), rng.randint(0, 819)) for _ in p.targets]
    assert gr.select_tier(gr.score_direct(rand, p.targets), None,
                          {"accuracy": 0.1, "n": 12, "correct": 1})["tier"] == "GRID_LADDER"
