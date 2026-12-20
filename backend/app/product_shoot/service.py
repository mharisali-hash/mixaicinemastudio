"""Product Shoot (M25, contract v44): product photos, product videos and products on a model.

Everything here is built on the studio's own routes (image edit and generate, video, Photo Studio's cut-out), so
the usual checks run unchanged: content rules, rights, the queue and the Library. What this adds:

- products: a hidden working copy of the user's photo, cut out once (Photo Studio's BiRefNet), so the user's
  own Library item never changes;
- Exact mode: the cut-out staged on a canvas we lay out, the scene painted around it by the edit model, then the
  real product pasted back by the worker (compose.paste_back, guarded);
- packshots drawn on the CPU, videos with the product held still, try-on on an AI model or an uploaded person.
"""
from __future__ import annotations

import shutil
import uuid

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import library as lib
from app import thumbs
from app.config import get_settings
from app.models import Folder, Generation, Job, MediaItem, new_id
from app.product_shoot import compose
from app.product_shoot import recipes as rc

PRODUCT_HOME = "product-shoot:product"
STAGE_HOME = "product-shoot:stage"
MODEL_HOME = "product-shoot:model"
FOLDER_NAME = "Product Shoot"
EDIT_MODEL = "qwen_image_edit_2511"
PERSON_MODEL = "zimage_turbo"


# ---------------------------------------------------------------- small helpers

def _gen_of(db: Session, ws: str, ref: str, what: str = "Picture") -> tuple[MediaItem | None, Generation]:
    item = db.get(MediaItem, ref)
    if item is not None and item.workspace_id == ws:
        g = db.get(Generation, item.generation_id) if item.generation_id else None
    else:
        item, g = None, db.get(Generation, ref)
        if g is not None and g.workspace_id != ws:
            g = None
        if g is not None and g.target_type == "media":
            item = db.get(MediaItem, g.target_id)
    if g is None or g.target_type.startswith("implant_"):
        raise HTTPException(404, f"{what} not found")
    if not (g.media_type or "").startswith("image/") or g.status not in lib.FINISHED or not g.file_path:
        raise HTTPException(422, f"The {what.lower()} isn't a finished picture")
    return item, g


def results_folder(db: Session, ws: str) -> str:
    """Finished shots go to one Library folder, so they're easy to find next to everything else."""
    f = db.scalar(select(Folder).where(Folder.workspace_id == ws, Folder.name == FOLDER_NAME,
                                       Folder.parent_id.is_(None)))
    if f is None:
        f = Folder(id=new_id(), workspace_id=ws, name=FOLDER_NAME, kind="any")
        db.add(f)
        db.flush()
    return f.id


def store_picture(db: Session, ws: str, user_id: str, img: Image.Image, title: str, *, home: str | None,
                  params: dict, folder_id: str | None = None, fmt: str = "png") -> MediaItem:
    """A picture we made on the CPU, as a finished Library item (hidden when `home` is set)."""
    folder, rel = lib.media_dir(ws)
    folder.mkdir(parents=True, exist_ok=True)  # a new workspace's first picture may be drawn here
    name = f"{uuid.uuid4().hex}.{fmt}"
    path = folder / name
    if fmt == "jpg":
        img.convert("RGB").save(path, quality=95)
        media_type = "image/jpeg"
    else:
        img.save(path)
        media_type = "image/png"
    thumbs.ensure_all(path, media_type)
    item = MediaItem(id=new_id(), workspace_id=ws, kind="image", origin="generated", title=title[:300], tags=[],
                     width=img.width, height=img.height, folder_id=folder_id, home=home)
    g = Generation(workspace_id=ws, project_id=None, target_type="media", target_id=item.id, kind="image",
                   version=1, status="ready", prompt="", seed=0, file_path=f"{rel}/{name}", media_type=media_type,
                   params={"width": img.width, "height": img.height,
                           "created_by": {"user_id": user_id, "flow": "product_shoot"}, **params})
    db.add(item)
    db.add(g)
    db.flush()
    item.generation_id = g.id
    return item


# ---------------------------------------------------------------- products

