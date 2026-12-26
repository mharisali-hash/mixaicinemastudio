"""Balloons, captions and sound effects over a panel.

The picture model never writes a word: it can't spell a long line and can't write Urdu, and a word it drew
can't be corrected. So the lines are set here as real type, clear of the faces, in the order they are read.
"""
import functools
import math
import unicodedata
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app import brand_render as br
from app.ads import fonts as fz

KINDS = ("speech", "thought", "shout", "caption", "sfx")
INK, PAPER, CAPTION = (18, 16, 20), (255, 255, 255), (255, 243, 200)
SFX_FILL = (255, 208, 40)
COMIC = fz.ROOT / "comic-neue" / "ComicNeue-Bold.ttf"
LOUD = fz.ROOT / "bangers" / "Bangers-Regular.ttf"
# type size as a share of the page width: about 8.5 pt on A5, as printed comics have it
BASE = 0.0205
# Naskh and Nastaliq letters are small for their point size
SCRIPT_SCALE = {"latin": 1.0, "arabic": 1.22, "urdu": 1.12}
SHRINK = (1.0, 0.9, 0.81, 0.73, 0.65, 0.58)
STEPS = 9
SS = 3  # balloons are cut at three times the size and scaled down, or their edges show steps


@dataclass
class Placed:
    line: dict
    box: tuple[float, float, float, float]  # x, y, w, h in panel pixels
    rows: list[str]
    font: object
    row_h: float
    pad: tuple[float, float]
    tail: tuple[float, float] | None = None


@dataclass
class Panel:
    size: tuple[int, int]
    page_w: int
    heads: list[dict] = field(default_factory=list)  # {who, x, y, w, h} in shares of the panel
    sides: dict = field(default_factory=dict)  # cast id -> 0..1 across, from the script
    rtl: bool = False
    caps: bool = True


def script_of(text: str, language: str) -> str:
    if not br.is_rtl(text):
        return "latin"
    return "urdu" if language in ("ur", "pnb", "pa-pk") else "arabic"


@functools.lru_cache(maxsize=4096)
def _known(path: str, ch: str) -> bool:
    return fz.has_letters(path, ch)


def printable(text: str, script: str) -> str:
    """Without emoji and other signs the font has no letter for; they would print as boxes."""
    text = " ".join((text or "").split())
    if script != "latin":
        return "".join(c for c in text if unicodedata.category(c) not in ("So", "Cs", "Co", "Cn"))
    text = text.replace("…", "...").replace("—", "-").replace("–", "-")
    return "".join(c for c in text if c.isspace() or c.isascii() or _known(str(COMIC), c))


def face(kind: str, script: str) -> fz.Face:
    if script == "latin":
        return fz.Face(LOUD if kind == "sfx" else COMIC)
    got = fz.faces("modern", script)[0]
    return got["headline" if kind in ("sfx", "shout") else "body"]


def _font(kind: str, script: str, px: float):
    f = face(kind, script)
    return fz.load(str(f.path), max(8, round(px)), f.weight)


def _row_height(font, script: str) -> float:
    asc, desc = font.getmetrics()
    return (asc + desc) * (0.98 if script == "latin" else 1.0)


_SCRATCH = ImageDraw.Draw(Image.new("L", (8, 8)))


def _shapes(text: str, kind: str, script: str, px: float, max_w: float, max_h: float):
    """Ways to break the text into rows, squarest first: (w, h, rows, font, row height, padding)."""
    font = _font(kind, script, px)
    row_h = _row_height(font, script)
    padx, pady = {"caption": (0.55, 0.32), "sfx": (0.25, 0.1), "thought": (1.15, 0.85),
                  "shout": (1.45, 1.15)}.get(kind, (0.95, 0.6))
    padx, pady = padx * px, pady * px
    out, seen = [], set()
    for share in (0.95, 0.8, 0.66, 0.55, 0.45, 0.36, 0.28):
        rows = br.wrap(_SCRATCH, text, font, max_w * share - 2 * padx)
        if not rows or tuple(rows) in seen:
            continue
        seen.add(tuple(rows))
        w = max(br.text_width(_SCRATCH, r, font) for r in rows) + 2 * padx
        h = len(rows) * row_h + 2 * pady
        if w <= max_w and h <= max_h:
            out.append((w, h, rows, font, row_h, (padx, pady)))
    want = 3.2 if kind == "caption" else 1.7
    out.sort(key=lambda s: abs(math.log(s[0] / s[1] / want)))
    return out[:4]


