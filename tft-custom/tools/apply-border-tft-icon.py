#!/usr/bin/env python3
"""
apply-border-tft-icon.py - Draw a nine-slice border on every TFT35 menu icon.

Takes the same 24x24 nine-slice images as the screen border (tft-custom/borders/)
and draws that frame around each icon, so every icon gets its own border on top
of the full-screen one.

Pixels of the nine-slice that match its background color (read from its center
pixel) are see-through: the icon shows through the inside of the frame. Background
pixels outside the frame's outer edge (rounded or cut corners) are painted with
the menu background, so the icon's square corners don't poke out.

Icons are read from the stock theme with your custom icons (tft-custom/TFT35/bmp)
on top, and written to --out. The sources are never changed, so it is safe to run
again with another border.

Usage:
  apply-border-tft-icon.py BORDER.png                    frame all 95x95 menu icons into build/tft-sd/TFT35/bmp
  apply-border-tft-icon.py BORDER.png --scale 2          chunkier frame (each border pixel becomes 2x2)
  apply-border-tft-icon.py BORDER.png --all-sizes        also the status-screen boxes and the infobox
  apply-border-tft-icon.py BORDER.png --only home,back   just these icons
  apply-border-tft-icon.py BORDER.png --out DIR          write somewhere else

Typical flow (after picking a screen border):
  tft_icon.py --assemble build/tft-sd                    stock + custom icons, ready for the SD card
  apply-border-tft-icon.py tft-custom/borders/eggshell/dmg_green.png
"""
import argparse
import importlib.util
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("tft_icon", HERE / "tft_icon.py")
tft_icon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tft_icon)

REPO = tft_icon.REPO
DEFAULT_OUT = REPO / "build" / "tft-sd" / "TFT35" / "bmp"
MENU_ICON = (95, 95)
SKIP = {"logo", "logo_portrait", "border", "global_bed", "global_chamber", "global_nozzle"}  # not framed


def load_nine(path, scale):
    """24x24 nine-slice -> (RGB image, mask) with mask: 0 see-through, 1 frame, 2 outside (menu bg)."""
    img = Image.open(path).convert("RGB")
    if img.size != (24, 24):
        sys.exit(f"{path}: expected a 24x24 nine-slice, got {img.size[0]}x{img.size[1]}")
    bg = img.getpixel((12, 12))
    n = 24
    mask = [[0 if img.getpixel((x, y)) == bg else 1 for x in range(n)] for y in range(n)]
    # flood-fill background pixels connected to the outer edge: those are outside the frame
    stack = [(x, y) for x in range(n) for y in (0, n - 1)] + [(x, y) for y in range(n) for x in (0, n - 1)]
    while stack:
        x, y = stack.pop()
        if 0 <= x < n and 0 <= y < n and mask[y][x] == 0:
            mask[y][x] = 2
            stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    m = Image.new("L", (n, n))
    m.putdata([v for row in mask for v in row])
    if scale > 1:
        img = img.resize((n * scale, n * scale), Image.NEAREST)
        m = m.resize((n * scale, n * scale), Image.NEAREST)
    return img, m, bg


def nine_slice(src, w, h):
    """Stretch a 3x3-tile image to w x h: corners fixed, edges and center tiled."""
    t = src.width // 3
    out = Image.new(src.mode, (w, h))

    def tile(cx, cy):
        return src.crop((cx * t, cy * t, (cx + 1) * t, (cy + 1) * t))

    for y in range(t, h - t, t):          # left/right edges
        out.paste(tile(0, 1), (0, y)); out.paste(tile(2, 1), (w - t, y))
    for x in range(t, w - t, t):          # top/bottom edges
        out.paste(tile(1, 0), (x, 0)); out.paste(tile(1, 2), (x, h - t))
    for y in range(t, h - t, t):          # center
        for x in range(t, w - t, t):
            out.paste(tile(1, 1), (x, y))
    out.paste(tile(0, 0), (0, 0)); out.paste(tile(2, 0), (w - t, 0))
    out.paste(tile(0, 2), (0, h - t)); out.paste(tile(2, 2), (w - t, h - t))
    return out


def frame_icon(icon, nine, mask, menu_bg):
    w, h = icon.size
    frame, m = nine_slice(nine, w, h), nine_slice(mask, w, h)
    out = icon.copy()
    out.paste(frame, (0, 0), m.point(lambda v: 255 if v == 1 else 0))
    out.paste(Image.new("RGB", (w, h), menu_bg), (0, 0), m.point(lambda v: 255 if v == 2 else 0))
    return out


def main():
    ap = argparse.ArgumentParser(description="Frame every TFT35 menu icon with a nine-slice border.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("Usage:")[1])
    ap.add_argument("border", help="24x24 nine-slice PNG, e.g. tft-custom/borders/eggshell/dmg_green.png")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output bmp folder (default {DEFAULT_OUT.relative_to(REPO)})")
    ap.add_argument("--theme", type=Path, default=tft_icon.DEFAULT_THEME, help="stock TFT35/bmp folder")
    ap.add_argument("--custom", type=Path, default=tft_icon.DEFAULT_OUT_DIR, help="your custom bmps (used over stock)")
    ap.add_argument("--scale", type=int, default=1, help="border pixel size on the icons (default 1)")
    ap.add_argument("--all-sizes", action="store_true", help="also frame non-95x95 icons (status boxes, infobox)")
    ap.add_argument("--only", help="comma-separated icon names to frame")
    ap.add_argument("--menu-bg", type=tft_icon.parse_color,
                    help="color for outside the rounded corners (default: the border's center color)")
    a = ap.parse_args()

    nine, mask, bg = load_nine(a.border, a.scale)
    menu_bg = a.menu_bg or bg
    only = {s.strip().lower() for s in a.only.split(",")} if a.only else None
    a.out.mkdir(parents=True, exist_ok=True)

    done = skipped = 0
    for stock in sorted(a.theme.glob("*.bmp")):
        name = stock.stem
        if name.lower() in SKIP or (only and name.lower() not in only):
            continue
        src = a.custom / stock.name
        src = src if src.exists() else stock
        icon = Image.open(src).convert("RGB")
        if icon.size != MENU_ICON and not a.all_sizes:
            skipped += 1
            continue
        if min(icon.size) < nine.width:
            skipped += 1
            continue
        tft_icon.save_bmp(frame_icon(icon, nine, mask, menu_bg), a.out / stock.name)
        done += 1
    print(f"Framed {done} icon(s) with {Path(a.border).name} into {a.out}"
          + (f"  ({skipped} other-size icon(s) left alone; --all-sizes to include)" if skipped else ""))
    if not (a.out / "border.bmp").exists():
        print("Note: no border.bmp in the output folder. Run tft_icon.py --assemble first for a complete SD folder.")


if __name__ == "__main__":
    sys.exit(main() or 0)
