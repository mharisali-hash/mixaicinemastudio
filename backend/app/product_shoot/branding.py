"""New product (Product Shoot): a product from words, a logo and brand kit, then the product in its packs.

The steps follow how packaging tools work (container, brand, label, mockup), with the one thing they all get
wrong handled here: the name. Exact-name logos are set in our own fonts; designed logos (Ideogram) and the
packs (Qwen edit) are read back by the vision model and redrawn once when the name comes out wrong.

The packs carry only the words the user typed. Nothing is invented: no "organic", "halal" or "100%".
"""
from __future__ import annotations

import logging
import re

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import library as lib
from app.config import get_settings
from app.models import BrandKit, MediaItem
from app.product_shoot import logo_marks as lm
from app.product_shoot.service import EDIT_MODEL, _gen_of, results_folder, store_picture

log = logging.getLogger(__name__)

DRAFT_HOME = "product-shoot:new"
LOGO_HOME = "product-shoot:logo"
PRODUCT_MODEL = "zimage_turbo"
LOGO_MODEL = "ideogram4"
NO_TEXT = "text, letters, words, label, logo, writing, watermark, packaging, brand name"

PACKS: dict[str, tuple[str, str]] = {
    "stand_pouch": ("Stand-up pouch", "a matte stand-up pouch with a zip top"),
    "window_pouch": ("Pouch with window", "a matte stand-up pouch with a zip top and a clear window on the front"),
    "kraft_pouch": ("Kraft pouch", "a brown kraft paper stand-up pouch with a zip top"),
    "tuck_box": ("Carton box", "an upright printed cardboard carton box"),
    "gift_box": ("Gift box", "a premium rigid gift box with a lid, slightly open"),
    "jar": ("Glass jar", "a glass jar with a lid and a wrap-around front label"),
    "tin": ("Round tin", "a round metal tin with a printed lid and side"),
}
SHOW: dict[str, str] = {
    "beside": "Put some of the product from picture 2 on the surface in front of the pack, looking exactly like "
              "picture 2.",
    "spilling": "Show the product from picture 2 spilling out of the opened pack onto the surface in front of it, "
                "looking exactly like picture 2.",
    "pack_only": "",
}


def _clean(s: str | None, n: int) -> str:
    # quotes would end the quoted words in our prompts early
    return re.sub(r"\s+", " ", (s or "").replace('"', "").replace("“", "").replace("”", "")).strip()[:n]


def _feel(feel: str) -> lm.Feel:
    if feel not in lm.FEELS:
        raise HTTPException(422, f"Unknown feel '{feel}'")
    return lm.FEELS[feel]


