"""Product Shoot picture work on the CPU: the product layer, staging, packshots and the paste-back.

Exact mode puts the cut-out on a plain canvas where we choose, lets the edit model paint the scene around it,
then puts the real product pixels back. The guard compares fine detail inside the product's outline: if the model
moved or redrew the product, the detail no longer lines up and the take keeps the model's own version.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# product size as a share of the canvas's shorter side, and where its centre sits (0..1)
PLACEMENT = {
    "studio": (0.62, 0.5, 0.52),
    "lifestyle": (0.48, 0.5, 0.6),
    "in_use": (0.5, 0.5, 0.5),
    "flat_lay": (0.7, 0.5, 0.5),
    "close_up": (0.8, 0.5, 0.5),
    "hero": (0.55, 0.7, 0.55),
}
ASPECT_PX = {"1:1": (1024, 1024), "4:5": (896, 1120), "3:4": (896, 1184), "9:16": (768, 1344),
             "16:9": (1344, 768), "2:3": (832, 1248)}
GUARD_MIN = 0.35  # high-pass correlation inside the outline; aligned takes measured 0.6-0.9, moved ones < 0.2


def hex_rgb(value: str) -> tuple[int, int, int]:
    v = value.lstrip("#")
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def product_layer(base: Image.Image, mask: Image.Image) -> Image.Image:
    """The product alone: RGBA cropped to its outline, with a margin of nothing."""
    rgba = base.convert("RGB").convert("RGBA")
    rgba.putalpha(mask.convert("L").resize(base.size))
    box = rgba.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
    if box is None:
        raise ValueError("The cut-out found no product in this photo")
    return rgba.crop(box)


def place(layer: Image.Image, size: tuple[int, int], shot: str = "studio",
          spot: dict | None = None) -> tuple[Image.Image, tuple[int, int]]:
    """The layer scaled into a canvas of `size`. `spot` ({x, y, scale}, 0..1) is the user's own placement from the
    page's canvas; otherwise the shot's default."""
    w, h = size
    share, cx, cy = PLACEMENT.get(shot, PLACEMENT["studio"])
    if spot:
        share = float(spot.get("scale", share))
        cx, cy = float(spot.get("x", cx)), float(spot.get("y", cy))
    share = min(max(share, 0.1), 0.95)
    k = share * min(w, h) / max(layer.size)
    lw, lh = max(1, round(layer.width * k)), max(1, round(layer.height * k))
    scaled = layer.resize((lw, lh), Image.LANCZOS)
    x = min(max(round(cx * w - lw / 2), 0), max(0, w - lw))
    y = min(max(round(cy * h - lh / 2), 0), max(0, h - lh))
    full = Image.new("RGBA", size, (0, 0, 0, 0))
    full.paste(scaled, (x, y), scaled)
    return full, (x, y)


def stage(layer: Image.Image, aspect: str, shot: str, backdrop: str = "#ffffff",
          spot: dict | None = None) -> tuple[Image.Image, Image.Image]:
    """(canvas RGB for the edit model, the placed layer RGBA at canvas size for the paste-back)."""
    size = ASPECT_PX.get(aspect, ASPECT_PX["1:1"])
    placed, _ = place(layer, size, shot, spot)
    canvas = Image.new("RGB", size, hex_rgb(backdrop))
    canvas.paste(placed, (0, 0), placed)
    return canvas, placed


def _shadow(size: tuple[int, int], placed: Image.Image, style: str) -> Image.Image:
    """A shadow layer (RGBA) for a packshot, drawn from the product's own outline."""
    w, h = size
    alpha = placed.getchannel("A")
    box = alpha.getbbox()
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    if box is None or style == "none":
        return out
    x0, y0, x1, y1 = box
    pw, ph = x1 - x0, y1 - y0
    d = ImageDraw.Draw(out)
    if style in ("soft", "floating"):
        lift = round(ph * 0.06) if style == "floating" else 0
        ell = (x0 + pw * 0.08, y1 - ph * 0.03 + lift, x1 - pw * 0.08, y1 + ph * 0.05 + lift)
        d.ellipse(ell, fill=(0, 0, 0, 110 if style == "soft" else 70))
        return out.filter(ImageFilter.GaussianBlur(max(4, pw * 0.04)))
    if style == "hard":
        # the outline itself, sheared back and down, as from a light high on the left
        sil = Image.new("RGBA", size, (0, 0, 0, 0))
        sil.putalpha(alpha.point(lambda a: 90 if a > 128 else 0))
        sheared = sil.transform(size, Image.AFFINE, (1, 0.6, -0.6 * y1, 0, 1, 0), Image.BILINEAR)
        squashed = sheared.resize((w, max(1, h // 3))).crop((0, 0, w, h // 3))
        out.paste(squashed, (0, y1 - h // 3 + round(ph * 0.02)), squashed)
        return out.filter(ImageFilter.GaussianBlur(2))
    if style == "reflection":
        prod = placed.crop(box)
        flipped = prod.transpose(Image.FLIP_TOP_BOTTOM)
        fade = Image.linear_gradient("L").resize(flipped.size).point(lambda v: int((255 - v) * 0.35))
        a = Image.composite(flipped.getchannel("A"), Image.new("L", flipped.size, 0), fade)
        flipped.putalpha(Image.fromarray(np.minimum(np.asarray(a), np.asarray(fade))))
        out.paste(flipped, (x0, y1), flipped)
        return out
    return out


def packshot(layer: Image.Image, size: tuple[int, int], fill: float = 0.85, backdrop: str = "#ffffff",
             shadow: str = "soft") -> Image.Image:
    """The plain marketplace picture: the product centred on a flat colour, with our own shadow. No AI."""
    w, h = size
    k = fill * min(w, h) / max(layer.size)
    lw, lh = max(1, round(layer.width * k)), max(1, round(layer.height * k))
    scaled = layer.resize((lw, lh), Image.LANCZOS)
    placed = Image.new("RGBA", size, (0, 0, 0, 0))
    # a touch above centre leaves room for the shadow or reflection
    y = round((h - lh) / 2 - (h * 0.03 if shadow in ("soft", "floating", "reflection", "hard") else 0))
    placed.paste(scaled, ((w - lw) // 2, max(0, y)), scaled)
    canvas = Image.new("RGBA", size, (*hex_rgb(backdrop), 255))
    canvas.alpha_composite(_shadow(size, placed, shadow))
    canvas.alpha_composite(placed)
    return canvas.convert("RGB")


# ---------------------------------------------------------------- paste-back (worker)

def _lum(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L"), dtype=np.float32)


def _box(a: np.ndarray, k: int, axis: int) -> np.ndarray:
    pad = [(0, 0)] * a.ndim
    pad[axis] = (k + 1, k)
    c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float64)
    hi = np.take(c, np.arange(2 * k + 1, c.shape[axis]), axis=axis)
    lo = np.take(c, np.arange(0, c.shape[axis] - 2 * k - 1), axis=axis)
    return ((hi - lo) / (2 * k + 1)).astype(np.float32)


def _blur(a: np.ndarray, r: float) -> np.ndarray:
    # three box passes each way come close to a Gaussian; Pillow won't blur float images
    k = max(1, round(r * 0.8))
    out = a.astype(np.float32)
    for _ in range(3):
        out = _box(_box(out, k, 0), k, 1)
    return out


def alignment(result: Image.Image, placed: Image.Image) -> float:
    """How well the take's fine detail inside the outline matches the product's (normalised correlation)."""
    a = np.asarray(placed.getchannel("A"), dtype=np.float32) / 255
    inside = np.asarray(placed.getchannel("A").filter(ImageFilter.MinFilter(5)), dtype=np.float32) > 200
    if inside.sum() < 200:
        return 0.0
    r = 1.5
    lp, lr = _lum(placed.convert("RGB")), _lum(result)
    hp, hr = (lp - _blur(lp, r))[inside], (lr - _blur(lr, r))[inside]
    del a
    hp, hr = hp - hp.mean(), hr - hr.mean()
    den = float(np.sqrt((hp ** 2).sum() * (hr ** 2).sum()))
    return float((hp * hr).sum() / den) if den > 1e-6 else 0.0


def _weighted_blur(img: np.ndarray, w: np.ndarray, r: float) -> np.ndarray:
    num = np.stack([_blur(img[..., c] * w, r) for c in range(3)], -1)
    return num / np.maximum(_blur(w, r), 1e-3)[..., None]


def paste_back(result_path: Path, layer_path: Path, match_light: bool = True) -> dict:
    """Puts the real product back into the take at `result_path` (in place). Returns what happened."""
    result = Image.open(result_path).convert("RGB")
    placed = Image.open(layer_path).convert("RGBA")
    if placed.size != result.size:
        placed = placed.resize(result.size, Image.LANCZOS)
    score = alignment(result, placed)
    if score < GUARD_MIN:
        return {"pasted": False, "alignment": round(score, 3)}
    alpha = placed.getchannel("A").filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2))
    prod = np.asarray(placed.convert("RGB"), dtype=np.float32)
    res = np.asarray(result, dtype=np.float32)
    if match_light:
        # keep the product's own detail (labels, text, edges) but take the scene's broad light and colour
        w = np.asarray(placed.getchannel("A"), dtype=np.float32) / 255
        r = max(result.size) / 48
        shift = _weighted_blur(res, w, r) - _weighted_blur(prod, w, r)
        prod = np.clip(prod + 0.7 * shift, 0, 255)
    a = (np.asarray(alpha, dtype=np.float32) / 255)[..., None]
    out = prod * a + res * (1 - a)
    Image.fromarray(out.round().astype(np.uint8)).save(result_path)
    return {"pasted": True, "alignment": round(score, 3), "match_light": match_light}


# ---------------------------------------------------------------- call-outs (phase 3)

def callouts(img: Image.Image, notes: list[dict], language: str | None = None, theme: str = "light") -> Image.Image:
    """Feature labels with a thin leader line to a point on the product. Each note is {text, x, y} with x, y the
    point (0..1); the label goes to whichever side has more room. Urdu and Arabic are shaped like the ad text."""
    from app import brand_render as br
    from app.ads import fonts

    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    w, h = out.size
    size = max(16, round(min(w, h) / 34))
    ink, card = ((25, 25, 25), (255, 255, 255, 225)) if theme == "light" else ((250, 250, 250), (20, 20, 20, 200))
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for i, n in enumerate(notes[:6]):
        text = " ".join(str(n.get("text", "")).split())[:60]
        if not text:
            continue
        face = fonts.faces(fonts.DEFAULT_PRESET, fonts.script_of(language, text))[0]["body"]
        font = fonts.load(str(face.path), size, face.weight)
        s, kw = br.shaped(text)
        tw = br.text_width(d, text, font)
        px, py = float(n.get("x", 0.5)) * w, float(n.get("y", 0.5)) * h
        right = px < w / 2
        lx = w - tw - size * 2.2 if right else size * 1.2
        ly = min(max(py - size, size), h - size * 2.4)
        pad = size * 0.5
        box = (lx - pad, ly - pad * 0.6, lx + tw + pad, ly + size * 1.35 + pad * 0.6)
        ld.rounded_rectangle(box, radius=size * 0.6, fill=card)
        edge = box[0] if right else box[2]
        ld.line([(px, py), (edge, (box[1] + box[3]) / 2)], fill=(*ink, 220), width=max(2, size // 9))
        r = max(3, size // 4)
        ld.ellipse((px - r, py - r, px + r, py + r), fill=(*ink, 255), outline=card, width=max(1, r // 2))
        ld.text((lx, ly), s, font=font, fill=(*ink, 255), **kw)
    out = Image.alpha_composite(out.convert("RGBA"), layer)
    return out.convert("RGB")
