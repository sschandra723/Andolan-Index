"""Make the link-preview images (1200 x 630) that WhatsApp, X and others show when a page is shared.

    python -m andolan share              # one per movement, plus the site's own, into site_src/share/
    python -m andolan share --only ID    # just these movements (repeat --only for more)

Each image shows the movement's name, places and when it began beside the map of India, its states and places
marked as the site marks them. Nothing on it changes from one approval to the next, so a file only changes when its
movement does. The site's image shows every protest that has not ended. The build copies the images to share/ and
points each page's og:image at its own, or at the site's.

Needs Pillow; cairocffi draws the map smoothly when installed (pip install pillow cairocffi). The images are made
during approval runs and committed, never by the site build, which uses only the Python standard library. The fonts
are the site's own, Big Shoulders and Mukta, bundled in andolan/fonts under the SIL Open Font License.
"""
from __future__ import annotations

import argparse
import io
import math
import re
from datetime import date
from pathlib import Path

from .common import DATA, ROOT, month_or_day, read_json, today_ist

W, H = 1200, 630
OUT = ROOT / "site_src" / "share"
FONTS = Path(__file__).resolve().parent / "fonts"

# the night palette in site_src/style.css
NIGHT, NIGHT3, LINE = (11, 13, 38), (26, 32, 82), (45, 52, 116)
INK, INK2, INK3 = (242, 243, 251), (180, 184, 219), (138, 143, 189)
SAFFRON, HOT, CALM, COLD = (239, 178, 43), (255, 106, 82), (34, 184, 192), (154, 157, 194)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def _mix(a: tuple, share: float, b: tuple) -> tuple:
    return tuple(round(x * share + y * (1 - share)) for x, y in zip(a, b))


FOCUS = (_mix(SAFFRON, 0.16, (42, 49, 128)), SAFFRON, 1.8)      # .st.focus: the movement's own states
HOT_ST = (_mix(HOT, 0.32, (35, 42, 102)), LINE, 0.8)            # .st.hot: states with an active protest
CALM_ST = (_mix(CALM, 0.20, (35, 42, 102)), LINE, 0.8)          # .st.calm: states with a quiet one
PLAIN = (NIGHT3, LINE, 0.8)


