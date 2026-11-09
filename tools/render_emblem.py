"""Render original temple-and-paddy installation artwork at print resolution.

This is a local illustration, not a certified reproduction of an official seal.
An operator-supplied assets/logo.png always takes precedence.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import math

ROOT = Path(__file__).resolve().parents[1]


def render():
    scale = 3
    image = Image.new("RGBA", (1024 * scale, 1024 * scale))
    d = ImageDraw.Draw(image)
    navy, gold, green = "#103f61", "#b7872b", "#356846"

    def ellipse(box, fill, outline=None, width=1):
        d.ellipse(tuple(round(v * scale) for v in box), fill, outline, width * scale)

    def line(points, color, width):
        d.line([(round(x * scale), round(y * scale)) for x, y in points],
               fill=color, width=width * scale, joint="curve")

    def rect(box, fill, outline=None, width=1):
        d.rectangle(tuple(round(v * scale) for v in box), fill, outline, width * scale)

    ellipse((12, 12, 1012, 1012), "#fffdf5", navy, 18)
    ellipse((39, 39, 985, 985), None, gold, 5)
    # Paddy stems, grains and leaves surround the stepped temple tower.
    for mirror in (False, True):
        points = []
        for i in range(19):
            angle = math.radians(114 + i * 7)
            x, y = 512 + 380 * math.cos(angle), 475 + 370 * math.sin(angle)
            if mirror:
                x = 1024 - x
            points.append((x, y))
            if 3 < i < 17:
                ellipse((x - 20, y - 12, x + 20, y + 12), gold)
                offset = 38 if mirror else -38
                ellipse((x + offset - 18, y - 25, x + offset + 18, y - 1), gold)
        line(points, green, 10)
        line([(430 if not mirror else 594, 865), (512, 900)], green, 11)
    # Gopuram silhouette with eleven progressively narrower storeys.
    rect((330, 736, 694, 770), navy)
    for tier in range(11):
        y = 700 - tier * 48
        half = 162 - tier * 10
        rect((512 - half, y, 512 + half, y + 37), "#fffdf5", navy, 5)
        rect((502 - half, y - 8, 522 + half, y + 2), navy)
        count = max(3, 7 - tier // 3)
        spacing = (half * 2 - 30) / count
        for niche in range(count):
            x = 512 - half + 15 + spacing * (niche + .5)
            ellipse((x - 7, y + 8, x + 7, y + 20), gold)
            rect((x - 7, y + 15, x + 7, y + 29), navy)
    rect((451, 192, 573, 219), navy)
    for x in range(460, 570, 26):
        ellipse((x - 6, 172, x + 6, 192), gold)
        line([(x, 164), (x, 190)], navy, 3)
    rect((478, 703, 546, 770), navy)
    ellipse((478, 681, 546, 729), navy)
    font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 72 * scale)
    d.text((512 * scale, 794 * scale), "TNCSC", font=font, fill=navy, anchor="mt")
    image = image.resize((1024, 1024), Image.Resampling.LANCZOS)
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    image.save(assets / "tncsc_logo.png", dpi=(300, 300))
    image.save(assets / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])


if __name__ == "__main__":
    render()