def _cutout_of(db: Session, item: MediaItem) -> tuple[str, Generation | None, str | None, str | None]:
    """(state, base picture, mask, running job) for a product: ready | cutting | failed."""
    gens = db.scalars(select(Generation).where(Generation.target_type == "media", Generation.target_id == item.id)
                      .order_by(Generation.version.desc())).all()
    for g in gens:
        p = g.params or {}
        if (p.get("restore") or {}).get("tool") != "cutout" and not p.get("cutout"):
            continue
        if g.status in ("queued", "generating"):
            return "cutting", None, None, g.job_id
        c = p.get("cutout") or {}
        if g.status == "ready" and c.get("mask_file") and c.get("base_id"):
            return "ready", db.get(Generation, c["base_id"]), c["mask_file"], None
        return "failed", None, None, None
    return "failed", None, None, None


def product_out(db: Session, item: MediaItem) -> dict:
    state, base, _, job_id = _cutout_of(db, item)
    return {"id": item.id, "title": item.title, "state": state, "photo_id": base.id if base else None,
            "cutout_id": item.generation_id, "job_id": job_id,
            "created_at": item.created_at.isoformat() if item.created_at else None}


def list_products(db: Session, ws: str, limit: int = 40) -> list[dict]:
    items = db.scalars(select(MediaItem).where(MediaItem.workspace_id == ws, MediaItem.home == PRODUCT_HOME)
                       .order_by(MediaItem.created_at.desc()).limit(limit)).all()
    return [product_out(db, i) for i in items]


def add_product(db: Session, ws: str, user_id: str, source_ref: str, title: str | None = None) -> dict:
    """A hidden copy of the photo, cut out. The user's own Library item is left exactly as it was."""
    from app.photo import restore as rs

    src_item, src = _gen_of(db, ws, source_ref, "Product photo")
    data = get_settings().data_dir
    folder, rel = lib.media_dir(ws)
    ext = (src.file_path.rsplit(".", 1)[-1] or "png").lower()
    name = f"{uuid.uuid4().hex}.{ext}"
    shutil.copyfile(data / src.file_path, folder / name)
    thumbs.ensure_all(folder / name, src.media_type)
    w, h = lib._image_dims(src)
    item = MediaItem(id=new_id(), workspace_id=ws, kind="image", origin="upload",
                     title=(title or (src_item.title if src_item else "Product"))[:300], tags=[],
                     width=w, height=h, home=PRODUCT_HOME)
    g = Generation(workspace_id=ws, project_id=None, target_type="media", target_id=item.id, kind="upload",
                   version=1, status="ready", prompt="", seed=0, file_path=f"{rel}/{name}",
                   media_type=src.media_type,
                   params={"size": [w, h], "product_of": src.id,
                           "created_by": {"user_id": user_id, "flow": "product_shoot"}})
    db.add(item)
    db.add(g)
    db.flush()
    item.generation_id = g.id
    try:
        rs.queue_tool(db, g, "cutout", {"edge": {"feather": 0.8, "shift": 0}}, user_id,
                      note="Product Shoot cut-out")
    except rs.RestoreError as e:
        raise HTTPException(422, str(e)) from None
    db.flush()
    return product_out(db, item)


def _product(db: Session, ws: str, product_id: str) -> MediaItem:
    item = db.get(MediaItem, product_id)
    if item is None or item.workspace_id != ws or item.home != PRODUCT_HOME:
        raise HTTPException(404, "Product not found; add it on the Product Shoot page first")
    return item


def layer_of(db: Session, ws: str, product_id: str) -> tuple[Image.Image, Generation]:
    """The product cut out (RGBA, cropped), and its un-cut photo."""
    from app.photo import cutout as co

    item = _product(db, ws, product_id)
    state, base, mask_rel, _ = _cutout_of(db, item)
    if state == "cutting":
        raise HTTPException(409, "The product is still being cut out; try again in a few seconds")
    if state != "ready" or base is None:
        raise HTTPException(422, "The cut-out of this product failed; add the photo again")
    data = get_settings().data_dir
    photo = Image.open(data / base.file_path)
    mask = co.load_mask(data / mask_rel, photo.size)
    try:
        return compose.product_layer(photo, mask), base
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


def delete_product(db: Session, ws: str, product_id: str) -> None:
    item = _product(db, ws, product_id)
    lib.delete_item(db, item)


# ---------------------------------------------------------------- photos