def _font(kind: str, size: int):
    """display: names (Big Shoulders Display, 800). label: dates (Big Shoulders Text, 700). body: Mukta."""
    from PIL import ImageFont
    try:
        if kind == "body":
            return ImageFont.truetype(str(FONTS / "Mukta-Regular.ttf"), size)
        f = ImageFont.truetype(str(FONTS / "BigShoulders.ttf"), size)
        f.set_variation_by_axes([800, 72] if kind == "display" else [700, 14])   # axes: weight, optical size
        return f
    except (OSError, ValueError):
        try:
            return ImageFont.truetype("DejaVuSans-Bold.ttf" if kind != "body" else "DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default()


def _polys(d: str) -> list[list[tuple[float, float]]]:
    """The map's paths use only M, L and Z with absolute coordinates."""
    out = []
    for part in re.split(r"(?=M)", d):
        pts = [(float(x), float(y)) for x, y in re.findall(r"(-?[\d.]+),(-?[\d.]+)", part)]
        if len(pts) > 2:
            out.append(pts)
    return out


def _project(mapd: dict, lon: float, lat: float) -> tuple[float, float]:
    p = mapd["projection"]
    return p["tx"] + p["k"] * lon * math.pi / 180, p["ty"] - p["k"] * math.log(math.tan(math.pi / 4 + lat * math.pi / 360))


def _map_layer(box: tuple[int, int, int, int], mapd: dict, styles: dict, dots: list[tuple[float, float, tuple, float]]):
    """The map, fitted into box (x, y, w, h), as an RGBA image the size of the canvas.
    styles: state name -> (fill, stroke, width); other states are plain. dots: (x, y) in map units, colour, radius."""
    from PIL import Image, ImageDraw
    bx, by, bw, bh = box
    k = min(bw / mapd["width"], bh / mapd["height"])
    ox, oy = bx + (bw - mapd["width"] * k) / 2, by + (bh - mapd["height"] * k) / 2

    def tf(p):
        return ox + p[0] * k, oy + p[1] * k
    states = [(s["name"], [list(map(tf, poly)) for poly in _polys(s["d"])]) for s in mapd["states"]]
    states.sort(key=lambda s: s[0] in styles and styles[s[0]][1] == SAFFRON)   # outlined states last, on top
    outline = [list(map(tf, poly)) for poly in _polys(mapd["outline"])]
    dots = [(*tf((x, y)), rgb, r) for x, y, rgb, r in dots]
    try:
        import cairocffi as cairo
    except ImportError:
        cairo = None
    if cairo is None:   # plain Pillow shapes, without smoothing
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        for name, polys in states:
            fill, stroke, _ = styles.get(name, PLAIN)
            for poly in polys:
                dr.polygon(poly, fill=fill, outline=stroke)
        for poly in outline:
            dr.line(poly + [poly[0]], fill=SAFFRON, width=1)
        for cx, cy, rgb, r in dots:
            dr.ellipse((cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2), fill=NIGHT)
            dr.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgb)
        return img

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    def rgb(c, a=1.0):
        ctx.set_source_rgba(c[0] / 255, c[1] / 255, c[2] / 255, a)

    def path(polys):
        for poly in polys:
            ctx.move_to(*poly[0])
            for p in poly[1:]:
                ctx.line_to(*p)
            ctx.close_path()
    for name, polys in states:
        fill, stroke, width = styles.get(name, PLAIN)
        path(polys)
        rgb(fill)
        ctx.fill_preserve()
        rgb(stroke)
        ctx.set_line_width(width)
        ctx.stroke()
    path(outline)
    rgb(SAFFRON)
    ctx.set_line_width(1.4)
    ctx.stroke()
    for cx, cy, c, r in dots:   # as .pin i: a soft glow, a ring of night, then the dot
        for grow, alpha in ((7, 0.10), (4, 0.16)):
            ctx.arc(cx, cy, r + grow, 0, 2 * math.pi)
            rgb(c, alpha)
            ctx.fill()
        ctx.arc(cx, cy, r + 1.8, 0, 2 * math.pi)
        rgb(NIGHT)
        ctx.fill()
        ctx.arc(cx, cy, r, 0, 2 * math.pi)
        rgb(c)
        ctx.fill()
    surf.flush()
    return Image.frombuffer("RGBA", (W, H), bytes(surf.get_data()), "raw", "BGRa", 0, 1)


def _wrap(text: str, font, width: int, lines: int) -> list[str] | None:
    """The text broken into at most `lines` lines no wider than width, or None if it does not fit."""
    out, cur = [], ""
    for w in text.split():
        test = (cur + " " + w).strip()
        if font.getlength(test) <= width:
            cur = test
            continue
        if cur:
            out.append(cur)
        cur = w
        if font.getlength(w) > width:
            return None
    if cur:
        out.append(cur)
    return out if len(out) <= lines else None


def _fit(text: str, font, width: int) -> str:
    """The text cut at a word so it fits on one line, with an ellipsis if anything was cut."""
    if font.getlength(text) <= width:
        return text
    words = text.split()
    while len(words) > 1 and font.getlength(" ".join(words) + "…") > width:
        words.pop()
    return " ".join(words).rstrip(",;:") + "…"


def _month(s: str) -> str:
    y, m, _ = month_or_day(s)
    return f"{MONTHS[m - 1]} {y}"


def _host(cfg: dict) -> str:
    return re.sub(r"^https?://", "", cfg.get("base_url") or "").rstrip("/")


MAP_BOX = (700, 30, 460, 570)


