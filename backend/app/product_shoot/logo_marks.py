"""Exact-name logos: the brand name set in our own fonts, so the spelling is always right.

Three layouts a small brand actually uses: a seal (round, for pouch fronts and stickers), a wordmark with a
small ornament (box lids, shop signs) and a badge (rounded square with the initials, for app icons and
social pictures). Drawn at 2x and scaled down, on a transparent background.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from PIL import Image, ImageDraw

from app.ads import fonts as fz
from app.ads.fonts import Face

ROOT = fz.ROOT
SS = 2  # supersampling


@dataclass(frozen=True)
class Feel:
    label: str
    words: str  # for the designed logos and the packs
    name_face: Face
    small_face: Face
    caps: bool
    palette: tuple[tuple[str, str], ...]  # (hex, name): main, accent, light


def _mont(w: int) -> Face:
    return Face(ROOT / "montserrat" / fz.MONTSERRAT, w)


FEELS: dict[str, Feel] = {
    "natural": Feel("Natural", "natural, earthy, hand-crafted, wholesome",
                    Face(ROOT / "playfair-display" / fz.PLAYFAIR, 800), _mont(600), False,
                    (("#3f5a2a", "olive green"), ("#b9853f", "warm caramel"), ("#f4ecdc", "cream"))),
    "desi": Feel("Traditional desi", "traditional South Asian, warm, heritage, festive",
                 Face(ROOT / "dm-serif-display" / "DMSerifDisplay-Regular.ttf"), _mont(600), False,
                 (("#7a1f1f", "deep maroon"), ("#e39b2d", "saffron"), ("#f7e7c4", "ivory"))),
    "premium": Feel("Premium", "premium, minimal, elegant, luxurious",
                    Face(ROOT / "playfair-display" / fz.PLAYFAIR, 600), _mont(500), True,
                    (("#151515", "black"), ("#c9a54c", "gold"), ("#f5f0e6", "warm white"))),
    "modern": Feel("Bold modern", "bold, modern, clean, confident",
                   Face(ROOT / "archivo-black" / "ArchivoBlack-Regular.ttf"), _mont(700), True,
                   (("#1d3557", "navy"), ("#e63946", "red"), ("#f1faee", "off white"))),
    "playful": Feel("Playful", "playful, friendly, cheerful, rounded",
                    Face(ROOT / "poppins" / "Poppins-ExtraBold.ttf"), Face(ROOT / "poppins" / "Poppins-SemiBold.ttf"),
                    False, (("#e8590c", "orange"), ("#1c9a8a", "teal"), ("#fff4e6", "cream"))),
}
LAYOUTS = {"seal": "Seal", "wordmark": "Wordmark", "badge": "Badge"}


def _font(face: Face, px: float):
    return fz.load(str(face.path), int(px), face.weight)


def _rgb(hex_: str) -> tuple[int, int, int]:
    h = hex_.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(hex_: str) -> float:
    r, g, b = (c / 255 for c in _rgb(hex_))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _on(fill: str, a: str, b: str) -> str:
    # whichever of the two reads better on the fill
    return a if abs(_lum(a) - _lum(fill)) >= abs(_lum(b) - _lum(fill)) else b


def _width(font, text: str, track: float) -> float:
    if not text:
        return 0.0
    return sum(font.getlength(c) for c in text) + track * (len(text) - 1)


def _fit(face: Face, text: str, max_w: float, max_px: float, track_em: float = 0.0):
    px = max_px
    while px > 12:
        f = _font(face, px)
        if _width(f, text, track_em * px) <= max_w:
            return f, track_em * px
        px *= 0.94
    return _font(face, 12), track_em * 12


def _draw_tracked(d: ImageDraw.ImageDraw, cx: float, y: float, text: str, font, fill, track: float) -> None:
    """Centred on cx, top of the text box at y, with letter spacing."""
    x = cx - _width(font, text, track) / 2
    for c in text:
        d.text((x, y), c, font=font, fill=fill)
        x += font.getlength(c) + track


def _arc(img: Image.Image, text: str, cx: float, cy: float, r: float, font, fill, track: float) -> None:
    """Text along the top of a circle, reading left to right, centred on 12 o'clock."""
    widths = [font.getlength(c) for c in text]
    total = (sum(widths) + track * (len(text) - 1)) / r
    a = -total / 2
    asc, desc = font.getmetrics()
    for c, w in zip(text, widths):
        mid = a + (w / 2) / r
        tile = Image.new("RGBA", (int(w + 8), asc + desc + 8), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((4, 4), c, font=font, fill=fill)
        rot = tile.rotate(-math.degrees(mid), resample=Image.BICUBIC, expand=True)
        x = cx + r * math.sin(mid) - rot.width / 2
        y = cy - r * math.cos(mid) - rot.height / 2
        img.alpha_composite(rot, (int(x), int(y)))
        a += (w + track) / r


def _diamond(d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, fill) -> None:
    d.polygon([(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy)], fill=fill)


def _lines(name: str) -> list[str]:
    words = name.split()
    if len(words) < 2 or len(name) <= 11:
        return [name]
    # two balanced lines
    best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return [" ".join(words[:best]), " ".join(words[best:])]


def _ink_bottom(img: Image.Image, ink: str, m: float) -> float:
    """Lowest row holding the monogram's ink colour (the badge fill itself is a different colour)."""
    import numpy as np

    a = np.asarray(img.convert("RGB"), dtype=np.int16)
    hit = (np.abs(a - np.array(_rgb(ink))).sum(axis=2) < 60)[int(m) + 1:-int(m) - 1]
    rows = np.where(hit.any(axis=1))[0]
    return float(rows.max() + int(m) + 1) if len(rows) else img.height * 0.5


def initials(name: str) -> str:
    words = [w for w in name.split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or name[:1].upper()


def seal(name: str, ring: str, feel: Feel, colours: list[str]) -> Image.Image:
    main, accent, light = colours
    S = 1024 * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2
    R = 0.47 * S
    d.ellipse((c - R, c - R, c + R, c + R), fill=main)
    ink = _on(main, light, accent)
    d.ellipse((c - R * 0.94, c - R * 0.94, c + R * 0.94, c + R * 0.94), outline=accent, width=int(5 * SS))
    inner = R * 0.68
    d.ellipse((c - inner, c - inner, c + inner, c + inner), outline=accent, width=int(3 * SS))
    if ring:
        band = R * 0.94 - inner
        f, tr = _fit(feel.small_face, ring.upper(), math.pi * (inner + band / 2) * 0.95, band * 0.42, 0.18)
        _arc(img, ring.upper(), c, c, inner + band * 0.5, f, ink, tr)
    for side in (-1, 1):
        _diamond(d, c + side * (inner + (R * 0.94 - inner) / 2), c, 12 * SS, accent)
    # stacked words fill the centre better than one long line
    lines = name.split() if 1 < len(name.split()) <= 3 else _lines(name)
    lines = [ln.upper() if feel.caps else ln for ln in lines]
    max_w = inner * (1.5 if len(lines) == 1 else 1.35)
    px = inner * (0.62 if len(lines) == 1 else 0.5 if len(lines) == 2 else 0.36)
    fonts = [_fit(feel.name_face, ln, max_w, px, 0.04 if feel.caps else 0.0) for ln in lines]
    size = min(f.size for f, _ in fonts)
    fonts = [(_font(feel.name_face, size), (0.04 * size if feel.caps else 0.0)) for _ in lines]
    asc, desc = fonts[0][0].getmetrics()
    lh = (asc + desc) * 0.95
    y = c - lh * len(lines) / 2 - desc * 0.2
    y -= lh * 0.12
    for ln, (f, tr) in zip(lines, fonts):
        _draw_tracked(d, c, y, ln, f, ink, tr)
        y += lh
    # a short rule and three points under the name, so the lower half isn't bare
    ry = min(y + 24 * SS, c + inner * 0.72)
    d.line((c - inner * 0.32, ry, c + inner * 0.32, ry), fill=accent, width=int(3 * SS))
    for i in (-1, 0, 1):
        _diamond(d, c + i * 30 * SS, ry + 34 * SS, 7 * SS, accent)
    return img.resize((1024, 1024), Image.LANCZOS)


def wordmark(name: str, line: str, feel: Feel, colours: list[str]) -> Image.Image:
    main, accent, _ = colours
    W, H = 1600 * SS, 760 * SS
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = W / 2
    text = name.upper() if feel.caps else name
    f, tr = _fit(feel.name_face, text, W * 0.86, H * 0.42, 0.06 if feel.caps else 0.0)
    asc, desc = f.getmetrics()
    top = H * 0.18
    # ornament: a diamond between two hairlines
    oy = top + 10 * SS
    _diamond(d, cx, oy, 11 * SS, accent)
    d.line((cx - 140 * SS, oy, cx - 26 * SS, oy), fill=accent, width=int(3 * SS))
    d.line((cx + 26 * SS, oy, cx + 140 * SS, oy), fill=accent, width=int(3 * SS))
    ny = oy + 34 * SS
    _draw_tracked(d, cx, ny, text, f, main, tr)
    if line:
        small, str_ = _fit(feel.small_face, line.upper(), W * 0.7, H * 0.075, 0.28)
        sy = ny + asc + desc + 26 * SS
        sw = _width(small, line.upper(), str_)
        d.line((cx - sw / 2 - 70 * SS, sy + small.size * 0.6, cx - sw / 2 - 22 * SS, sy + small.size * 0.6),
               fill=accent, width=int(3 * SS))
        d.line((cx + sw / 2 + 22 * SS, sy + small.size * 0.6, cx + sw / 2 + 70 * SS, sy + small.size * 0.6),
               fill=accent, width=int(3 * SS))
        _draw_tracked(d, cx, sy, line.upper(), small, accent, str_)
    box = img.getbbox()
    if box:
        pad = 40 * SS
        img = img.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(W, box[2] + pad), min(H, box[3] + pad)))
    return img.resize((img.width // SS, img.height // SS), Image.LANCZOS)


def badge(name: str, line: str, feel: Feel, colours: list[str]) -> Image.Image:
    main, accent, light = colours
    S = 1024 * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = 0.06 * S
    d.rounded_rectangle((m, m, S - m, S - m), radius=0.16 * S, fill=main)
    ink = _on(main, light, accent)
    mono = initials(name)
    f, tr = _fit(feel.name_face, mono, S * 0.62, S * 0.40, 0.02)
    _draw_tracked(d, S / 2, S * 0.15, mono, f, ink, tr)
    # below the ink actually drawn: a serif J hangs under the baseline
    rule_y = _ink_bottom(img, ink, m) + 26 * SS
    d.line((S * 0.36, rule_y, S * 0.64, rule_y), fill=accent, width=int(5 * SS))
    nm = name.upper()
    nf, ntr = _fit(feel.small_face, nm, S * 0.74, S * 0.085, 0.16)
    _draw_tracked(d, S / 2, rule_y + 30 * SS, nm, nf, ink, ntr)
    if line:
        lf, ltr = _fit(feel.small_face, line.upper(), S * 0.7, S * 0.042, 0.22)
        _draw_tracked(d, S / 2, rule_y + 30 * SS + nf.size * 1.35, line.upper(), lf, accent, ltr)
    return img.resize((1024, 1024), Image.LANCZOS)


def draw(layout: str, name: str, *, what: str, tagline: str, feel: str, colours: list[str]) -> Image.Image:
    f = FEELS[feel]
    if layout == "seal":
        return seal(name, what, f, colours)
    if layout == "wordmark":
        return wordmark(name, tagline or what, f, colours)
    return badge(name, tagline, f, colours)
