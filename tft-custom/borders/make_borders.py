#!/usr/bin/env python3
"""
make_borders.py - Draw the border source images in this folder.

Each style is a 24x24 nine-slice (a 3x3 grid of 8x8 tiles). Turn one into the
screen's border.bmp with:

  tft-custom/tools/tft_icon.py tft-custom/borders/STYLE.png border

The edge tiles repeat across the screen, so every pattern along an edge uses a
period that divides 8. The innermost ring is the menu background (--bg, black by
default) so the frame blends into the menu.

Usage:  make_borders.py                         black menu background (this folder)
        make_borders.py --bg F0EAD6 --out eggshell   eggshell menu background
"""
import argparse
import math
from pathlib import Path

from PIL import Image

N = 24  # 3 tiles of 8 px
HERE = Path(__file__).resolve().parent


def geometry(x, y, r, notch=0):
    """Ring index d (0 = outermost), side ('top'/'bottom'/'left'/'right'),
    position t along that edge, and whether the pixel is in a corner. d=None: outside."""
    xi, yi = min(x, N - 1 - x), min(y, N - 1 - y)
    corner = xi < 8 and yi < 8
    if notch and xi + yi < notch:
        d = None  # cut corner
    elif notch and xi < notch and yi < notch:
        d = min(xi, yi, xi + yi - notch)
    elif r and xi < r and yi < r:
        dist = r - math.hypot(r - xi - 0.5, r - yi - 0.5)
        d = None if dist < 0 else int(dist)
    else:
        d = min(xi, yi)
    if yi <= xi:
        side, t = ("top" if y < N // 2 else "bottom"), x
    else:
        side, t = ("left" if x < N // 2 else "right"), y
    return d, side, t, corner, xi, yi


def draw(pixel_fn, r, bg, notch=0):
    img = Image.new("RGB", (N, N), bg)
    px = img.load()
    for y in range(N):
        for x in range(N):
            d, side, t, corner, xi, yi = geometry(x, y, r, notch)
            if d is not None:
                c = pixel_fn(d, side, t, corner, xi, yi)
                if c is not None:
                    px[x, y] = c
    return img


def bevel(bg):
    """Raised grey panel, lit from the top left, with a sunken inner groove."""
    light, mid, dark, black = (214, 214, 224), (146, 146, 162), (74, 74, 90), (16, 16, 20)

    def f(d, side, t, corner, xi, yi):
        lit = side in ("top", "left")
        rings = [black, light if lit else dark, light if lit else dark, mid, mid,
                 dark if lit else light, black]
        return rings[d] if d < len(rings) else None
    return draw(f, 0, bg)


def neon(bg, color=(0, 230, 255)):
    """Thin glowing tube with rounded corners."""
    def mix(a, b, k):
        return tuple(round(a[i] + (b[i] - a[i]) * k) for i in range(3))
    core = mix(color, (255, 255, 255), 0.75)
    rings = [mix(bg, color, 0.12), mix(bg, color, 0.3), mix(bg, color, 0.6), color, core,
             color, mix(bg, color, 0.45), mix(bg, color, 0.15)]

    def f(d, side, t, corner, xi, yi):
        return rings[d] if d < len(rings) else None
    return draw(f, 7, bg)


def retro_dots(bg, color=(255, 176, 0)):
    """Amber terminal style: solid outer line, dotted middle line, dim inner line,
    with a solid square stud in each corner."""
    dim = tuple(c * 45 // 100 for c in color)

    def f(d, side, t, corner, xi, yi):
        if corner and 2 <= xi <= 5 and 2 <= yi <= 5:   # corner stud
            return color if (xi in (2, 5) or yi in (2, 5)) else dim
        if d == 0:
            return color
        if d == 2:
            return color if t % 2 == 0 else None
        if d == 4:
            return dim
        return None
    return draw(f, 0, bg)


# ---- handheld RPG text-box styles: thick dark outline, light interior, 2-3 tones ----

def rpg_double(bg, ink=(40, 44, 60), accent=(96, 128, 184)):
    """Thick outline, light gap, thin inner line; softly rounded corners."""
    def f(d, side, t, corner, xi, yi):
        return {0: ink, 1: ink, 2: bg, 3: accent, 4: accent, 5: bg, 6: ink}.get(d)
    return draw(f, 4, bg)


def rpg_round(bg, ink=(32, 36, 48), shade=(176, 168, 150)):
    """Chunky rounded bubble: 3 px outline with a soft drop shade on the inside."""
    def f(d, side, t, corner, xi, yi):
        if d <= 2:
            return ink
        if d == 3 and side in ("bottom", "right"):
            return shade
        return None
    return draw(f, 8, bg)


def rpg_notch(bg, ink=(36, 40, 52), accent=(200, 72, 64)):
    """Cut corners with a red accent stripe between two dark lines."""
    def f(d, side, t, corner, xi, yi):
        return {0: ink, 1: ink, 2: accent, 3: accent, 4: ink, 5: bg}.get(d)
    return draw(f, 0, bg, notch=5)


def dmg_green(bg, shades=((15, 56, 15), (48, 98, 48), (139, 172, 15))):
    """Four-shade green handheld palette: dark outline fading inward, rounded corners."""
    dark, mid, light = shades

    def f(d, side, t, corner, xi, yi):
        return {0: dark, 1: dark, 2: mid, 3: light, 4: light, 5: mid, 6: bg}.get(d)
    return draw(f, 5, bg)


STYLES = {"bevel": bevel, "neon": neon, "retro_dots": retro_dots,
          "rpg_double": rpg_double, "rpg_round": rpg_round, "rpg_notch": rpg_notch,
          "dmg_green": dmg_green}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bg", default="000000", help="menu background color, RRGGBB (default 000000)")
    ap.add_argument("--out", type=Path, default=HERE, help="output folder (default: this folder)")
    a = ap.parse_args()
    bg = tuple(int(a.bg[i:i + 2], 16) for i in (0, 2, 4))
    outdir = a.out if a.out.is_absolute() else HERE / a.out
    outdir.mkdir(parents=True, exist_ok=True)
    for name, fn in STYLES.items():
        out = outdir / f"{name}.png"
        fn(bg).save(out)
        print(f"Saved {out}")


if __name__ == "__main__":
    main()
