"""Panels and their lettering onto a page, and the two PDFs made from the finished pages."""
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app.comics import layouts as lo
from app.comics import lettering as lt
from app.print_studio.export import Page, write_pdf

FRAME = (18, 16, 20)
EMPTY = (226, 222, 214)
QUALITY = 92


def trim(im: Image.Image, heads: list[dict] | None = None) -> tuple[Image.Image, list[dict]]:
    """Without the white margin and black frame the picture models like to draw round a comic panel: the page has
    frames of its own. Only when there is such a margin on three sides, so a white sky or snow stays."""
    heads = heads or []
    a = np.asarray(im.convert("L"))
    h, w = a.shape

    def edge(rows: np.ndarray) -> tuple[int, int]:
        """(white margin, margin with the dark line inside it) in rows from the first one."""
        most = int(len(rows) * 0.08)
        white = 0
        while white < most and (rows[white] > 225).mean() > 0.97:
            white += 1
        end = white
        # the line runs between the margins of the other two sides, so it isn't as wide as the picture
        while white and end < white + most // 2 and (rows[end] < 90).mean() > 0.8:
            end += 1
        return white, end

    sides = [edge(a), edge(a[::-1]), edge(a.T), edge(a.T[::-1])]
    if sum(s[0] >= 3 for s in sides) < 3:
        return im, heads
    # a couple more pixels for the soft edge of the line
    top, bottom, left, right = (s[1] + 2 if s[0] else 0 for s in sides)
    nw, nh = w - left - right, h - top - bottom
    moved = [{**q, "x": (q["x"] * w - left) / nw, "y": (q["y"] * h - top) / nh, "w": q["w"] * w / nw,
              "h": q["h"] * h / nh} for q in heads]
    return im.crop((left, top, w - right, h - bottom)), moved


def fit(im: Image.Image, w: int, h: int, heads: list[dict] | None = None) -> tuple[Image.Image, list[dict]]:
    """The art filling the frame, and its heads moved with the crop. The crop leans towards the heads."""
    k = max(w / im.width, h / im.height)
    sw, sh = max(w, round(im.width * k)), max(h, round(im.height * k))
    heads = heads or []
    fx = sum(q["x"] + q["w"] / 2 for q in heads) / len(heads) if heads else 0.5
    fy = min((q["y"] + q["h"] / 2 for q in heads), default=0.4)
    x = round(min(max(fx * sw - w / 2, 0), sw - w))
    y = round(min(max(fy * sh - h * 0.42, 0), sh - h))
    out = im.convert("RGB").resize((sw, sh), Image.LANCZOS).crop((x, y, x + w, y + h))
    moved = []
    for q in heads:
        a, b = (q["x"] * sw - x) / w, (q["y"] * sh - y) / h
        c, e = a + q["w"] * sw / w, b + q["h"] * sh / h
        a, b, c, e = max(0.0, a), max(0.0, b), min(1.0, c), min(1.0, e)
        if c - a > 0.01 and e - b > 0.01:
            moved.append({"who": q.get("who"), "x": a, "y": b, "w": c - a, "h": e - b})
    return out, moved


def render(page: dict, art: dict[str, Path], *, size: str, language: str, rtl: bool, caps: bool, title: str = "",
           author: str = "") -> tuple[Image.Image, dict[str, list[float]]]:
    """The page, and where each line's balloon went (line id -> x, y, w, h in shares of its panel)."""
    W, H = lo.size_px(size)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    where: dict[str, list[float]] = {}
    cover = page["kind"] == "cover"
    border = max(3, round(W * 0.0022))
    for panel, box in zip(page["panels"], lo.boxes(page["layout"], size, rtl)):
        x, y, w, h = round(box[0] * W), round(box[1] * H), round(box[2] * W), round(box[3] * H)
        src = art.get(panel["id"])
        heads: list[dict] = []
        if src is not None:
            with Image.open(src) as im:
                clean, heads = trim(im, panel.get("heads"))
                tile, heads = fit(clean, w, h, heads)
        else:
            tile = Image.new("RGB", (w, h), EMPTY)
        if cover:
            lt.cover_text(tile, title, author, language)
        else:
            ctx = lt.Panel((w, h), W, heads, panel.get("sides") or {}, rtl, caps)
            placed = lt.place(panel.get("lines") or [], ctx, language, tile if src is not None else None)
            lt.draw(tile, placed, W, language)
            for p in placed:
                bx, by, bw, bh = p.box
                where[p.line["id"]] = [round(v, 4) for v in (bx / w, by / h, bw / w, bh / h)]
        img.paste(tile, (x, y))
        if not cover:
            d.rectangle((x, y, x + w - 1, y + h - 1), outline=FRAME, width=border)
    return img, where


def jpeg(img: Image.Image, dpi: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=QUALITY, subsampling=0, dpi=(dpi, dpi), optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------- PDFs

def _pt(size: str) -> tuple[float, float]:
    return tuple(v * 72 / 25.4 for v in lo.SIZES[size]["mm"])


def reading_pdf(files: list[Path], size: str, title: str) -> bytes:
    w, h = _pt(size)
    px = lo.size_px(size)
    return write_pdf([Page(w, h, f.read_bytes(), px, (0, 0, w, h)) for f in files], title)


def booklet_order(n: int, rtl: bool = False) -> list[tuple[int | None, int | None]]:
    """(left, right) page numbers for each printed side, for a stack folded once and stapled in the fold.
    None is a blank: they go before the back page, so the last page stays the back cover."""
    total = -(-n // 4) * 4
    pages: list[int | None] = list(range(1, n + 1))
    if n > 1:
        pages = pages[:-1] + [None] * (total - n) + pages[-1:]
    else:
        pages += [None] * (total - n)
    out = []
    for i in range(total // 2):
        low, high = pages[i], pages[total - 1 - i]
        # the outer side of a sheet has the earlier page on the right; its inner side, on the left
        pair = (high, low) if i % 2 == 0 else (low, high)
        out.append(pair[::-1] if rtl else pair)
    return out


def booklet_pdf(files: list[Path], size: str, title: str, rtl: bool = False) -> bytes:
    w, h = _pt(size)
    px = lo.size_px(size)
    sides = []
    for left, right in booklet_order(len(files), rtl):
        got = [(files[n - 1].read_bytes(), px, (k * w, 0, w, h)) for k, n in enumerate((left, right)) if n]
        first = got[0] if got else (None, px, (0, 0, w, h))
        sides.append(Page(w * 2, h, first[0], first[1], first[2], more=got[1:]))
    return write_pdf(sides, title)
