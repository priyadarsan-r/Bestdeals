#!/usr/bin/env python3
"""Draw simple placeholder product photos so the pipeline can be tested
before you add real photos. Replace every file in products/example/."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "products" / "example"
OUT.mkdir(parents=True, exist_ok=True)


def backdrop(top, bottom):
    img = Image.new("RGB", (900, 1600))
    d = ImageDraw.Draw(img)
    for y in range(1600):
        t = y / 1600
        d.line([(0, y), (900, y)], fill=tuple(
            round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img


def kurti(d, cx, cy, s=1.0):
    # skirt
    d.polygon([(cx - 150 * s, cy + 120 * s), (cx + 150 * s, cy + 120 * s),
               (cx + 300 * s, cy + 560 * s), (cx - 300 * s, cy + 560 * s)],
              fill=(238, 226, 205), outline=(190, 170, 145), width=4)
    # kurti body + sleeves
    d.polygon([(cx - 170 * s, cy - 320 * s), (cx + 170 * s, cy - 320 * s),
               (cx + 200 * s, cy + 160 * s), (cx - 200 * s, cy + 160 * s)],
              fill=(122, 62, 150))
    d.polygon([(cx - 170 * s, cy - 320 * s), (cx - 300 * s, cy - 60 * s),
               (cx - 210 * s, cy - 20 * s), (cx - 160 * s, cy - 180 * s)],
              fill=(110, 54, 138))
    d.polygon([(cx + 170 * s, cy - 320 * s), (cx + 300 * s, cy - 60 * s),
               (cx + 210 * s, cy - 20 * s), (cx + 160 * s, cy - 180 * s)],
              fill=(110, 54, 138))
    # gold embroidery down the placket
    for i in range(9):
        y = cy - 280 * s + i * 52 * s
        d.ellipse([cx - 16 * s, y, cx + 16 * s, y + 34 * s], fill=(232, 197, 110))
        d.line([(cx, y + 34 * s), (cx, y + 52 * s)], fill=(232, 197, 110), width=max(2, round(4 * s)))


# package.jpg — outfit in a clear packet, like the reference opening shot
img = backdrop((238, 226, 210), (196, 176, 160))
d = ImageDraw.Draw(img, "RGBA")
d.rounded_rectangle([90, 300, 810, 1350], radius=36, fill=(255, 255, 255, 70),
                    outline=(255, 255, 255, 200), width=6)
kurti(d, 450, 760, 0.92)
d.polygon([(120, 320), (420, 320), (200, 1330), (110, 1330)], fill=(255, 255, 255, 46))
img.save(OUT / "package.jpg", quality=92)

# detail.jpg — embroidery close-up
img = Image.new("RGB", (900, 1600), (122, 62, 150))
d = ImageDraw.Draw(img)
for x in range(60, 900, 90):
    d.line([(x, 0), (x, 1600)], fill=(104, 50, 132), width=10)
for i in range(12):
    y = 90 + i * 128
    d.ellipse([400, y, 500, y + 96], fill=(232, 197, 110))
    d.ellipse([432, y + 26, 468, y + 70], fill=(250, 230, 170))
img = img.filter(ImageFilter.GaussianBlur(1))
img.save(OUT / "detail.jpg", quality=92)

# flatlay.jpg — full outfit laid out
img = backdrop((250, 246, 238), (232, 220, 205))
kurti(ImageDraw.Draw(img), 450, 720, 1.05)
img.save(OUT / "flatlay.jpg", quality=92)

print(f"Placeholders written to {OUT}")