def colours_of(feel: str, palette: list[str] | None) -> list[str]:
    base = [h for h, _ in _feel(feel).palette]
    picked = [p for p in (palette or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", p or "")]
    return (picked + base[len(picked):])[:3]


def options() -> dict:
    return {"feels": [{"id": k, "label": f.label, "colours": [h for h, _ in f.palette]} for k, f in lm.FEELS.items()],
            "layouts": [{"id": k, "label": v} for k, v in lm.LAYOUTS.items()],
            "packs": [{"id": k, "label": v[0]} for k, v in PACKS.items()],
            "show": list(SHOW)}


def _list(db: Session, ws: str, home: str, limit: int = 24):
    items = db.scalars(select(MediaItem).where(MediaItem.workspace_id == ws, MediaItem.home == home)
                       .order_by(MediaItem.created_at.desc()).limit(limit)).all()
    return lib.items_out(db, list(items))


def drafts(db: Session, ws: str):
    return _list(db, ws, DRAFT_HOME)


def logos(db: Session, ws: str):
    return _list(db, ws, LOGO_HOME)


def kit_packs(db: Session, ws: str, kit_id: str, limit: int = 24):
    from sqlalchemy import func

    from app.models import Generation

    rows = db.scalars(select(MediaItem).join(Generation, Generation.id == MediaItem.generation_id).where(
        MediaItem.workspace_id == ws, MediaItem.removed_at.is_(None),
        func.json_extract(Generation.params, "$.product_shoot.tab") == "pack",
        func.json_extract(Generation.params, "$.product_shoot.kit_id") == kit_id,
    ).order_by(MediaItem.created_at.desc()).limit(limit)).all()
    return lib.items_out(db, list(rows))


# ---------------------------------------------------------------- step 1: the product from words

def product_prompt(what: str, look: str | None) -> str:
    extra = f", {look}" if look else ""
    return (f"Professional e-commerce product photo of {what}{extra}, the real product itself without any packaging, "
            "neatly arranged and centred on a seamless pure white background, soft even studio light, gentle "
            "natural shadow underneath, true-to-life colours and texture, sharp focus, high detail, photorealistic")


def make_products(db: Session, cur, body) -> dict:
    from app.api.library import make_images
    from app.schemas import ImageGenerateIn

    what = _clean(body.what, 200)
    if not what:
        raise HTTPException(422, "Say what the product is")
    out = make_images(ImageGenerateIn(prompt=product_prompt(what, _clean(body.look, 200)), negative=NO_TEXT,
                                      aspect="1:1", count=body.count, seed=body.seed, model=PRODUCT_MODEL,
                                      title=what[:120]),
                      db, cur, extra={"product_shoot": {"tab": "new_product", "what": what}}, home=DRAFT_HOME)
    return {"items": out.items, "jobs": out.jobs}


# ---------------------------------------------------------------- step 2: logos and the brand kit

def exact_logos(db: Session, cur, body) -> list:
    name, what, tagline = _clean(body.name, 40), _clean(body.what, 60), _clean(body.tagline, 60)
    if not name:
        raise HTTPException(422, "Type the brand name")
    cols = colours_of(body.feel, body.palette)
    out = []
    for layout in lm.LAYOUTS:
        img = lm.draw(layout, name, what=what, tagline=tagline, feel=body.feel, colours=cols)
        out.append(store_picture(db, cur.workspace_id, cur.id, img, f"{name} · {lm.LAYOUTS[layout]} logo",
                                 home=LOGO_HOME, params={"product_shoot": {
                                     "tab": "logo", "kind": "exact", "layout": layout, "feel": body.feel,
                                     "name": name, "colours": cols}}))
    return lib.items_out(db, out)


def logo_prompt(name: str, what: str, tagline: str, feel: lm.Feel, cols: list[str]) -> str:
    names = {h: n for h, n in feel.palette}
    colour_words = " and ".join(names.get(c, c) for c in cols[:2])
    sell = f" for a {what} brand" if what else ""
    tag = f', with the small line "{tagline}" under the name' if tagline else ""
    return (f'A professional flat vector logo{sell}: a simple, memorable emblem with the brand name "{name}" '
            f"in clear, well-spaced lettering{tag}. {feel.words.capitalize()} style, {colour_words} colours. "
            "Centred on a plain white background, crisp clean edges, balanced, no mockup, no other words.")


def designed_logos(db: Session, cur, body) -> dict:
    from app.api.library import make_images
    from app.schemas import ImageGenerateIn

    name, what, tagline = _clean(body.name, 40), _clean(body.what, 60), _clean(body.tagline, 60)
    if not name:
        raise HTTPException(422, "Type the brand name")
    cols = colours_of(body.feel, body.palette)
    out = make_images(ImageGenerateIn(prompt=logo_prompt(name, what, tagline, _feel(body.feel), cols), aspect="1:1",
                                      count=body.count, seed=body.seed, model=LOGO_MODEL,
                                      title=f"{name} · designed logo"),
                      db, cur, extra={"product_shoot": {"tab": "logo", "kind": "designed", "feel": body.feel,
                                                        "name": name, "colours": cols}}, home=LOGO_HOME)
    return {"items": out.items, "jobs": out.jobs}


def _transparent(db: Session, cur, item_id: str, name: str) -> str:
    """A logo drawn on white gets its backdrop keyed out, so it sits on any pack colour."""
    from app.print_studio import logo as plogo

    item, g = _gen_of(db, cur.workspace_id, item_id, "Logo")
    with Image.open(get_settings().data_dir / g.file_path) as im:
        im.load()
        rgba = im.convert("RGBA")
    if not plogo.opaque(rgba):
        return item.id if item is not None else g.id
    cut = plogo.key(rgba)
    if cut is None:
        return item.id if item is not None else g.id
    keep = store_picture(db, cur.workspace_id, cur.id, cut, f"{name} · logo", home=LOGO_HOME,
                         params={"product_shoot": {"tab": "logo", "kind": "cut", "from": g.id}})
    return keep.id


def save_brand(db: Session, cur, body) -> dict:
    """The picked logo into a brand kit (new, or one the user already has), so Ads and Print use it too."""
    from app.brand_schemas import merged_settings

    name = _clean(body.name, 40)
    if not name:
        raise HTTPException(422, "Type the brand name")
    logo_id = _transparent(db, cur, body.logo_id, name)
    cols = colours_of(body.feel, body.palette)
    names = {h: n for h, n in _feel(body.feel).palette}
    logo = {"media_id": logo_id, "description": f"The {name} logo"}
    ws = cur.workspace_id
    if body.kit_id:
        kit = db.get(BrandKit, body.kit_id)
        if kit is None or kit.workspace_id != ws:
            raise HTTPException(404, "Brand kit not found")
        kit.logos = {**(kit.logos or {}), "primary": logo}
    else:
        first = db.scalar(select(BrandKit.id).where(BrandKit.workspace_id == ws).limit(1)) is None
        kit = BrandKit(workspace_id=ws, name=name, palette=[{"hex": c, "name": names.get(c)} for c in cols],
                       tagline=_clean(body.tagline, 300), style_text=_feel(body.feel).words, logos={"primary": logo},
                       settings=merged_settings(None).model_dump(), is_default=first)
        db.add(kit)
    db.flush()
    return {"kit_id": kit.id, "logo_id": logo_id}


# ---------------------------------------------------------------- step 3: packs

def pack_words(kit: BrandKit, what: str, weight: str, line: str) -> list[str]:
    return [w for w in (kit.name.strip(), what, weight, line) if w]


def pack_instruction(kind: str, kit: BrandKit, words: list[str], show: str, has_product: bool) -> str:
    pack = PACKS[kind][1]
    cols = [c.get("hex") for c in (kit.palette or []) if isinstance(c, dict) and c.get("hex")]
    names = [c.get("name") or c.get("hex") for c in (kit.palette or []) if isinstance(c, dict)]
    colour = f" in a {' and '.join(n for n in names[:2] if n)} colour scheme matching the logo" if cols else \
        " in colours matching the logo"
    lines = " ".join(f'"{w}"' for w in words[1:])
    under = f" Below the logo, print {lines} in neat, clear lettering." if lines else ""
    product = ""
    if has_product:
        if kind == "window_pouch":
            product = " Through the clear window, the product from picture 2 is visible inside the pouch."
        product += (" " + SHOW[show]) if SHOW.get(show) else ""
    allowed = ", ".join(f'"{w}"' for w in words)
    return (f"Make a photorealistic professional studio packshot of {pack}{colour}. Print the logo from picture 1 "
            "large and centred on the front of the pack, exactly as it is: the same letters, shapes and colours, "
            f"nothing changed.{under}{product} The front of the pack faces the camera. Seamless light background, "
            "soft studio light, a gentle shadow, sharp focus, premium retail packaging design. The only words "
            f"anywhere on the pack are {allowed}. No other words, letters, badges, claims or logos.")


def packs(db: Session, cur, body) -> dict:
    from app import brand as br
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    kit = db.get(BrandKit, body.kit_id)
    if kit is None or kit.workspace_id != ws:
        raise HTTPException(404, "Brand kit not found")
    logo_id = (kit.logos or {}).get("primary", {}).get("media_id")
    logo = br.media_generation(db, ws, logo_id)
    if logo is None:
        raise HTTPException(422, "This brand kit has no logo yet; pick or upload one first")
    product = _gen_of(db, ws, body.product_id, "Product picture")[1] if body.product_id else None
    words = pack_words(kit, _clean(body.what, 50), _clean(body.weight, 20), _clean(body.line, 50))
    check_lines = words + ([kit.tagline.strip()] if (kit.tagline or "").strip() else [])
    folder = results_folder(db, ws)
    items, jobs = [], []
    for kind in body.kinds:
        if kind not in PACKS:
            raise HTTPException(422, f"Unknown pack '{kind}'")
        show = body.show if product is not None else "pack_only"
        text = pack_instruction(kind, kit, words, show, product is not None)
        out = make_edits(ImageEditIn(source_ids=[logo.id] + ([product.id] if product is not None else []),
                                     instruction=text, count=body.takes, seed=body.seed, aspect=body.aspect,
                                     model=EDIT_MODEL, engine="edit", folder_id=folder,
                                     title=f"{kit.name} · {PACKS[kind][0]}"),
                         db, cur, extra={"product_shoot": {"tab": "pack", "kind": kind, "kit_id": kit.id,
                                                           "pack_text": {"name": kit.name.strip(),
                                                                         "lines": check_lines}}})
        items += out.items
        jobs += out.jobs
    return {"items": items, "jobs": jobs}


# ---------------------------------------------------------------- the worker's read-back of a pack

def _score(path, want: dict, tick) -> dict | None:
    from app import ideogram_caption as ic

    seen = ic.read_text(path, tick)
    if seen is None:
        return None
    got = set(ic._tokens(" ".join(seen.lines)))
    name_missing = sorted(set(ic._tokens(want["name"])) - got)
    p = ic.problems(want["lines"], seen.lines)
    # a wrong brand name is what sinks a pack; a stray small word is worth less
    return {"name_ok": not name_missing, "name_missing": name_missing, "extra": p["extra"], "missing": p["missing"],
            "count": 4 * len(name_missing) + len(p["missing"]) + len(p["extra"]),
            "seen": [s[:80] for s in seen.lines[:12]]}


def second_look(ctx, gen, render, abs_path, result):
    """After a pack: read its words back; a misspelt name (or invented words) gets one redraw on a new seed,
    and the better of the two is kept. params.product_shoot.name_check records what was seen."""
    from app import ideogram_caption as ic

    ps = (gen.params or {}).get("product_shoot") or {}
    want = ps.get("pack_text") or {}
    if not want.get("name") or not get_settings().ideogram_text_check or not ic._readable(want.get("lines") or []):
        return result
    tick = lambda: ctx.progress(0.97, "Checking the name on the pack")  # noqa: E731
    tick()
    first = _score(abs_path, want, tick)
    record: dict = {"first": first}
    best = first
    if first and first["count"]:
        seed = (int(gen.seed or 0) + 7919) % 2147483647
        tmp = abs_path.with_name(f"{abs_path.stem}_retry{abs_path.suffix}")
        ctx.progress(0.5, "Redrawing: the name came out wrong")
        try:
            try:
                again = render(seed, tmp)
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "JobCancelled":
                    raise
                log.warning("pack redraw failed, keeping the first picture: %s", e)
                again = None
            if again is not None:
                second = _score(tmp, want, tick)
                record["second"] = second
                if second is not None and second["count"] < first["count"]:
                    tmp.replace(abs_path)
                    gen.seed, result, best = seed, again, second
        finally:
            tmp.unlink(missing_ok=True)
    record["name_ok"] = bool(best and best["name_ok"])
    gen.params = {**(gen.params or {}), "product_shoot": {**ps, "name_check": record}}
    return result
