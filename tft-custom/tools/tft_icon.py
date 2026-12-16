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
  tft_icon.py IMAGE border               border frame: crop a square, it becomes a 24x24 nine-slice
                                         (3x3 grid of 8x8 tiles) saved as the 8x64 border.bmp sheet
  tft_icon.py --borders A.png B.png ...  several borders in one border.bmp, named after the files,
                                         picked on the screen in Settings > Screen > UI Settings > Border
  tft_icon.py --preview menu.png         render a 480x320 mockup of a menu with your icons + border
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


# Images added by the custom firmware (not in the stock theme): name -> (width, height)
BORDER_TILE = 8
EXTRA_ICONS = {"border": (BORDER_TILE, BORDER_TILE * 8)}

# Screen layout (TFT35, landscape) -- from TFT/src/User/Variants/Resolution/TFT_480X320.h
LCD_W, LCD_H = 480, 320
TITLE_END_Y, ICON_START_Y = 40, 50
ICON_W = ICON_H = 95
SPACE_X = (LCD_W - ICON_W * 4) // 4          # 25
START_X = SPACE_X // 2                       # 12
SPACE_Y = (LCD_H - ICON_START_Y - ICON_H * 2) // 2  # 40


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


def render(src_rgb, box, size, resample=Image.LANCZOS):
    """Crop box (x0, y0, x1, y1 in source pixels) and resize to size."""
    return src_rgb.crop(box).resize(size, resample)


# --------------------------------------------------------------------------
# Border frame (custom firmware: BORDER_FRAME)
# --------------------------------------------------------------------------
# nine-slice grid position (col, row) of each tile, in the order the firmware expects
SHEET_ORDER = [(0, 0), (1, 0), (2, 0),   # top-left, top, top-right
               (0, 1), (2, 1),           # left, right
               (0, 2), (1, 2), (2, 2)]   # bottom-left, bottom, bottom-right


KEY_COLOR = (255, 0, 255)   # firmware draws this as the current background color (BORDER_KEY_COLOR)
OUTSIDE_COLOR = (0, 0, 0)   # outside the frame's outer edge (rounded/cut corners)


