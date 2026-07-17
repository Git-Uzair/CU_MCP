"""End-to-end DRY-RUN smoke test of the CU-MCP v2 server. No real input is fired
(CUA_DRY_RUN=1 -> input backend disarmed). Screenshots/UIA reads are read-only.

Run from anywhere:  python tests/smoke_dryrun.py
(Not a pytest unit test — it exercises the live desktop read-only. The pure,
CI-safe suite is tests/test_core.py.)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["CUA_DRY_RUN"] = "1"

import cua.server as s
from cua import input_backend as inp


def sc(r):
    return r.structured_content

def imgs(r):
    items = r.content if isinstance(r.content, list) else [r.content]
    return sum(1 for c in items
               if type(c).__name__ == "ImageContent" or getattr(c, "type", None) == "image")


print("== initialize ==")
r = s.initialize_computer_session()
print("dry_run:", sc(r)["dry_run"], "| tier:", sc(r)["tier"], "| monitors:", len(sc(r)["monitors"]))
assert sc(r)["dry_run"] is True

print("\n== observe (grid) ==")
r = s.observe(annotate="grid")
fid = sc(r)["frame_id"]
print("frame_id:", fid, "| interactive elements:", sc(r)["elements"], "| images:", imgs(r))
assert imgs(r) == 1 and sc(r)["elements"] >= 0

print("\n== observe (marks) ==")
r = s.observe(annotate="marks")
total_marks = sum(len(v) for v in s.SESSION.marks.values())
print("mark frames:", len(s.SESSION.marks), "total marks:", total_marks, "| images:", imgs(r))

print("\n== act: click first interactive element (dry-run) ==")
uid = next((u for u, e in s.SESSION.elements.items() if e.interactive), None)
if uid:
    inp.drain_log()
    r = s.act(action="click", target={"kind": "element", "id": uid})
    log = inp.drain_log()
    print("result:", sc(r).get("ok"), sc(r).get("method"), "| frame:", sc(r).get("frame", {}).get("summary"))
    print("input events (all DRYRUN):", all(k == "DRYRUN" for k, _ in log), log[:4])
    assert sc(r)["method"] == "dry_run"
else:
    print("(no interactive element found to click)")

print("\n== act: grid click on master frame (dry-run) ==")
inp.drain_log()
r = s.act(action="click", target={"kind": "grid", "label": "E8", "frame_id": fid})
print("result:", sc(r).get("ok"), "| events:", inp.drain_log()[:3])

print("\n== zoom into E8, then click sub-grid D4 ==")
r = s.zoom(label="E8", frame_id=fid)
zid = sc(r)["frame_id"]
print("zoom frame_id:", zid, "depth:", sc(r)["depth"], "| images:", imgs(r))
inp.drain_log()
r = s.act(action="click", target={"kind": "grid", "label": "D4", "frame_id": zid})
print("sub-grid click:", sc(r).get("ok"), "| events:", inp.drain_log()[:3])

print("\n== act: type unicode text (dry-run) ==")
inp.drain_log()
r = s.act(action="type_text", text="Hello 世界 \U0001F600")  # non-ASCII -> clipboard paste path
log = inp.drain_log()
print("type result:", sc(r).get("ok"), "| input log:", [d for k, d in log if "paste" in d or d.startswith("uni")])

print("\n== act: key chord ctrl+s (dry-run) ==")
inp.drain_log()
r = s.act(action="key", combo="ctrl+s")
print("key result:", sc(r).get("ok"), "| events:", inp.drain_log())

print("\n== act: scroll down 3 notches at a point (dry-run) ==")
inp.drain_log()
r = s.act(action="scroll", amount=-3, target={"kind": "point", "view": [700, 400], "frame_id": fid})
print("scroll result:", sc(r).get("ok"), "| events:", inp.drain_log())

print("\n== act: point/view click on master frame (T2 direct-style, dry-run) ==")
inp.drain_log()
r = s.act(action="click", target={"kind": "point", "view": [728, 410], "frame_id": fid})
log = inp.drain_log()
print("point click:", sc(r).get("ok"), "| move event:", [d for k, d in log if d.startswith("move")])

print("\n== safety: destructive text needs confirmation, then proceeds ==")
r = s.act(action="type_text", text="rm -rf /important")
print("without confirm:", sc(r).get("error"), "|", sc(r).get("risk"))
assert sc(r).get("error") == "needs_confirmation"
inp.drain_log()
r = s.act(action="type_text", text="rm -rf /important", confirm_destructive=True)
print("with confirm:", sc(r).get("ok"), "| typed events:", sum(1 for k, d in inp.drain_log() if d.startswith("uni")))

print("\n== refine (saccade) start -> nudge -> confirm (dry-run) ==")
r = s.refine(target={"kind": "point", "view": [700, 400], "frame_id": fid}, action="click")
print("start aiming:", sc(r).get("aiming"), "point:", sc(r).get("point"), "| images:", imgs(r))
r = s.refine(move="E", step="small")
print("nudge E small ->", sc(r).get("point"), "round", sc(r).get("round"))
inp.drain_log()
r = s.refine(confirm=True)
print("confirm:", sc(r).get("ok"), "| click events:", [d for k, d in inp.drain_log() if "left" in d])
assert s.SESSION.saccade is None

print("\n== grounding exam (perfect client -> DIRECT/T2) ==")
r = s.calibrate_start()
direct = s._CALIB["direct"]; grid = s._CALIB["grid"]
dpts = [[t.cx, t.cy] for t in direct.targets]
# perfect grid answers from truth labels
import cua.geometry as geo
gcells = []
for t in grid.targets:
    gr_, gc_ = geo.cell_of_point(t.cx, t.cy, geo.Rect(0,0, s.SESSION.current_frame.view.view_w, s.SESSION.current_frame.view.view_h), 16, 9)
    gcells.append(geo.format_grid_label(gr_, gc_))
r = s.calibrate_submit(direct_points=dpts, grid_cells=gcells)
print("calibrated:", sc(r)["mode"], "tier", sc(r)["tier"], "| direct median err:", round(sc(r)["direct"]["median_err"],2))

print("\n== session status ==")
r = s.session_control(op="status")
print(r.content)

print("\nALL SMOKE CHECKS PASSED (no real input was fired).")
