"""Page sizes and panel grids. Everything is in shares of the trimmed page, so a grid fits any size."""

# trim size in mm, and the dpi pages are drawn at (A4 at 300 dpi would be 35 MB a page in memory for little gain)
SIZES = {
    "a5": {"label": "A5", "mm": (148.0, 210.0), "dpi": 300},
    "a4": {"label": "A4", "mm": (210.0, 297.0), "dpi": 220},
    "us": {"label": "US comic", "mm": (168.0, 260.0), "dpi": 250},
    "square": {"label": "Square", "mm": (210.0, 210.0), "dpi": 220},
}
MARGIN_MM, GUTTER_MM = 8.0, 3.6
MAX_PANELS = 6

# panels on the page -> grids; a grid is rows of (height, [widths])
GRIDS: dict[int, dict[str, list]] = {
    1: {"1a": [(1, [1])]},
    2: {"2a": [(1, [1]), (1, [1])], "2b": [(3, [1]), (2, [1])]},
    3: {"3a": [(5, [1]), (4, [1, 1])], "3b": [(4, [1, 1]), (5, [1])], "3c": [(1, [1]), (1, [1]), (1, [1])]},
    4: {"4a": [(1, [1, 1]), (1, [1, 1])], "4b": [(4, [1]), (4, [1, 1]), (3, [1])],
        "4c": [(1, [3, 2]), (1, [2, 3])]},
    5: {"5a": [(4, [1]), (3, [1, 1]), (3, [1, 1])], "5b": [(3, [1, 1]), (4, [1]), (3, [1, 1])],
        "5c": [(3, [3, 2]), (3, [2, 3]), (3, [1])]},
    6: {"6a": [(1, [1, 1]), (1, [1, 1]), (1, [1, 1])], "6b": [(1, [3, 2]), (1, [2, 3]), (1, [3, 2])]},
}


def options(count: int) -> list[str]:
    return list(GRIDS.get(count, {}))


def pick(count: int, n: int) -> str:
    """The grid for page n: neighbours differ, and the same book always comes out the same."""
    keys = options(count)
    return keys[n % len(keys)]


def size_px(size: str) -> tuple[int, int]:
    s = SIZES[size]
    return tuple(round(v / 25.4 * s["dpi"]) for v in s["mm"])


def boxes(layout: str, size: str, rtl: bool = False) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) per panel in reading order; an Urdu page reads from the right."""
    if layout == "cover":
        return [(0.0, 0.0, 1.0, 1.0)]
    grid = GRIDS[int(layout[0])][layout]
    pw, ph = SIZES[size]["mm"]
    mx, my, gx, gy = MARGIN_MM / pw, MARGIN_MM / ph, GUTTER_MM / pw, GUTTER_MM / ph
    tall = 1 - 2 * my - gy * (len(grid) - 1)
    total = sum(h for h, _ in grid)
    out, y = [], my
    for h, widths in grid:
        bh = tall * h / total
        wide = 1 - 2 * mx - gx * (len(widths) - 1)
        x = mx
        for w in widths:
            bw = wide * w / sum(widths)
            out.append((1 - x - bw if rtl else x, y, bw, bh))
            x += bw + gx
        y += bh + gy
    return out


def art_size(box, size: str, pixels: float = 1_050_000) -> tuple[int, int]:
    """What to ask the picture model for: the frame's shape at about a megapixel, in 16s."""
    pw, ph = SIZES[size]["mm"]
    ratio = max(0.4, min(2.5, (box[2] * pw) / (box[3] * ph)))
    h = (pixels / ratio) ** 0.5
    return round(h * ratio / 16) * 16, round(h / 16) * 16