def movement_image(m: dict, mapd: dict, cfg: dict):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), NIGHT)
    colour = COLD if m.get("ended") else HOT
    dots = [(*_project(mapd, l["lon"], l["lat"]), colour, 9) for l in m.get("locations") or []]
    if not dots:   # no points: mark the middle of each state instead
        dots = [(s["cx"], s["cy"], colour, 9) for s in mapd["states"] if s["name"] in m["states"] and "cx" in s]
    layer = _map_layer(MAP_BOX, mapd, {s: FOCUS for s in m["states"]}, dots)
    img.paste(layer, (0, 0), layer)
    dr = ImageDraw.Draw(img)
    x, maxw = 64, 590
    dr.text((x, 58), "Andolan Index", font=_font("display", 34), fill=INK3)
    for size in (104, 96, 88, 80, 72, 64, 58, 52):   # the name, as large as fits in three lines above the places
        f = _font("display", size)
        lines = _wrap(m["name"], f, maxw, 3)
        if lines and 132 + len(lines) * round(size * 1.02) + 14 + 40 <= 492:
            break
    else:
        f = _font("display", 52)
        lines = [_fit(m["name"], f, maxw)]
    y = 132
    for ln in lines:
        dr.text((x, y), ln, font=f, fill=INK)
        y += round(f.size * 1.02)
    body = _font("body", 30)
    dr.text((x, y + 14), _fit(m["places"], body, maxw), font=body, fill=INK2)
    when = f"Since {_month(m['started'])}" + (f" · ended {_month(m['ended'])}" if m.get("ended") else "")
    dr.text((x, 510), when.upper(), font=_font("label", 30), fill=SAFFRON if not m.get("ended") else INK2)
    host = _host(cfg)
    if host:
        dr.text((x, 552), host, font=_font("body", 24), fill=INK3)
    return img


def site_image(movements: list[dict], mapd: dict, cfg: dict):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), NIGHT)
    styles, dots = {}, []
    for m in movements:
        if m.get("ended"):
            continue
        active = m["status"] == "active"
        for s in m["states"]:
            if active or s not in styles:
                styles[s] = HOT_ST if active else CALM_ST
        for l in m.get("locations") or []:
            dots.append((*_project(mapd, l["lon"], l["lat"]), HOT if active else CALM, 5.5))
    layer = _map_layer(MAP_BOX, mapd, styles, dots)
    img.paste(layer, (0, 0), layer)
    dr = ImageDraw.Draw(img)
    x = 64
    big = _font("display", 150)
    dr.text((x, 118), "Andolan", font=big, fill=INK)
    dr.text((x, 268), "Index", font=big, fill=INK)
    body = _font("body", 32)
    y = 452
    for ln in _wrap(cfg.get("tagline") or "", body, 580, 3) or []:
        dr.text((x, y), ln, font=body, fill=INK2)
        y += 42
    host = _host(cfg)
    if host:
        dr.text((x, 552), host, font=_font("body", 24), fill=INK3)
    return img


def _save(img, path: Path) -> bool:
    """Write the image, in 128 colours to keep it small, only if it differs from the file already there, so unchanged
    images never show up as changes. Returns whether it wrote."""
    buf = io.BytesIO()
    img.convert("P", palette=1, colors=128).save(buf, format="PNG")   # palette=1 is Image.ADAPTIVE
    data = buf.getvalue()
    if path.exists() and path.read_bytes() == data:
        return False
    path.write_bytes(data)
    return True


def make(only: list[str] | None = None, data: Path = DATA, today: date | None = None, out: Path = OUT) -> list[Path]:
    """Write the images; returns the files that were new or changed. Without `only`, also removes images of movements
    that no longer exist."""
    from .build import assemble, load_site_config
    cfg = load_site_config()
    movements = assemble(data, today or today_ist(), cfg["active_days"])
    mapd = read_json(ROOT / "site_src" / "india-map.json")
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for m in movements:
        if only and m["id"] not in only:
            continue
        p = out / f"{m['id']}.png"
        if _save(movement_image(m, mapd, cfg), p):
            written.append(p)
    if not only:
        p = out / "site.png"
        if _save(site_image(movements, mapd, cfg), p):
            written.append(p)
        known = {m["id"] for m in movements} | {"site"}
        for old in out.glob("*.png"):
            if old.stem not in known:
                old.unlink()
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="andolan share")
    ap.add_argument("--only", action="append", help="only this movement (repeat for more)")
    ap.add_argument("--today", type=date.fromisoformat, default=None)
    args = ap.parse_args(argv)
    written = make(args.only, today=args.today)
    print(f"wrote {len(written)} new or changed image(s) to {OUT.relative_to(ROOT)}/")
    return 0
