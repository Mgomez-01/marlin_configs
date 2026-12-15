#!/usr/bin/env python3
"""
tft_icon.py - Make custom icons for the BTT TFT35 (BIGTREETECH-TouchScreenFirmware).

Pick an image, drag a crop box locked to the icon's aspect ratio, and save a BMP
in the exact format the TFT firmware loads (24-bit, uncompressed, bottom-up).

The target size is read from the stock icon you are replacing, so the result
always matches what the firmware expects.

Usage:
  tft_icon.py IMAGE ICON_NAME            open the crop viewer, save tft-custom/TFT35/bmp/ICON_NAME.bmp
  tft_icon.py IMAGE --size 95x95 -o x.bmp  any size, explicit output path
  tft_icon.py --list                     list every icon name and its size
  tft_icon.py --assemble DEST            build a ready-to-copy TFT35 folder:
                                         every stock icon + your custom icons on top
                                         (icons only; add --with-fonts to include fonts)

Viewer controls:
  drag outside box   draw a new box          drag inside box   move it
  mouse wheel        resize box              arrow keys        nudge 1 px (Shift: 10 px)
  F                  largest box that fits   Enter / S         save
  Esc / Q            quit without saving

Needs: Python 3, Pillow, Tkinter  (Debian/Ubuntu: sudo apt install python3-tk python3-pil python3-pil.imagetk)
"""
import argparse
import shutil
import struct
import sys
from pathlib import Path

from PIL import Image, ImageOps

# --------------------------------------------------------------------------
# Paths (relative to the marlin repo: <repo>/tft-custom/tools/tft_icon.py)
# --------------------------------------------------------------------------
REPO = Path(__file__).resolve().parents[2]
DEFAULT_THEME = REPO / "tft-firmware" / "Copy to SD Card root directory to update" \
    / "THEME_Unified Menu Material theme" / "TFT35" / "bmp"
DEFAULT_OUT_DIR = REPO / "tft-custom" / "TFT35" / "bmp"

# Flash slots reserved per image in the TFT firmware (TFT/src/User/API/boot.h).
# Each pixel is stored as 2 bytes (RGB565). The firmware erases w*h*2 bytes for the
# image (its 4-byte size header spills past the slot, even for BTT's own 480x320 logo).
ICON_MAX_SIZE = 0x5000
INFOBOX_MAX_SIZE = 0xB000
LOGO_MAX_SIZE = 0x4B000


def slot_limit(name):
    n = name.lower()
    if n.startswith("logo"):
        return LOGO_MAX_SIZE
    if n == "infobox":
        return INFOBOX_MAX_SIZE
    return ICON_MAX_SIZE


# --------------------------------------------------------------------------
# BMP helpers
# --------------------------------------------------------------------------
def bmp_info(path):
    """Read width, height, bpp the same way the TFT firmware does."""
    with open(path, "rb") as f:
        hdr = f.read(54)
    if hdr[:2] != b"BM":
        raise ValueError(f"{path} is not a BMP file")
    w, h = struct.unpack_from("<ii", hdr, 18)
    bpp = struct.unpack_from("<H", hdr, 28)[0]
    comp = struct.unpack_from("<I", hdr, 30)[0]
    return w, h, bpp, comp


def check_tft_compatible(path, name=None):
    """Mirror the firmware's loader checks so problems show up here, not on the screen."""
    w, h, bpp, comp = bmp_info(path)
    problems = []
    if bpp < 24:
        problems.append(f"{bpp}-bit (firmware needs 24-bit)")
    if comp != 0:
        problems.append("compressed (firmware needs uncompressed)")
    if h < 0:
        problems.append("top-down row order (firmware needs bottom-up)")
    if name:
        need = abs(w) * abs(h) * 2
        if need > slot_limit(name):
            problems.append(f"too big for its flash slot ({need} > {slot_limit(name)} bytes)")
    return (w, h), problems


def to_rgb565_preview(img):
    """Show what the TFT will actually display: 5 bits red, 6 green, 5 blue."""
    r, g, b = img.split()
    r = r.point(lambda v: (v >> 3) << 3)
    g = g.point(lambda v: (v >> 2) << 2)
    b = b.point(lambda v: (v >> 3) << 3)
    return Image.merge("RGB", (r, g, b))