def scene_words(scene_id: str | None, scene_text: str | None) -> tuple[str, rc.Scene | None]:
    scene = rc.SCENES.get(scene_id or "")
    if scene_id and scene is None:
        raise HTTPException(422, f"Unknown scene '{scene_id}'")
    text = (scene_text or "").strip()
    if scene is None and not text:
        raise HTTPException(422, "Pick a scene or describe one")
    return (f"{scene.prompt}{'. ' + text if text else ''}" if scene else text), scene


def _shot_words(shot: str) -> str:
    if shot not in rc.SHOTS:
        raise HTTPException(422, f"Unknown shot type '{shot}'")
    return rc.SHOTS[shot][1]


def exact_instruction(scene: str, shot: str, shadow: str, props: list[str], has_style: bool) -> str:
    props_words = f" Add {', '.join(props)} around it as props, never covering it." if props else ""
    style = " Match the colours, light and mood of picture 2." if has_style else ""
    return (f"Replace the plain background of picture 1 with this setting: {scene}. Make it {_shot_words(shot)}, "
            f"with {rc.SHADOWS.get(shadow, rc.SHADOWS['soft'])[1]}.{props_words}{style} Keep the product in "
            "picture 1 exactly as it is: the same position, size, shape, colours, label and text. Do not move, "
            "redraw or crop the product. Photorealistic commercial product photography.")


def free_instruction(scene: str, shot: str, shadow: str, props: list[str], has_style: bool) -> str:
    props_words = f" Add {', '.join(props)} as props." if props else ""
    style = " Match the colours, light and mood of picture 2." if has_style else ""
    return (f"Make {_shot_words(shot)} of the product from picture 1 in this setting: {scene}, with "
            f"{rc.SHADOWS.get(shadow, rc.SHADOWS['soft'])[1]}.{props_words}{style} Keep the product's shape, "
            "colours, materials, label and logo as in picture 1. Photorealistic commercial product photography.")