def _overlap(a, b, gap: float = 0.0) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) + gap
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) + gap
    return max(0.0, w) * max(0.0, h) if w > 0 and h > 0 else 0.0


def _busy_map(art: Image.Image | None) -> np.ndarray | None:
    """Where the picture has detail, on a coarse grid, so a balloon goes over sky rather than over a hand."""
    if art is None:
        return None
    g = art.convert("L").resize((96, 96), Image.BILINEAR).filter(ImageFilter.FIND_EDGES)
    a = np.asarray(g, dtype=np.float32) / 255
    a[0, :] = a[-1, :] = a[:, 0] = a[:, -1] = 0
    return a


def _busy(m: np.ndarray | None, box, size) -> float:
    if m is None:
        return 0.0
    x0, y0 = int(box[0] / size[0] * 96), int(box[1] / size[1] * 96)
    x1, y1 = int((box[0] + box[2]) / size[0] * 96), int((box[1] + box[3]) / size[1] * 96)
    part = m[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)]
    return float(part.mean()) if part.size else 0.0


def head_of(panel: Panel, who: str | None) -> dict | None:
    return next((h for h in panel.heads if who and h.get("who") == who), None)


def _speaker_x(panel: Panel, who: str | None) -> float | None:
    h = head_of(panel, who)
    if h:
        return h["x"] + h["w"] / 2
    return panel.sides.get(who)


def _after(prev, box, rtl: bool) -> bool:
    """Whether `box` reads after `prev`: clearly lower, or beside it on the later side."""
    beside = box[0] + box[2] <= prev[0] if rtl else box[0] >= prev[0] + prev[2]
    if beside:
        return box[1] >= prev[1] - 1
    # on the side people read first it has to start under the other one, or it's read before it
    return box[1] >= prev[1] + prev[3] * 0.95


def place(lines: list[dict], panel: Panel, language: str, art: Image.Image | None = None) -> list[Placed]:
    W, H = panel.size
    edge = panel.page_w * 0.009
    gap = panel.page_w * 0.006
    heads = [(h["x"] * W, h["y"] * H, h["w"] * W, h["h"] * H) for h in panel.heads]
    busy = _busy_map(art)
    todo = []
    for ln in lines:
        script = script_of(ln.get("text") or "", language)
        text = printable(ln.get("text") or "", script)
        if script == "latin" and panel.caps:
            text = text.upper()
        if text:
            todo.append((ln, text, script))
    best: tuple[float, list[Placed]] | None = None
    # one size for the whole panel: a balloon set smaller than its neighbour reads as a whisper
    for scale in SHRINK:
        got, bad = _place_at(todo, panel, scale, heads, busy, edge, gap)
        if best is None or bad < best[0]:
            best = (bad, got)
        if bad < 0.02:
            break
    out = best[1] if best else []
    for p in out:
        p.tail = _tail(p, panel)
    return out