def flatten(img, bg):
    """The firmware ignores alpha, so composite transparent areas onto bg."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        base = Image.new("RGBA", img.size, bg + (255,))
        base.alpha_composite(img)
        return base.convert("RGB")
    return img.convert("RGB")


def render(src_rgb, box, size):
    """Crop box (x0, y0, x1, y1 in source pixels) and resize to size."""
    return src_rgb.crop(box).resize(size, Image.LANCZOS)


def save_bmp(img, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out, "BMP")  # Pillow writes 24-bit, BI_RGB, bottom-up


def parse_color(s):
    s = s.lstrip("#")
    if s.lower().startswith("0x"):
        s = s[2:]
    if len(s) != 6:
        raise argparse.ArgumentTypeError("color must be like #000000 or 0x1E90FF")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def parse_size(s):
    try:
        w, h = (int(v) for v in s.lower().split("x"))
        return w, h
    except Exception:
        raise argparse.ArgumentTypeError("size must be like 95x95")


def centered_box(img_w, img_h, aspect):
    """Largest box with the given aspect ratio, centered in the image."""
    if img_w / img_h > aspect:
        bh = img_h
        bw = bh * aspect
    else:
        bw = img_w
        bh = bw / aspect
    x0 = (img_w - bw) / 2
    y0 = (img_h - bh) / 2
    return [x0, y0, x0 + bw, y0 + bh]


# --------------------------------------------------------------------------
# Crop viewer
# --------------------------------------------------------------------------
class CropViewer:
    MAX_VIEW = (1000, 750)
    MIN_BOX = 8  # source pixels

    def __init__(self, src_rgb, target_size, out_path, title):
        import tkinter as tk
        from PIL import ImageTk
        self.tk, self.ImageTk = tk, ImageTk

        self.src = src_rgb
        self.tw, self.th = target_size
        self.aspect = self.tw / self.th
        self.out_path = out_path
        self.saved = False

        iw, ih = self.src.size
        self.scale = min(self.MAX_VIEW[0] / iw, self.MAX_VIEW[1] / ih, 1.0)
        self.vw, self.vh = max(1, int(iw * self.scale)), max(1, int(ih * self.scale))

        self.root = tk.Tk()
        self.root.title(title)
        self.root.configure(bg="#202020")

        left = tk.Frame(self.root, bg="#202020")
        left.pack(side="left", padx=8, pady=8)
        right = tk.Frame(self.root, bg="#202020")
        right.pack(side="left", padx=8, pady=8, anchor="n")

        self.canvas = tk.Canvas(left, width=self.vw, height=self.vh,
                                highlightthickness=0, bg="#000000", cursor="crosshair")
        self.canvas.pack()
        self._view_img = ImageTk.PhotoImage(self.src.resize((self.vw, self.vh), Image.LANCZOS))
        self.canvas.create_image(0, 0, image=self._view_img, anchor="nw")

        # dim everything outside the box with 4 stippled rectangles
        self.shades = [self.canvas.create_rectangle(0, 0, 0, 0, fill="black",
                                                    stipple="gray50", width=0) for _ in range(4)]
        self.rect = self.canvas.create_rectangle(0, 0, 0, 0, outline="#00e5ff", width=2)

        tk.Label(right, text=f"Output: {self.tw} x {self.th}", fg="white", bg="#202020",
                 font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        tk.Label(right, text="Actual size (TFT colors)", fg="#aaaaaa", bg="#202020").pack(anchor="w", pady=(8, 0))
        self.prev1 = tk.Label(right, bg="#000000")
        self.prev1.pack(anchor="w")
        zoom = max(1, min(3, 300 // max(self.tw, self.th)))
        self.zoom = zoom
        if zoom > 1:
            tk.Label(right, text=f"{zoom}x zoom", fg="#aaaaaa", bg="#202020").pack(anchor="w", pady=(8, 0))
            self.prev2 = tk.Label(right, bg="#000000")
            self.prev2.pack(anchor="w")
        else:
            self.prev2 = None

        self.info = tk.Label(right, text="", fg="#aaaaaa", bg="#202020", justify="left")
        self.info.pack(anchor="w", pady=(12, 0))
        tk.Label(right, fg="#aaaaaa", bg="#202020", justify="left", text=(
            "Drag outside box: new box\n"
            "Drag inside box: move\n"
            "Mouse wheel: resize\n"
            "Arrows: nudge (Shift = 10px)\n"
            "F: fit largest box\n"
            "Enter / S: save\n"
            "Esc / Q: quit")).pack(anchor="w", pady=(12, 0))
        btns = tk.Frame(right, bg="#202020")
        btns.pack(anchor="w", pady=(12, 0))
        tk.Button(btns, text="Save", command=self.save, width=8).pack(side="left")
        tk.Button(btns, text="Cancel", command=self.root.destroy, width=8).pack(side="left", padx=(6, 0))

        self.box = centered_box(*self.src.size, self.aspect)  # source coords
        self.drag = None

        c = self.canvas
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag", None))
        c.bind("<MouseWheel>", self.on_wheel)                       # Windows / macOS
        c.bind("<Button-4>", lambda e: self.resize_by(1.05))        # Linux scroll up
        c.bind("<Button-5>", lambda e: self.resize_by(1 / 1.05))    # Linux scroll down
        r = self.root
        for key in ("<Return>", "<KP_Enter>", "s", "S"):
            r.bind(key, lambda e: self.save())
        for key in ("<Escape>", "q", "Q"):
            r.bind(key, lambda e: r.destroy())
        r.bind("f", lambda e: self.fit())
        r.bind("F", lambda e: self.fit())
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            r.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.move_by(dx, dy))
            r.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self.move_by(dx * 10, dy * 10))

        self.redraw()

    # ---- geometry -------------------------------------------------------
    def to_src(self, x, y):
        return x / self.scale, y / self.scale

    def clamp(self):
        iw, ih = self.src.size
        x0, y0, x1, y1 = self.box
        bw, bh = x1 - x0, y1 - y0
        if bw > iw or bh > ih:  # too big: shrink to fit, keep aspect
            f = min(iw / bw, ih / bh)
            bw, bh = bw * f, bh * f
        x0 = min(max(0, x0), iw - bw)
        y0 = min(max(0, y0), ih - bh)
        self.box = [x0, y0, x0 + bw, y0 + bh]

    def inside(self, sx, sy):
        x0, y0, x1, y1 = self.box
        return x0 <= sx <= x1 and y0 <= sy <= y1

    # ---- events ---------------------------------------------------------
    def on_press(self, e):
        sx, sy = self.to_src(e.x, e.y)
        if self.inside(sx, sy):
            self.drag = ("move", sx, sy, list(self.box))
        else:
            self.drag = ("new", sx, sy)

    def on_drag(self, e):
        if not self.drag:
            return
        sx, sy = self.to_src(e.x, e.y)
        if self.drag[0] == "move":
            _, ox, oy, b = self.drag
            dx, dy = sx - ox, sy - oy
            self.box = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]
        else:
            _, ax, ay = self.drag
            iw, ih = self.src.size
            sx, sy = min(max(0, sx), iw), min(max(0, sy), ih)
            dx, dy = sx - ax, sy - ay
            # size the box by whichever drag direction is larger, locked to aspect
            bw = max(abs(dx), abs(dy) * self.aspect, self.MIN_BOX)
            bh = bw / self.aspect
            # limit so the box stays inside the image from the anchor
            maxw = ax if dx < 0 else iw - ax
            maxh = ay if dy < 0 else ih - ay
            f = min(1.0, maxw / bw if bw else 1, maxh / bh if bh else 1)
            bw, bh = bw * f, bh * f
            x0 = ax - bw if dx < 0 else ax
            y0 = ay - bh if dy < 0 else ay
            self.box = [x0, y0, x0 + bw, y0 + bh]
        self.clamp()
        self.redraw()

    def on_wheel(self, e):
        self.resize_by(1.05 if e.delta > 0 else 1 / 1.05)

    def resize_by(self, f):
        x0, y0, x1, y1 = self.box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        bw = max((x1 - x0) * f, self.MIN_BOX)
        bh = bw / self.aspect
        self.box = [cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2]
        self.clamp()
        self.redraw()

    def move_by(self, dx, dy):
        self.box = [self.box[0] + dx, self.box[1] + dy, self.box[2] + dx, self.box[3] + dy]
        self.clamp()
        self.redraw()

    def fit(self):
        self.box = centered_box(*self.src.size, self.aspect)
        self.redraw()

    # ---- drawing --------------------------------------------------------
    def int_box(self):
        x0, y0, x1, y1 = self.box
        return (round(x0), round(y0), max(round(x1), round(x0) + 1), max(round(y1), round(y0) + 1))

    def redraw(self):
        s = self.scale
        x0, y0, x1, y1 = (v * s for v in self.box)
        c = self.canvas
        c.coords(self.rect, x0, y0, x1, y1)
        c.coords(self.shades[0], 0, 0, self.vw, y0)
        c.coords(self.shades[1], 0, y1, self.vw, self.vh)
        c.coords(self.shades[2], 0, y0, x0, y1)
        c.coords(self.shades[3], x1, y0, self.vw, y1)

        out = to_rgb565_preview(render(self.src, self.int_box(), (self.tw, self.th)))
        self._p1 = self.ImageTk.PhotoImage(out)
        self.prev1.configure(image=self._p1)
        if self.prev2 is not None:
            self._p2 = self.ImageTk.PhotoImage(
                out.resize((self.tw * self.zoom, self.th * self.zoom), Image.NEAREST))
            self.prev2.configure(image=self._p2)

        bx0, by0, bx1, by1 = self.int_box()
        warn = ""
        if (bx1 - bx0) < self.tw or (by1 - by0) < self.th:
            warn = "\n(upscaling: selection is smaller\n than the output, may look soft)"
        self.info.configure(text=f"Selection: {bx1 - bx0} x {by1 - by0} px\n"
                                 f"at ({bx0}, {by0}){warn}")

    def save(self):
        save_bmp(render(self.src, self.int_box(), (self.tw, self.th)), self.out_path)
        self.saved = True
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        return self.saved


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def find_stock(theme, name):
    """Case-insensitive lookup of NAME.bmp in the theme folder."""
    want = name.lower().removesuffix(".bmp") + ".bmp"
    for p in theme.glob("*.bmp"):
        if p.name.lower() == want:
            return p
    return None


def cmd_list(theme):
    if not theme.is_dir():
        sys.exit(f"Theme folder not found: {theme}\nUse --theme to point at a TFT35/bmp folder.")
    groups = {}
    for p in sorted(theme.glob("*.bmp")):
        w, h, *_ = bmp_info(p)
        groups.setdefault((w, h), []).append(p.stem)
    for (w, h), names in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n{w} x {h}  ({len(names)} images)")
        print("  " + ", ".join(names))


def cmd_assemble(theme, custom, dest, with_fonts=False):
    """Stock theme TFT35 folder + custom bmps on top, ready to copy to the TFT's SD card.

    Every stock icon is included so the TFT finds all of them (a missing icon shows an
    error and a 1 s pause during the update). Fonts are left out unless asked for: the
    TFT skips the slow font update when TFT35/font is absent, and fonts never change.
    """
    stock_root = theme.parent  # .../TFT35
    dest_root = Path(dest) / "TFT35"
    if dest_root.exists():
        shutil.rmtree(dest_root)
    if with_fonts:
        shutil.copytree(stock_root, dest_root)
    else:
        shutil.copytree(stock_root / "bmp", dest_root / "bmp")
    n = 0
    bad = []
    if custom.is_dir():
        for p in sorted(custom.glob("*.bmp")):
            stock = find_stock(dest_root / "bmp", p.stem)
            target = stock if stock else dest_root / "bmp" / p.name
            (w, h), problems = check_tft_compatible(p, p.stem)
            if stock:
                sw, sh, *_ = bmp_info(stock)
                if (w, h) != (sw, sh):
                    problems.append(f"size {w}x{h} differs from stock {sw}x{sh}")
            else:
                problems.append("no stock icon with this name (the firmware will ignore it)")
            if problems:
                bad.append(f"{p.name}: " + "; ".join(problems))
            shutil.copyfile(p, target)
            n += 1
    what = "icons + fonts" if with_fonts else "icons only"
    print(f"Built {dest_root}  ({what}; {n} custom image(s) applied over the stock theme)")
    for b in bad:
        print("  WARNING " + b)
    print("Copy the TFT35 folder to the root of the TFT's SD card and press the TFT's reset button.")


def main():
    ap = argparse.ArgumentParser(
        description="Crop/convert images into BTT TFT35 icons.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("Usage:")[1])
    ap.add_argument("image", nargs="?", help="input image (png, jpg, ...)")
    ap.add_argument("icon", nargs="?", help="icon to replace, e.g. home, print, logo, infobox")
    ap.add_argument("--size", type=parse_size, help="output size WxH instead of reading it from the stock icon")
    ap.add_argument("-o", "--out", help="output .bmp path")
    ap.add_argument("--theme", type=Path, default=DEFAULT_THEME, help="stock TFT35/bmp folder to read sizes from")
    ap.add_argument("--custom", type=Path, default=DEFAULT_OUT_DIR, help="folder for your custom bmps")
    ap.add_argument("--bg", type=parse_color, default=(0, 0, 0),
                    help="color behind transparent areas (default #000000, matches menu_background_color:1)")
    ap.add_argument("--no-gui", action="store_true", help="skip the viewer; use --crop or a centered crop")
    ap.add_argument("--crop", help="crop box in source pixels: X,Y,W,H (with --no-gui)")
    ap.add_argument("--list", action="store_true", help="list icon names and sizes")
    ap.add_argument("--assemble", metavar="DEST", help="build DEST/TFT35 = stock theme + custom icons")
    ap.add_argument("--with-fonts", action="store_true",
                    help="with --assemble, also include the font folder (only needed on first install)")
    a = ap.parse_args()

    if a.list:
        return cmd_list(a.theme)
    if a.assemble:
        return cmd_assemble(a.theme, a.custom, a.assemble, a.with_fonts)
    if not a.image:
        ap.error("give an IMAGE (and ICON name or --size), or use --list / --assemble")

    # Work out target size and output path
    name = a.icon
    if a.size:
        size = a.size
    elif name:
        stock = find_stock(a.theme, name)
        if not stock:
            sys.exit(f"No stock icon named '{name}' in {a.theme}\nRun with --list to see names, "
                     f"or pass --size WxH.")
        w, h, *_ = bmp_info(stock)
        size = (w, h)
        name = stock.stem  # use the stock file's exact spelling
    else:
        ap.error("give an ICON name or --size WxH")

    if a.out:
        out = Path(a.out)
    elif name:
        out = a.custom / f"{name}.bmp"
    else:
        ap.error("with --size and no ICON name, give -o OUTPUT.bmp")

    need = size[0] * size[1] * 2
    if name and need > slot_limit(name):
        sys.exit(f"{size[0]}x{size[1]} needs {need} bytes but the '{name}' slot holds {slot_limit(name)}.")

    src = flatten(Image.open(a.image), a.bg)

    if a.no_gui:
        if a.crop:
            x, y, w, h = (int(v) for v in a.crop.split(","))
            box = (x, y, x + w, y + h)
        else:
            box = tuple(round(v) for v in centered_box(*src.size, size[0] / size[1]))
        save_bmp(render(src, box, size), out)
        saved = True
    else:
        saved = CropViewer(src, size, out, f"{Path(a.image).name} -> {out.name} ({size[0]}x{size[1]})").run()

    if not saved:
        print("Cancelled, nothing saved.")
        return 1
    (w, h), problems = check_tft_compatible(out, name)
    if problems:
        print(f"Saved {out} but: " + "; ".join(problems))
        return 1
    print(f"Saved {out}  ({w}x{h}, 24-bit BMP)")


if __name__ == "__main__":
    sys.exit(main() or 0)
