"""Generate reproducible calibration-probe ('grounding exam') images.
All parameters fixed; seed=42. Output: PNG images + ground-truth JSON.
Canvas = VIEW size for a 2560x1440 screen: 1456x819.
"""
import json
import random
import string
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = Path(__file__).parent
W, H = 1456, 819          # VIEW canvas (matches 2560x1440 downscale)
SEED = 42
N_TARGETS = 12
MARGIN = 60               # keep targets away from edges
MIN_SEP = 120             # min pairwise distance, px
BG = (128, 128, 128)      # neutral mid-gray
PALETTE = [               # 12 distinct, high-contrast-on-gray colors
    (220, 50, 47), (38, 139, 210), (133, 153, 0), (211, 54, 130),
    (42, 161, 152), (203, 75, 22), (108, 113, 196), (181, 137, 0),
    (0, 43, 54), (253, 246, 227), (88, 110, 117), (255, 255, 255),
]
ICON_SIZES = [16, 20, 24, 28, 32, 40, 48]  # common UI hit-target sizes, px

def poisson_points(rng, n, w, h, margin, min_sep):
    pts = []
    attempts = 0
    while len(pts) < n and attempts < 20000:
        attempts += 1
        x = rng.randint(margin, w - margin)
        y = rng.randint(margin, h - margin)
        if all((x - px) ** 2 + (y - py) ** 2 >= min_sep ** 2 for px, py in pts):
            pts.append((x, y))
    assert len(pts) == n, "could not place all targets"
    return pts

def font(sz):
    try:
        return ImageFont.load_default(size=sz)
    except TypeError:
        return ImageFont.load_default()

rng = random.Random(SEED)
targets = poisson_points(rng, N_TARGETS, W, H, MARGIN, MIN_SEP)
truth = {"canvas": [W, H], "seed": SEED, "targets": []}

# ---------- P1: direct-pointing exam (crosshairs + id badges) ----------
img1 = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img1)
for i, (x, y) in enumerate(targets):
    col = PALETTE[i % len(PALETTE)]
    arm = 13
    d.line([(x - arm, y), (x + arm, y)], fill=(0, 0, 0), width=1)
    d.line([(x, y - arm), (x, y + arm)], fill=(0, 0, 0), width=1)
    d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=col)
    # id badge offset NE so it never covers the target point
    d.text((x + 18, y - 18), str(i + 1), fill=(0, 0, 0), font=font(18),
           anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    truth["targets"].append({"id": i + 1, "x": x, "y": y, "color": col})
img1.save(OUT_DIR / "probe_P1_direct.png")

# ---------- P2: SoM discrimination exam (shapes of graded sizes + id badges + icon row) ----------
img2 = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img2)
shapes = ["square", "circle", "triangle", "diamond"]
truth["som"] = []
for i, (x, y) in enumerate(targets):
    col = PALETTE[i % len(PALETTE)]
    size = ICON_SIZES[i % len(ICON_SIZES)]
    s = size // 2
    shape = shapes[i % len(shapes)]
    if shape == "square":
        d.rectangle([x - s, y - s, x + s, y + s], fill=col, outline=(0, 0, 0))
    elif shape == "circle":
        d.ellipse([x - s, y - s, x + s, y + s], fill=col, outline=(0, 0, 0))
    elif shape == "triangle":
        d.polygon([(x, y - s), (x - s, y + s), (x + s, y + s)], fill=col, outline=(0, 0, 0))
    else:
        d.polygon([(x, y - s), (x + s, y), (x, y + s), (x - s, y)], fill=col, outline=(0, 0, 0))
    d.text((x + s + 12, y - s - 8), str(i + 1), fill=(0, 0, 0), font=font(18),
           anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    truth["som"].append({"id": i + 1, "x": x, "y": y, "shape": shape,
                         "size": size, "color": col, "bbox": [x - s, y - s, x + s, y + s]})
# icon row: 8 small glyphs at fixed y, sizes 16..48 - tests small-target acuity
truth["icon_row"] = []
iy = H - 40
for j, size in enumerate([16, 20, 24, 28, 32, 40, 48, 24]):
    ix = 120 + j * 160
    s = size // 2
    d.rectangle([ix - s, iy - s, ix + s, iy + s], outline=(30, 30, 30), width=2)
    d.line([(ix - s + 3, iy), (ix + s - 3, iy)], fill=(30, 30, 30), width=2)
    d.text((ix, iy - s - 14), string.ascii_uppercase[j], fill=(0, 0, 0),
           font=font(16), anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    truth["icon_row"].append({"label": string.ascii_uppercase[j], "x": ix, "y": iy, "size": size})
img2.save(OUT_DIR / "probe_P2_som.png")

# ---------- P3: grid exam (same targets as P1, 16x9 labeled grid overlay) ----------
img3 = img1.convert("RGBA")
ov = Image.new("RGBA", img3.size, (255, 255, 255, 0))
d = ImageDraw.Draw(ov)
cols, rows = 16, 9
cw, ch = W / cols, H / rows
for c in range(1, cols):
    d.line([(c * cw, 0), (c * cw, H)], fill=(0, 255, 255, 180), width=2)
for r in range(1, rows):
    d.line([(0, r * ch), (W, r * ch)], fill=(0, 255, 255, 180), width=2)
for r in range(rows):
    for c in range(cols):
        d.text((c * cw + cw / 2, r * ch + ch / 2), f"{chr(65 + r)}{c + 1}",
               fill=(255, 0, 255, 255), font=font(24), anchor="mm",
               stroke_width=3, stroke_fill=(255, 255, 0, 255))
img3 = Image.alpha_composite(img3, ov).convert("RGB")
img3.save(OUT_DIR / "probe_P3_grid.png")
for t in truth["targets"]:
    t["grid_cell"] = f"{chr(65 + int(t['y'] // ch))}{int(t['x'] // cw) + 1}"

(OUT_DIR / "probe_truth.json").write_text(json.dumps(truth, indent=1))
sizes = {p.name: p.stat().st_size for p in OUT_DIR.glob("probe_*.png")}
print(json.dumps({"ok": True, "file_bytes": sizes,
                  "truth_targets": truth["targets"],
                  "icon_row": truth["icon_row"]}, indent=1))