def _place_at(todo, panel: Panel, scale: float, heads, busy, edge: float, gap: float):
    W, H = panel.size
    placed: list[Placed] = []
    bad = 0.0
    spoken = [i for i, (ln, _, _) in enumerate(todo) if ln.get("kind") != "sfx"]
    for i, (ln, text, script) in enumerate(todo):
        kind = ln.get("kind") if ln.get("kind") in KINDS else "speech"
        px = panel.page_w * BASE * SCRIPT_SCALE[script] * scale * {"sfx": 2.6, "shout": 1.12, "caption": 0.94}.get(kind, 1)
        shapes = _shapes(text, kind, script, px, W - 2 * edge, H * (0.8 if len(todo) == 1 else 0.62))
        if not shapes:
            return placed, 1e6 / scale
        manual = ln.get("x") is not None and ln.get("y") is not None
        before = [p for p in placed if p.line.get("kind") != "sfx"]
        prev = before[-1].box if before and kind != "sfx" else None
        sx = _speaker_x(panel, ln.get("who"))
        # leave the later lines somewhere to go: the first of three shouldn't take the bottom
        later = len([j for j in spoken if j > i]) if kind != "sfx" else 0
        choice = None
        for rank, (w, h, rows, font, row_h, pad) in enumerate(shapes):
            if manual:
                x = min(max(ln["x"] * W - w / 2, edge), W - w - edge)
                y = min(max(ln["y"] * H - h / 2, edge), H - h - edge)
                spots = [(x, y)]
            else:
                spots = [(edge + (W - w - 2 * edge) * a / (STEPS - 1), edge + (H - h - 2 * edge) * b / (STEPS - 1))
                         for b in range(STEPS) for a in range(STEPS)]
            for x, y in spots:
                box = (x, y, w, h)
                hit = sum(_overlap(box, hb) / max(1.0, hb[2] * hb[3]) for hb in heads)
                clash = sum(_overlap(box, p.box, gap) / (w * h) for p in placed)
                fault = 0.0 if manual else 12 * clash + 3 * hit
                cost = fault + 0.08 * rank + 1.1 * _busy(busy, box, (W, H))
                if kind == "sfx":
                    cost += 0.5 * abs((y + h / 2) / H - 0.72)
                else:
                    cost += 0.9 * y / H + (0.25 * later * (y + h) / H)
                    if prev is not None and not _after(prev, box, panel.rtl):
                        fault += 1.0
                        cost += 1.0
                    if kind == "caption":
                        side = 1 - (x + w) / W if panel.rtl else x / W
                        cost += 0.4 * side
                    elif sx is not None:
                        cost += 0.7 * abs((x + w / 2) / W - sx)
                if choice is None or cost < choice[0]:
                    choice = (cost, fault, Placed(ln, box, rows, font, row_h, pad))
        placed.append(choice[2])
        bad += choice[1]
    return placed, bad


def _tail(p: Placed, panel: Panel) -> tuple[float, float] | None:
    """Where the tail points: just short of the speaker's mouth. Nobody in sight, no tail."""
    if p.line.get("kind") not in ("speech", "thought", "shout"):
        return None
    W, H = panel.size
    x, y, w, h = p.box
    cx, cy = x + w / 2, y + h / 2
    head = head_of(panel, p.line.get("who"))
    if head:
        tx, ty = (head["x"] + head["w"] / 2) * W, (head["y"] + head["h"] * 0.62) * H
        reach = max(head["w"] * W, head["h"] * H) * 0.62
    elif p.line.get("who") in panel.sides:
        tx, ty = panel.sides[p.line["who"]] * W, max(y + h + H * 0.12, H * 0.5)
        reach = 0.0
    else:
        return None
    dx, dy = tx - cx, ty - cy
    dist = math.hypot(dx, dy)
    if dist < 1:
        return None
    # from the balloon's edge, not its middle
    out = 1 / max(abs(dx) / (w / 2) if dx else 0, abs(dy) / (h / 2) if dy else 0, 1e-6)
    start = min(1.0, out) * dist
    room = dist - reach - start
    longest = min(W, H) * 0.3
    if room < panel.page_w * 0.006:
        room = panel.page_w * 0.012
        if start + room > dist:
            return None
    length = start + min(room, longest)
    return cx + dx / dist * length, cy + dy / dist * length


# ---------------------------------------------------------------- drawing