def photos(db: Session, cur, body) -> dict:
    """One run per product and per shape: Exact or Free takes into the Product Shoot folder."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    scene, scene_rec = scene_words(body.scene_id, body.scene_text)
    shot = body.shot or (scene_rec.shot if scene_rec else "studio")
    style = _gen_of(db, ws, body.style_id, "Style picture")[1] if body.style_id else None
    shapes = [rc.MARKETPLACES[m]["aspect"] for m in body.marketplaces if m in rc.MARKETPLACES] or [body.aspect]
    shapes = list(dict.fromkeys(shapes))
    folder = results_folder(db, ws)
    items, jobs = [], []
    for pid in body.product_ids:
        layer, base = layer_of(db, ws, pid)
        for aspect in shapes:
            recipe = {"tab": "photos", "mode": body.mode, "product_id": pid, "scene_id": body.scene_id,
                      "shot": shot, "aspect": aspect, "shadow": body.shadow}
            if body.mode == "exact":
                canvas, placed = compose.stage(layer, aspect, shot, rc.BACKDROPS.get(body.backdrop or "", "#ffffff")
                                               if not (body.backdrop or "").startswith("#") else body.backdrop,
                                               body.spot.model_dump() if body.spot else None)
                staged = store_picture(db, ws, cur.id, canvas, "Product Shoot stage", home=STAGE_HOME,
                                       params={"product_shoot": {"stage_of": pid}})
                lfolder, lrel = lib.media_dir(ws)
                lname = f"{uuid.uuid4().hex}.layer.png"
                placed.save(lfolder / lname)
                recipe["paste"] = {"layer": f"{lrel}/{lname}", "match_light": body.match_light}
                sources = [staged.id] + ([style.id] if style else [])
                text = exact_instruction(scene, shot, body.shadow, body.props, style is not None)
                edit_aspect = None  # the canvas already has the shape
            else:
                sources = [base.id] + ([style.id] if style else [])
                text = free_instruction(scene, shot, body.shadow, body.props, style is not None)
                edit_aspect = aspect if aspect in ("1:1", "16:9", "9:16", "4:3", "3:4", "2:3", "3:2") else "3:4"
            out = make_edits(ImageEditIn(source_ids=sources, instruction=text, count=body.takes, seed=body.seed,
                                         model=EDIT_MODEL, aspect=edit_aspect, folder_id=folder, engine="edit",
                                         title=f"Product Shoot · {scene_rec.label if scene_rec else 'Own scene'}"),
                             db, cur, extra={"product_shoot": recipe})
            items += out.items
            jobs += out.jobs
    return {"items": items, "jobs": jobs}


def packshot(db: Session, cur, body) -> dict:
    """Plain-colour marketplace pictures, drawn here (no GPU): one per product and size."""
    ws = cur.workspace_id
    sizes = [(m, rc.MARKETPLACES[m]["px"]) for m in body.marketplaces if m in rc.MARKETPLACES] \
        or [(body.aspect, list(compose.ASPECT_PX.get(body.aspect, (1024, 1024))))]
    backdrop = body.backdrop if (body.backdrop or "").startswith("#") else rc.BACKDROPS.get(body.backdrop or "white",
                                                                                            "#ffffff")
    folder = results_folder(db, ws)
    out = []
    for pid in body.product_ids:
        layer, _ = layer_of(db, ws, pid)
        for name, (w, h) in sizes:
            img = compose.packshot(layer, (w, h), body.fill, backdrop, body.shadow)
            label = rc.MARKETPLACES[name]["label"] if name in rc.MARKETPLACES else name
            item = store_picture(db, ws, cur.id, img, f"Packshot · {label}", home=None, folder_id=folder, fmt="jpg",
                                 params={"product_shoot": {"tab": "packshot", "product_id": pid, "size": name,
                                                           "shadow": body.shadow, "backdrop": backdrop}})
            out.append(item)
    return {"items": out}


# ---------------------------------------------------------------- videos

def video_prompt(camera: str, motion: str | None, note: str | None) -> str:
    if camera not in rc.CAMERA_MOVES:
        raise HTTPException(422, f"Unknown camera move '{camera}'")
    if motion and motion not in rc.SCENE_MOTIONS:
        raise HTTPException(422, f"Unknown scene motion '{motion}'")
    parts = [f"Commercial product video, {rc.CAMERA_MOVES[camera][1]}."]
    if motion:
        parts.append(f"Around the product {rc.SCENE_MOTIONS[motion][1]}.")
    if note and note.strip():
        parts.append(note.strip().rstrip(".") + ".")
    parts.append(rc.KEEP_PRODUCT)
    return " ".join(parts)


def video(db: Session, cur, body) -> dict:
    from app.api.videos import make_video
    from app.schemas import VideoGenerateIn

    if body.duration_s not in rc.VIDEO_LENGTHS:
        raise HTTPException(422, f"Length must be one of {', '.join(map(str, rc.VIDEO_LENGTHS))} seconds")
    out = make_video(VideoGenerateIn(prompt=video_prompt(body.camera, body.scene_motion, body.note),
                                     image_id=body.image_id, duration_s=float(body.duration_s), aspect=body.aspect,
                                     seed=body.seed, folder_id=results_folder(db, cur.workspace_id),
                                     title=f"Product video · {rc.CAMERA_MOVES[body.camera][0]}"),
                     db, cur, extra={"product_shoot": {"tab": "videos", "camera": body.camera,
                                                       "scene_motion": body.scene_motion}})
    return {"item": out}


def suggest_motion(db: Session, ws: str, image_id: str) -> dict:
    """Three camera moves and a scene motion for this picture, from what the Product Shoot recipe says about it
    (its scene and shot) and, when there's no recipe, from its shape."""
    _, g = _gen_of(db, ws, image_id)
    ps = (g.params or {}).get("product_shoot") or {}
    scene = rc.SCENES.get(ps.get("scene_id") or "")
    shot = ps.get("shot") or (scene.shot if scene else "studio")
    by_shot = {"studio": ["push_in", "orbit", "light_sweep"], "lifestyle": ["parallax", "push_in", "handheld"],
               "in_use": ["handheld", "push_in", "pull_out"], "flat_lay": ["parallax", "rise", "push_in"],
               "close_up": ["light_sweep", "pan_label", "push_in"], "hero": ["pull_out", "parallax", "light_sweep"]}
    by_scene = {"water-splash": "ripples", "ice": "mist", "petals": "petals", "wood-table": "steam",
                "kitchen-counter": "steam", "winter-snow": "snow", "lawn-garden": "breeze", "velvet": "sparkle",
                "mirror": "sparkle", "eid-lights": "sparkle", "living-window": "light_rays",
                "dark-moody": "steam", "linen-flatlay": "light_rays", "wedding-marigold": "petals"}
    if ps.get("tab") == "on_model":
        return {"camera": ["handheld", "push_in", "orbit"], "scene_motion": "breeze",
                "why": "A model shot looks best with a gentle handheld move and a little breeze."}
    return {"camera": by_shot.get(shot, by_shot["studio"]),
            "scene_motion": by_scene.get(scene.id) if scene else None,
            "why": f"Picked for a {rc.SHOTS.get(shot, rc.SHOTS['studio'])[0].lower()} shot"
                   + (f" in “{scene.label}”." if scene else ".")}