def key_background(img):
    """Make a nine-slice work on any background: its background color (the center pixel)
    becomes KEY_COLOR, except background pixels outside the outer edge, which become black."""
    img = img.convert("RGB").copy()
    w, h = img.size
    px = img.load()
    bg = px[w // 2, h // 2]
    if bg == KEY_COLOR:
        return img  # already keyed
    outside = set()
    stack = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    while stack:
        x, y = stack.pop()
        if 0 <= x < w and 0 <= y < h and (x, y) not in outside and px[x, y] == bg:
            outside.add((x, y))
            stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    for y in range(h):
        for x in range(w):
            if px[x, y] == bg:
                px[x, y] = OUTSIDE_COLOR if (x, y) in outside else KEY_COLOR
    return img


def nine_slice_to_sheet(img, tile=BORDER_TILE):
    """24x24 nine-slice (3x3 tiles) -> 8x64 sheet with tiles stacked vertically (background keyed)."""
    img = img.convert("RGB")
    if img.size != (tile * 3, tile * 3):
        img = img.resize((tile * 3, tile * 3), Image.NEAREST)
    img = key_background(img)
    sheet = Image.new("RGB", (tile, tile * len(SHEET_ORDER)))
    for i, (c, r) in enumerate(SHEET_ORDER):
        sheet.paste(img.crop((c * tile, r * tile, (c + 1) * tile, (r + 1) * tile)), (0, i * tile))
    return sheet


# Several borders in one border.bmp (firmware: BorderFrame.h "Border styles")
BORDER_NAME_LEN = 16
BORDER_MAX_STYLES = 16
NAME_MAGIC = "BORDERS!"


def char_pixel(c):
    """A char as a pixel that survives RGB565: green 6 bits = c & 0x3F, red 5 bits = c >> 6."""
    c = ord(c) if isinstance(c, str) else c
    return ((c >> 6) << 3, (c & 0x3F) << 2, 0)


def border_sheet_valid(w, h):
    """Sizes the firmware accepts for border.bmp: 8 x 64N, or 8 x (66N + 1) with names."""
    if w != BORDER_TILE or h <= 0:
        return False
    per = BORDER_TILE * 8
    if h % per == 0:
        return 1 <= h // per <= BORDER_MAX_STYLES
    return (h - 1) % (per + 2) == 0 and 1 <= (h - 1) // (per + 2) <= BORDER_MAX_STYLES


def build_border_sheet(entries, tile=BORDER_TILE):
    """[(name, 8x64 sheet), ...] -> one 8 x (66N + 1) sheet: borders, then names, then the magic row."""
    if not 1 <= len(entries) <= BORDER_MAX_STYLES:
        sys.exit(f"give 1 to {BORDER_MAX_STYLES} borders (got {len(entries)})")
    n = len(entries)
    rows_per = tile * 8
    name_rows = BORDER_NAME_LEN // tile
    out = Image.new("RGB", (tile, n * rows_per + n * name_rows + 1))
    for i, (_, sheet) in enumerate(entries):
        out.paste(sheet, (0, i * rows_per))
    px = out.load()
    for i, (name, _) in enumerate(entries):
        text = "".join(ch for ch in name if " " <= ch <= "~")[:BORDER_NAME_LEN]
        for j in range(BORDER_NAME_LEN):
            y = n * rows_per + i * name_rows + j // tile
            px[j % tile, y] = char_pixel(text[j] if j < len(text) else 0)
    for j, ch in enumerate(NAME_MAGIC):
        px[j, out.height - 1] = char_pixel(ch)
    return out


def cmd_borders(paths, out, bg):
    entries = []
    for p in paths:
        p = Path(p)
        img = flatten(Image.open(p), bg)
        if img.size == (BORDER_TILE, BORDER_TILE * 8):
            sheet = img
        elif img.size == (BORDER_TILE * 3, BORDER_TILE * 3):
            sheet = nine_slice_to_sheet(img)
        else:
            sys.exit(f"{p}: needs a 24x24 nine-slice or an 8x64 sheet (got {img.size[0]}x{img.size[1]})")
        entries.append((p.stem, sheet))
    sheet = build_border_sheet(entries)
    save_bmp(sheet, out)
    print(f"Saved {out}  ({len(entries)} borders, {sheet.width}x{sheet.height}):")
    for i, (name, _) in enumerate(entries, 1):
        print(f"  {i}  {name[:BORDER_NAME_LEN]}")
    print("border_style in config.ini picks the default (0 = none, 1 = first).")


def sheet_tiles(sheet, tile=BORDER_TILE):
    return [sheet.crop((0, i * tile, tile, (i + 1) * tile)) for i in range(len(SHEET_ORDER))]


def default_border_nine(bg=(0, 0, 0)):
    """Built-in frame: Game Boy style double line with rounded corners; inner edge = bg."""
    import math
    t = BORDER_TILE
    n, r = t * 3, 6.0
    dark, light, accent = (56, 72, 120), (236, 236, 244), (120, 140, 196)
    rings = [dark, light, light, dark, bg, accent]   # outside -> inside, 1 px each
    img = Image.new("RGB", (n, n), bg)
    px = img.load()
    for y in range(n):
        for x in range(n):
            xi, yi = min(x, n - 1 - x), min(y, n - 1 - y)
            if xi < r and yi < r:   # rounded corner region
                dist = r - math.hypot(r - xi - 0.5, r - yi - 0.5)
                if dist < 0:
                    continue
                d = int(dist)
            else:
                d = min(xi, yi)
            if d < len(rings):
                px[x, y] = rings[d]
    return img


def draw_frame(canvas, sheet, tile=BORDER_TILE):
    """Draw the frame exactly like frameDrawBorder() in the firmware: KEY_COLOR pixels keep
    whatever is under them (the menu background / title bar)."""
    tiles = sheet_tiles(sheet, tile)
    masks = [t.point(lambda v: 0).convert("L") for t in tiles]
    for t, m in zip(tiles, masks):
        tp, mp = t.load(), m.load()
        for y in range(tile):
            for x in range(tile):
                mp[x, y] = 0 if tp[x, y] == KEY_COLOR else 255
    (tl, top, tr, left, right, bl, bottom, br) = zip(tiles, masks)
    w, h = canvas.size

    def put(tm, pos):
        canvas.paste(tm[0], pos, tm[1])

    for x in range(tile, w - tile, tile):
        put(top, (x, 0)); put(bottom, (x, h - tile))
    for y in range(tile, h - tile, tile):
        put(left, (0, y)); put(right, (w - tile, y))
    put(tl, (0, 0)); put(tr, (w - tile, 0))
    put(bl, (0, h - tile)); put(br, (w - tile, h - tile))
    return canvas


def frame_mock(nine, bg=(0, 0, 0), size=(160, 96)):
    """Small framed box to preview a nine-slice in the crop viewer."""
    canvas = Image.new("RGB", size, bg)
    return draw_frame(canvas, nine_slice_to_sheet(nine))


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

    def __init__(self, src_rgb, target_size, out_path, title,
                 resample=Image.LANCZOS, finish=None, preview_fn=None):
        import tkinter as tk
        from PIL import ImageTk
        self.tk, self.ImageTk = tk, ImageTk

        self.src = src_rgb
        self.tw, self.th = target_size
        self.aspect = self.tw / self.th
        self.out_path = out_path
        self.saved = False
        self.resample = resample
        self.finish = finish or (lambda im: im)            # what gets saved
        self.preview_fn = preview_fn or (lambda im: im)    # what the preview shows
        blank = Image.new("RGB", target_size)
        self.out_size = self.finish(blank).size
        pw, ph = self.preview_fn(blank).size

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

        tk.Label(right, text=f"Output: {self.out_size[0]} x {self.out_size[1]}", fg="white", bg="#202020",
                 font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        tk.Label(right, text="Actual size (TFT colors)", fg="#aaaaaa", bg="#202020").pack(anchor="w", pady=(8, 0))
        self.prev1 = tk.Label(right, bg="#000000")
        self.prev1.pack(anchor="w")
        zoom = max(1, min(3, 360 // max(pw, ph)))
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

        out = to_rgb565_preview(self.preview_fn(
            render(self.src, self.int_box(), (self.tw, self.th), self.resample)))
        self._p1 = self.ImageTk.PhotoImage(out)
        self.prev1.configure(image=self._p1)
        if self.prev2 is not None:
            self._p2 = self.ImageTk.PhotoImage(
                out.resize((out.width * self.zoom, out.height * self.zoom), Image.NEAREST))
            self.prev2.configure(image=self._p2)

        bx0, by0, bx1, by1 = self.int_box()
        warn = ""
        if (bx1 - bx0) < self.tw or (by1 - by0) < self.th:
            warn = "\n(upscaling: selection is smaller\n than the output, may look soft)"
        self.info.configure(text=f"Selection: {bx1 - bx0} x {by1 - by0} px\n"
                                 f"at ({bx0}, {by0}){warn}")

    def save(self):
        save_bmp(self.finish(render(self.src, self.int_box(), (self.tw, self.th), self.resample)),
                 self.out_path)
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
    print("\nAdded by the custom firmware:")
    for n, (w, h) in EXTRA_ICONS.items():
        print(f"  {n}  ({w} x {h} tile sheet; make it from any image with: IMAGE {n})")


MAIN_MENU = [("heat_fan", "Heat/Fan"), ("home_move", "Home/Move"), ("extrude", "Extrude"),
             ("stop", "Emergency Stop"), ("gcode", "Terminal"), ("custom", "Custom"),
             ("settings", "Settings"), ("back", "Back")]


def load_font(size):
    from PIL import ImageFont
    for f in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "LiberationSans-Regular.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def cmd_preview(theme, custom, out, bg, title_bg, font_color, border=True, title="Main Menu"):
    """Render a 480x320 mockup of the main menu the way the (border) firmware draws it."""
    from PIL import ImageDraw

    def icon(name):
        p = custom / f"{name}.bmp"
        if not p.exists():
            p = find_stock(theme, name)
        return Image.open(p).convert("RGB") if p else Image.new("RGB", (ICON_W, ICON_H), (90, 90, 90))

    ins = BORDER_TILE if border else 0
    canvas = Image.new("RGB", (LCD_W, LCD_H), bg)
    d = ImageDraw.Draw(canvas)
    font = load_font(20)
    d.rectangle((ins, ins, LCD_W - ins - 1, TITLE_END_Y - 1), fill=title_bg)
    d.text((10, (TITLE_END_Y - 24) // 2 + 2), title, fill=font_color, font=font)
    for i, (name, label) in enumerate(MAIN_MENU):
        col, row = i % 4, i // 4
        x = START_X + col * (ICON_W + SPACE_X)
        y = ICON_START_Y + row * (ICON_H + SPACE_Y)
        canvas.paste(icon(name).resize((ICON_W, ICON_H)), (x, y))
        lx0, lx1 = col * (LCD_W // 4), (col + 1) * (LCD_W // 4)
        ly0, ly1 = y + ICON_H, y + ICON_H + SPACE_Y
        if border:
            lx0, lx1, ly1 = max(lx0, ins), min(lx1, LCD_W - ins), min(ly1, LCD_H - ins)
        f, fs = font, 20
        while d.textlength(label, font=f) > (lx1 - lx0) - 4 and fs > 10:  # firmware wraps; shrink here
            fs -= 1
            f = load_font(fs)
        tw = d.textlength(label, font=f)
        d.text(((lx0 + lx1 - tw) / 2, (ly0 + ly1) / 2 - fs * 0.55), label, fill=font_color, font=f)
    if border:
        bpath = custom / "border.bmp"
        sheet = Image.open(bpath).convert("RGB") if bpath.exists() \
            else nine_slice_to_sheet(default_border_nine(bg))
        draw_frame(canvas, sheet)
    out = Path(out)
    to_rgb565_preview(canvas).save(out)
    print(f"Saved preview {out}  ({'with' if border else 'without'} border"
          f"{'' if (custom / 'border.bmp').exists() or not border else ', built-in default frame'})")


def cmd_assemble(theme, custom, dest, with_fonts=False, bg=(0, 0, 0)):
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
            extra = EXTRA_ICONS.get(p.stem.lower())
            if stock:
                sw, sh, *_ = bmp_info(stock)
                if (w, h) != (sw, sh):
                    problems.append(f"size {w}x{h} differs from stock {sw}x{sh}")
            elif p.stem.lower() == "border":
                if not border_sheet_valid(w, h):
                    problems.append(f"size {w}x{h}, the firmware expects 8x64 (one border) or a --borders sheet")
            elif extra:
                if (w, h) != extra:
                    problems.append(f"size {w}x{h}, the firmware expects {extra[0]}x{extra[1]}")
            else:
                problems.append("no stock icon with this name (the firmware will ignore it)")
            if problems:
                bad.append(f"{p.name}: " + "; ".join(problems))
            shutil.copyfile(p, target)
            n += 1
    border = dest_root / "bmp" / "border.bmp"
    if not border.exists():
        save_bmp(nine_slice_to_sheet(default_border_nine(bg)), border)
        print("No custom border.bmp: added the built-in default frame (needed by the border firmware).")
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
                    help="menu background (menu_background_color): fills transparent areas, the default border's inner edge and the --preview background (default #000000)")
    ap.add_argument("--no-gui", action="store_true", help="skip the viewer; use --crop or a centered crop")
    ap.add_argument("--crop", help="crop box in source pixels: X,Y,W,H (with --no-gui)")
    ap.add_argument("--list", action="store_true", help="list icon names and sizes")
    ap.add_argument("--assemble", metavar="DEST", help="build DEST/TFT35 = stock theme + custom icons")
    ap.add_argument("--pixel", action="store_true",
                    help="nearest-neighbour scaling (crisp pixel art); always on for the border")
    ap.add_argument("--borders", nargs="+", metavar="PNG",
                    help="build border.bmp holding several borders (24x24 nine-slices), named after the files")
    ap.add_argument("--preview", metavar="PNG", help="render a 480x320 main-menu mockup to PNG")
    ap.add_argument("--title-bg", type=parse_color, default=(0, 0, 0),
                    help="title bar color for --preview (title_background_color)")
    ap.add_argument("--font-color", type=parse_color, default=(255, 255, 255),
                    help="text color for --preview (menu_font_color)")
    ap.add_argument("--no-border", action="store_true", help="--preview without the border frame")
    ap.add_argument("--with-fonts", action="store_true",
                    help="with --assemble, also include the font folder (only needed on first install)")
    a = ap.parse_args()

    if a.list:
        return cmd_list(a.theme)
    if a.preview:
        return cmd_preview(a.theme, a.custom, a.preview, a.bg, a.title_bg, a.font_color,
                           border=not a.no_border)
    if a.borders:
        return cmd_borders(a.borders, Path(a.out) if a.out else a.custom / "border.bmp", a.bg)
    if a.assemble:
        return cmd_assemble(a.theme, a.custom, a.assemble, a.with_fonts, a.bg)
    if not a.image:
        ap.error("give an IMAGE (and ICON name or --size), or use --list / --assemble")

    # Work out target size and output path
    name = a.icon
    is_border = bool(name) and name.lower().removesuffix(".bmp") == "border"
    if is_border:
        name = "border"
        size = (BORDER_TILE * 3, BORDER_TILE * 3)  # crop to a 24x24 nine-slice, saved as the 8x64 sheet
    elif a.size:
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
    if name and not is_border and need > slot_limit(name):
        sys.exit(f"{size[0]}x{size[1]} needs {need} bytes but the '{name}' slot holds {slot_limit(name)}.")

    src = flatten(Image.open(a.image), a.bg)
    resample = Image.NEAREST if (a.pixel or is_border) else Image.LANCZOS
    finish = nine_slice_to_sheet if is_border else (lambda im: im)

    if is_border and src.size == (BORDER_TILE, BORDER_TILE * 8):
        save_bmp(src, out)            # already a finished 8x64 sheet
        saved = True
    elif is_border and src.size == size:
        save_bmp(finish(src), out)    # exact 24x24 nine-slice: no cropping needed
        saved = True
    elif a.no_gui:
        if a.crop:
            x, y, w, h = (int(v) for v in a.crop.split(","))
            box = (x, y, x + w, y + h)
        else:
            box = tuple(round(v) for v in centered_box(*src.size, size[0] / size[1]))
        save_bmp(finish(render(src, box, size, resample)), out)
        saved = True
    else:
        saved = CropViewer(src, size, out, f"{Path(a.image).name} -> {out.name}",
                           resample=resample, finish=finish,
                           preview_fn=(lambda im: frame_mock(im, a.bg)) if is_border else None).run()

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