def _burst(w: float, h: float, n: int = 22) -> list[tuple[float, float]]:
    pts = []
    for i in range(n * 2):
        a = math.pi * i / n
        r = 1.0 if i % 2 == 0 else 0.83
        # a squared-off ellipse, so the points don't cut into the corners of the text
        c, s = math.cos(a), math.sin(a)
        k = (abs(c) ** 2.6 + abs(s) ** 2.6) ** (-1 / 2.6)
        pts.append((w / 2 + c * k * r * w / 2, h / 2 + s * k * r * h / 2))
    return pts


def _shape(d: ImageDraw.ImageDraw, p: Placed, ox: float, oy: float) -> None:
    kind = p.line.get("kind")
    x, y, w, h = [v * SS for v in p.box]
    x, y = x + ox, y + oy
    if kind == "caption":
        d.rectangle((x, y, x + w, y + h), fill=255)
    elif kind == "shout":
        d.polygon([(x + a, y + b) for a, b in _burst(w, h)], fill=255)
    elif kind == "thought":
        r = min(w, h) * 0.3
        d.rounded_rectangle((x + r * 0.35, y + r * 0.35, x + w - r * 0.35, y + h - r * 0.35), r, fill=255)
        nx, ny = max(3, round(w / (r * 1.25))), max(2, round(h / (r * 1.25)))
        for i in range(nx):
            cx = x + r * 0.75 + (w - r * 1.5) * i / (nx - 1)
            for cy in (y + r * 0.62, y + h - r * 0.62):
                d.ellipse((cx - r * 0.75, cy - r * 0.6, cx + r * 0.75, cy + r * 0.6), fill=255)
        for j in range(ny):
            cy = y + r * 0.75 + (h - r * 1.5) * j / (ny - 1)
            for cx in (x + r * 0.62, x + w - r * 0.62):
                d.ellipse((cx - r * 0.6, cy - r * 0.75, cx + r * 0.6, cy + r * 0.75), fill=255)
    else:
        d.rounded_rectangle((x, y, x + w, y + h), min(h * 0.48, w * 0.3), fill=255)
    if not p.tail:
        return
    tx, ty = p.tail[0] * SS + ox, p.tail[1] * SS + oy
    cx, cy = x + w / 2, y + h / 2
    dx, dy = tx - cx, ty - cy
    dist = math.hypot(dx, dy) or 1
    if kind == "thought":
        out = 1 / max(abs(dx) / (w / 2), abs(dy) / (h / 2), 1e-6)
        for k, f in ((0.25, 0.13), (0.62, 0.09), (1.0, 0.06)):
            t = min(1, out) + (1 - min(1, out)) * k
            r = max(3 * SS, h * f)
            d.ellipse((cx + dx * t - r, cy + dy * t - r, cx + dx * t + r, cy + dy * t + r), fill=255)
        return
    half = min(w, h) * 0.13
    nx, ny = -dy / dist * half, dx / dist * half
    d.polygon([(cx + nx, cy + ny), (tx, ty), (cx - nx, cy - ny)], fill=255)