# ---------------------------------------------------------------- AI models and try-on

def person_prompt(p) -> str:
    pick = rc.MODEL_PICKER
    for key in ("gender", "age", "look", "body", "hair", "pose"):
        if getattr(p, key) not in pick[key]:
            raise HTTPException(422, f"Unknown {key} '{getattr(p, key)}'")
    return (f"Full-length fashion catalogue photo of an adult {pick['look'][p.look]} {pick['gender'][p.gender]} "
            f"{pick['age'][p.age]}, {pick['body'][p.body]}, {pick['hair'][p.hair]}, {pick['pose'][p.pose]}, "
            "wearing a plain fitted white t-shirt and plain dark trousers with simple shoes, modestly dressed, "
            "plain light grey studio backdrop, soft even studio light, sharp focus, photorealistic")


def make_model(db: Session, cur, body) -> dict:
    """A made-up adult model, saved (hidden) for reuse on the On a model tab."""
    from app.api.library import make_images
    from app.schemas import ImageGenerateIn

    out = make_images(ImageGenerateIn(prompt=person_prompt(body), aspect="2:3", count=body.count, seed=body.seed,
                                      model=PERSON_MODEL, title=(body.name or "AI model")[:120]),
                      db, cur, extra={"product_shoot": {"tab": "model", "picker": body.model_dump(
                          exclude={"count", "seed", "name"})}}, home=MODEL_HOME)
    return {"items": out.items, "jobs": out.jobs}


def list_models(db: Session, ws: str, limit: int = 40) -> list:
    items = db.scalars(select(MediaItem).where(MediaItem.workspace_id == ws, MediaItem.home == MODEL_HOME)
                       .order_by(MediaItem.created_at.desc()).limit(limit)).all()
    return lib.items_out(db, list(items))


def _real_person(item: MediaItem | None, g: Generation) -> bool:
    """Anything but a model made on this page (or a try-on result of one) counts as a real person's photo."""
    if item is not None and item.home == MODEL_HOME:
        return False
    ps = (g.params or {}).get("product_shoot") or {}
    return not (ps.get("tab") in ("on_model", "view") and ps.get("ai_model"))


def _check_words(text: str, real: bool) -> None:
    low = text.lower()
    if real and any(w in low for w in rc.NOT_ON_REAL_PEOPLE):
        raise HTTPException(422, "That isn't something we put on a photo of a real person. Pick another item, "
                                 "or use an AI model.")


def tryon_instruction(wear: rc.Wear, n_items: int, framing: str, note: str, where: str | None) -> str:
    items = "the item from picture 2" if n_items == 1 else "the items from pictures 2 and 3"
    keeps = f" Keep their {' and '.join(wear.keeps)}." if wear.keeps else ""
    setting = {"keep": "Keep the background and lighting of picture 1.",
               "studio": "Put them on a plain light studio backdrop with soft even light."}.get(
        where or "keep", f"Put them in this setting: {where}.")
    extra = " No other jewellery." if wear.id in ("necklace", "earrings", "watch") else ""
    return (f"Dress the person in picture 1 in {items}, {wear.words}. Keep the person's face, hair, skin tone, "
            f"body shape and pose exactly as they are.{keeps} Take the item's cut, length, sleeves, neckline, "
            "colour, pattern, embroidery, fabric texture and any logos or prints exactly from the product picture, "
            f"fitted naturally with realistic folds and shadows. Fully clothed, with the same coverage or more. "
            f"{setting}{extra} {rc.FRAMING[framing]}{' ' + note.strip() if note and note.strip() else ''}")


