"""Writes load/sample.jpg: a synthetic 1200x800 photo-like picture (no licence to worry about)."""
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

rng = random.Random(7)
im = Image.new("RGB", (1200, 800), (120, 160, 210))
d = ImageDraw.Draw(im)
for _ in range(400):
    x, y, r = rng.randrange(1200), rng.randrange(800), rng.randrange(10, 90)
    d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rng.randrange(256) for _ in range(3)))
im = Image.blend(im.filter(ImageFilter.GaussianBlur(2)), Image.effect_noise(im.size, 40).convert("RGB"), 0.12)
im.save(Path(__file__).resolve().parent.parent / "load" / "sample.jpg", quality=85)
