"""Annotation rendering: labeled grids on VIEW / zoom images.

Kept separate from geometry (which is pure math). Style follows the POC: cyan
lines with magenta-on-yellow labels — colors that essentially never occur in real
UI, so the model never confuses an overlay label for screen content.
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def draw_crosshair(img: Image.Image, cx: float, cy: float,
                   gap: int = 6, ring: int = 12) -> Image.Image:
    """Draw a crosshair at (cx,cy) on a copy of `img`, with a central gap + ring so
    the exact aim point is never occluded (the saccade view, FINDINGS §7)."""
    out = img.convert("RGB")
    d = ImageDraw.Draw(out)
    w, h = out.size
    line = (255, 0, 255)      # magenta — near-absent in real UI
    edge = (255, 255, 0)      # yellow halo for contrast
    for col, off in ((edge, 1), (line, 0)):
        # horizontal arms
        d.line([(0, cy + off), (cx - gap, cy + off)], fill=col, width=1)
        d.line([(cx + gap, cy + off), (w, cy + off)], fill=col, width=1)
        # vertical arms
        d.line([(cx + off, 0), (cx + off, cy - gap)], fill=col, width=1)
        d.line([(cx + off, cy + gap), (cx + off, h)], fill=col, width=1)
    d.ellipse([cx - ring, cy - ring, cx + ring, cy + ring], outline=line, width=1)
    return out


def draw_grid(img: Image.Image, cols: int, rows: int, font_size: int = 22) -> Image.Image:
    """Overlay a labeled grid (rows A.., cols 1..) and return an RGB copy."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (255, 255, 255, 0))
    d = ImageDraw.Draw(overlay)
    w, h = base.size
    cw, ch = w / cols, h / rows
    line = (0, 255, 255, 170)
    for c in range(1, cols):
        d.line([(c * cw, 0), (c * cw, h)], fill=line, width=2)
    for r in range(1, rows):
        d.line([(0, r * ch), (w, r * ch)], fill=line, width=2)
    font = _font(font_size)
    for r in range(rows):
        for c in range(cols):
            label = f"{chr(65 + r)}{c + 1}"
            d.text((c * cw + cw / 2, r * ch + ch / 2), label,
                   fill=(255, 0, 255, 255), font=font, anchor="mm",
                   stroke_width=3, stroke_fill=(255, 255, 0, 255))
    return Image.alpha_composite(base, overlay).convert("RGB")