def on_model(db: Session, cur, body) -> dict:
    """The product(s) on one or more people: an AI model from this page, or an uploaded person (with consent)."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    wear = rc.WEAR.get(body.category)
    if wear is None:
        raise HTTPException(422, f"Unknown category '{body.category}'")
    if not 1 <= len(body.product_ids) <= 2:
        raise HTTPException(422, "Pick one or two products (a top and trousers, say)")
    products = [_gen_of(db, ws, p, "Product")[1] for p in body.product_ids]
    folder = results_folder(db, ws)
    items, jobs = [], []
    for person_ref in body.person_ids:
        p_item, person = _gen_of(db, ws, person_ref, "Person photo")
        real = _real_person(p_item, person)
        if real and not body.consent:
            raise HTTPException(422, "Tick that this is you, or that you have this person's permission")
        _check_words(body.note or "", real)
        _check_words(body.where or "", real)
        for p in products:
            _check_words(" ".join(filter(None, [p.prompt, (p.params or {}).get("user_prompt")])), real)
        framings = [wear.framing] + ([wear.extra_close] if wear.extra_close else [])
        for framing in framings:
            recipe = {"tab": "on_model", "category": wear.id, "framing": framing, "ai_model": not real,
                      "person_id": person.id, "product_ids": [p.id for p in products]}
            if real:
                recipe["consent"] = {"by": cur.id, "ticked": True}
            out = make_edits(ImageEditIn(source_ids=[person.id] + [p.id for p in products],
                                         instruction=tryon_instruction(wear, len(products), framing, body.note or "",
                                                                       body.where),
                                         count=body.takes, seed=body.seed, model=EDIT_MODEL, engine="edit",
                                         folder_id=folder, title=f"On a model · {wear.label}"),
                             db, cur, extra={"product_shoot": recipe})
            items += out.items
            jobs += out.jobs
    return {"items": items, "jobs": jobs}


def views(db: Session, cur, body) -> dict:
    """The same shot from other sides (front, side, back) or in another pose."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    item, g = _gen_of(db, ws, body.image_id)
    ps = (g.params or {}).get("product_shoot") or {}
    out_items, out_jobs = [], []
    for v in body.views:
        if v not in rc.VIEWS:
            raise HTTPException(422, f"Unknown view '{v}'")
        pose = f", {rc.MODEL_PICKER['pose'][body.pose]}" if body.pose in rc.MODEL_PICKER["pose"] else ""
        text = (f"Show the same person wearing exactly the same outfit, photographed {rc.VIEWS[v]}{pose}. Keep "
                "their face, hair, body, every garment, its colours, prints and details, the background and the "
                "lighting exactly the same.") if ps.get("tab") == "on_model" else \
            (f"Show exactly the same product photographed {rc.VIEWS[v]}, in the same setting and light. Keep its "
             "shape, colours, materials, label and text exactly the same.")
        out = make_edits(ImageEditIn(source_ids=[g.id], instruction=text, count=1, model=EDIT_MODEL, engine="edit",
                                     folder_id=results_folder(db, ws), title=f"View · {v.replace('_', ' ')}"),
                         db, cur, extra={"product_shoot": {**ps, "tab": "view", "view": v, "from_id": g.id}})
        out_items += out.items
        out_jobs += out.jobs
    return {"items": out_items, "jobs": out_jobs}