def draw(img: Image.Image, placed: list[Placed], page_w: int, language: str) -> None:
    """Onto the panel picture itself, so nothing can stick out over the frame."""
    stroke = max(2, round(page_w * 0.0022))
    # sound effects belong to the picture; balloons lie over them
    for p in sorted(placed, key=lambda q: q.line.get("kind") != "sfx"):
        if p.line.get("kind") == "sfx":
            _draw_sfx(img, p, page_w)
            continue
        xs = [p.box[0], p.box[0] + p.box[2]] + ([p.tail[0]] if p.tail else [])
        ys = [p.box[1], p.box[1] + p.box[3]] + ([p.tail[1]] if p.tail else [])
        m = stroke * 3 + 6
        x0, y0 = math.floor(min(xs)) - m, math.floor(min(ys)) - m
        w, h = math.ceil(max(xs)) + m - x0, math.ceil(max(ys)) + m - y0
        big = Image.new("L", (w * SS, h * SS), 0)
        _shape(ImageDraw.Draw(big), p, -x0 * SS, -y0 * SS)
        line = big.filter(ImageFilter.MaxFilter(2 * (stroke * SS // 2) + 1))
        size = (w, h)
        img.paste(INK, (x0, y0, x0 + w, y0 + h), line.resize(size, Image.LANCZOS))
        fill = CAPTION if p.line.get("kind") == "caption" else PAPER
        img.paste(fill, (x0, y0, x0 + w, y0 + h), big.resize(size, Image.LANCZOS))
        _draw_rows(ImageDraw.Draw(img), p, INK)


def _draw_rows(d: ImageDraw.ImageDraw, p: Placed, fill, stroke: int = 0, stroke_fill=None) -> None:
    x, y, w, h = p.box
    asc, _ = p.font.getmetrics()
    top = y + (h - len(p.rows) * p.row_h) / 2
    for i, row in enumerate(p.rows):
        s, kw = br.shaped(row)
        rw = br.text_width(d, row, p.font)
        at = (x + (w - rw) / 2, top + i * p.row_h + asc)
        try:
            d.text(at, s, font=p.font, fill=fill, anchor="ls", stroke_width=stroke, stroke_fill=stroke_fill, **kw)
        except (KeyError, ValueError, OSError):
            d.text(at, s, font=p.font, fill=fill, anchor="ls", stroke_width=stroke, stroke_fill=stroke_fill)


def _draw_sfx(img: Image.Image, p: Placed, page_w: int) -> None:
    x, y, w, h = p.box
    m = round(page_w * 0.02)
    tile = Image.new("RGBA", (round(w) + 2 * m, round(h) + 2 * m), (*SFX_FILL, 0))
    q = Placed(p.line, (m, m, w, h), p.rows, p.font, p.row_h, p.pad)
    _draw_rows(ImageDraw.Draw(tile), q, (*SFX_FILL, 255), max(2, round(page_w * 0.0035)), (*INK, 255))
    # a slight tilt; joined Arabic letters stay level, they read worse slanted
    if not br.is_rtl(p.line.get("text") or ""):
        tile = tile.rotate(5, Image.BICUBIC, expand=False)
    img.paste(tile, (round(x) - m, round(y) - m), tile)


def cover_text(img: Image.Image, title: str, author: str, language: str) -> None:
    """The title across the top of the cover and the author at the foot, on a shade so they read on any art."""
    W, H = img.size
    shade = np.zeros((H, 1), dtype=np.float32)
    ys = np.linspace(0, 1, H)
    shade[:, 0] = np.clip((0.4 - ys) / 0.4, 0, 1) * 0.55
    if author:
        shade[:, 0] = np.maximum(shade[:, 0], np.clip((ys - 0.86) / 0.14, 0, 1) * 0.6)
    mask = Image.fromarray((shade * 255).astype(np.uint8), "L").resize((W, H))
    img.paste((10, 8, 14), (0, 0, W, H), mask)
    d = ImageDraw.Draw(img)
    for text, share, top, rows_max, colour in ((title, 0.15, 0.045, 3, SFX_FILL), (author, 0.034, None, 1, PAPER)):
        script = script_of(text, language)
        text = printable(text, script)
        if not text:
            continue
        px = W * share
        while True:
            font = _font("sfx", script, px)
            rows = br.wrap(d, text.upper() if script == "latin" else text, font, W * 0.86)
            if (len(rows) <= rows_max and max(br.text_width(d, r, font) for r in rows) <= W * 0.88) or px < W * 0.03:
                break
            px *= 0.93
        row_h = _row_height(font, script)
        y = H * top if top is not None else H * 0.965 - row_h * len(rows)
        p = Placed({}, (W * 0.06, y, W * 0.88, row_h * len(rows)), rows, font, row_h, (0, 0))
        _draw_rows(d, p, colour, max(2, round(px * 0.045)), INK)


