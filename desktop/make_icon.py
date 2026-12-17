"""Generate the Yoraito Labs app icon: desktop/assets/icon.ico and desktop/assets/icon.png.

The mark from the Yoraito Labs lockups (v2): a ring, an inner arc and a check, drawn here from the lockup's own
coordinates (a 100 x 100 box). The icon uses the dark lockup's colours: the gold ring and the paper check on an ink
tile. At 16 to 32 px the strokes are drawn thicker so the ring does not vanish. Usage:  python desktop/make_icon.py
(needs Pillow)
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "assets"
INK = (0x10, 0x19, 0x2E, 255)
PAPER = (0xFA, 0xF8, 0xF3, 255)
GOLD = (0xD9, 0xA4, 0x41, 255)
SIZE = 1024
ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]


def draw_icon(ring_w: float = 2.1, check_w: float = 4.2, size: int = SIZE) -> Image.Image:
    """The icon at `size` px. Widths are in the lockup's units (1/100 of the icon)."""
    u = size / 100
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def dot(x: float, y: float, w: float, colour) -> None:  # a round line cap
        r = w * u / 2
        d.ellipse((x * u - r, y * u - r, x * u + r, y * u + r), fill=colour)

    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=18.75 * u, fill=INK)
    # Ring: centre (50, 50), radius 38.5; PIL strokes inward from the box, so the box is grown by half the width.
    r = 38.5 + ring_w / 2
    d.ellipse(((50 - r) * u, (50 - r) * u, (50 + r) * u, (50 + r) * u), outline=GOLD, width=round(ring_w * u))
    # Inner arc: radius 31.8, from the top (50, 18.2) to the right (81.8, 50), round ends.
    r = 31.8 + ring_w / 2
    d.arc(((50 - r) * u, (50 - r) * u, (50 + r) * u, (50 + r) * u), start=270, end=360, fill=GOLD, width=round(ring_w * u))
    dot(50, 18.2, ring_w, GOLD)
    dot(81.8, 50, ring_w, GOLD)
    # Check: (33.5, 50.3) -> (45.3, 62) -> (70.4, 36.9), round caps and join.
    points = [(33.5 * u, 50.3 * u), (45.3 * u, 62 * u), (70.4 * u, 36.9 * u)]
    d.line(points, fill=PAPER, width=round(check_w * u), joint="curve")
    for x, y in ((33.5, 50.3), (45.3, 62), (70.4, 36.9)):
        dot(x, y, check_w, PAPER)
    return img


def icon_at(px: int) -> Image.Image:
    small = px <= 32
    big = draw_icon(ring_w=5.5 if small else 2.1, check_w=9 if small else 4.2)
    return big.resize((px, px), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    icon_at(512).save(OUT / "icon.png")
    images = [icon_at(px) for px in ICO_SIZES]
    images[-1].save(OUT / "icon.ico", format="ICO", sizes=[(px, px) for px in ICO_SIZES], append_images=images[:-1])
    print("wrote", OUT / "icon.ico")