def recolour(db: Session, cur, body) -> dict:
    """The same shot in other colours: one take per colour name."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    _, g = _gen_of(db, ws, body.image_id)
    ps = (g.params or {}).get("product_shoot") or {}
    items, jobs = [], []
    for colour in body.colours:
        c = " ".join(colour.split())[:40]
        if not c:
            continue
        what = "the outfit the person wears" if ps.get("tab") == "on_model" else "the product"
        out = make_edits(ImageEditIn(source_ids=[g.id], count=1, model=EDIT_MODEL, engine="edit",
                                     instruction=f"Change the colour of {what} to {c}. Keep its pattern, print, "
                                                 "texture, shape, label and everything else in the picture exactly "
                                                 "the same.",
                                     folder_id=results_folder(db, ws), title=f"Colour · {c}"),
                         db, cur, extra={"product_shoot": {**ps, "tab": "colour", "colour": c, "from_id": g.id}})
        items += out.items
        jobs += out.jobs
    return {"items": items, "jobs": jobs}


# ---------------------------------------------------------------- phase 3: rooms, packaging, the listing set

PACKAGING = {
    "box": "a matte cardboard product box, the design printed on its front",
    "pouch": "a stand-up foil pouch, the design printed on its front",
    "bottle": "a frosted glass bottle with the design as its label",
    "jar": "a glass jar with the design as a wrap-around label",
    "bag": "a paper shopping bag with rope handles, the design printed on its side",
    "tshirt": "a plain t-shirt laid flat, the design printed on the chest",
    "mug": "a white ceramic mug, the design printed on its side",
    "tin": "a round metal tin, the design printed on its lid",
}


def in_room(db: Session, cur, body) -> dict:
    """The product placed in the user's own room photo, at a believable size."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    _, room = _gen_of(db, ws, body.room_id, "Room photo")
    _, base = layer_of(db, ws, body.product_id)
    where = (body.where or "").strip() or "where it would naturally go"
    size = f" It is about {body.size_cm} cm across in real life; keep that scale." if body.size_cm else ""
    text = (f"Place the product from picture 2 into the room in picture 1, {where}.{size} Match the room's light, "
            "shadows and perspective. Keep the room exactly as it is, and keep the product's shape, colours, "
            "materials and label exactly as in picture 2. Photorealistic.")
    out = make_edits(ImageEditIn(source_ids=[room.id, base.id], instruction=text, count=body.takes, seed=body.seed,
                                 model=EDIT_MODEL, engine="edit", folder_id=results_folder(db, ws),
                                 title="In your room"),
                     db, cur, extra={"product_shoot": {"tab": "room", "product_id": body.product_id}})
    return {"items": out.items, "jobs": out.jobs}


def packaging(db: Session, cur, body) -> dict:
    """The user's logo or label design on packaging, one take per kind."""
    from app.api.library import make_edits
    from app.schemas import ImageEditIn

    ws = cur.workspace_id
    _, design = _gen_of(db, ws, body.design_id, "Design")
    scene, _ = scene_words(body.scene_id or "plain-white", None)
    items, jobs = [], []
    for kind in body.kinds:
        if kind not in PACKAGING:
            raise HTTPException(422, f"Unknown packaging '{kind}'")
        text = (f"Make a photorealistic product mockup photo of {PACKAGING[kind]}, {scene}. Use the design from "
                "picture 1 exactly: the same logo, letters, colours and layout, wrapped naturally onto the surface "
                "with realistic curvature, lighting and texture. Do not change or add any words.")
        out = make_edits(ImageEditIn(source_ids=[design.id], instruction=text, count=1, aspect=body.aspect,
                                     model=EDIT_MODEL, engine="edit", folder_id=results_folder(db, ws),
                                     title=f"Mockup · {kind}"),
                         db, cur, extra={"product_shoot": {"tab": "packaging", "kind": kind}})
        items += out.items
        jobs += out.jobs
    return {"items": items, "jobs": jobs}


LISTING_SCENES = {"clothing": ["concrete-studio", "linen-flatlay"], "beauty": ["marble", "bathroom-shelf"],
                  "food": ["wood-table", "kitchen-counter"], "jewellery": ["velvet", "mirror"],
                  "home": ["living-window", "shelf-plants"], "seasonal": ["eid-lights", "plain-white"]}


def listing_set(db: Session, cur, body) -> dict:
    """Everything a product page needs in one click: the white main picture, two scenes, a close-up and a video
    once the first scene is ready (the page starts the video from that picture)."""
    from types import SimpleNamespace as NS

    group = body.group if body.group in LISTING_SCENES else "home"
    pk = packshot(db, cur, NS(product_ids=[body.product_id], marketplaces=[body.marketplace], aspect="1:1",
                              backdrop="white", shadow="soft", fill=0.85))
    shots = []
    for scene_id, shot in zip(LISTING_SCENES[group] + [LISTING_SCENES[group][0]], ("studio", "lifestyle",
                                                                                     "close_up")):
        shots.append(photos(db, cur, NS(product_ids=[body.product_id], mode="exact", scene_id=scene_id,
                                        scene_text=None, shot=shot, aspect=rc.MARKETPLACES[body.marketplace]["aspect"],
                                        marketplaces=[], style_id=None, backdrop="white", spot=None,
                                        match_light=True, shadow="soft", props=[], takes=1, seed=None)))
    return {"packshots": pk["items"], "items": [i for s in shots for i in s["items"]],
            "jobs": [j for s in shots for j in s["jobs"]]}
