"""Product Shoot (M25, contract v44): product photos, short product videos and products on a model.

Its own Images page, apart from Ad Studio. The work itself is in app.product_shoot.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import library as lib
from app.config import get_settings
from app.db import get_db
from app.models import ProductLook, new_id
from app.product_shoot import branding as bp
from app.product_shoot import compose
from app.product_shoot import recipes as rc
from app.product_shoot import service as ps
from app.schemas import MediaItemOut
from app.security import CurrentUser, get_current_user, require_editor

router = APIRouter(prefix="/product-shoot", tags=["product shoot"])

Id = Field(min_length=1, max_length=60)


class ProductIn(BaseModel):
    source_id: str = Id
    title: str | None = Field(None, max_length=120)


class Spot(BaseModel):
    x: float = Field(0.5, ge=0, le=1)
    y: float = Field(0.5, ge=0, le=1)
    scale: float = Field(0.6, ge=0.1, le=0.95)


class PhotosIn(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=10)
    mode: Literal["exact", "free"] = "exact"
    scene_id: str | None = Field(None, max_length=40)
    scene_text: str | None = Field(None, max_length=600)
    shot: str | None = Field(None, max_length=20)
    aspect: Literal["1:1", "4:5", "3:4", "9:16", "16:9"] = "1:1"
    marketplaces: list[str] = Field(default_factory=list, max_length=7)
    style_id: str | None = Field(None, max_length=60, description="A picture whose look to match")
    backdrop: str | None = Field(None, max_length=20)
    spot: Spot | None = None
    match_light: bool = True
    shadow: str = Field("soft", max_length=20)
    props: list[str] = Field(default_factory=list, max_length=4)
    takes: int = Field(2, ge=1, le=4)
    seed: int | None = None


class PackshotIn(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=20)
    marketplaces: list[str] = Field(default_factory=list, max_length=7)
    aspect: Literal["1:1", "4:5", "3:4", "9:16", "16:9"] = "1:1"
    backdrop: str | None = Field("white", max_length=20)
    shadow: str = Field("soft", max_length=20)
    fill: float = Field(0.85, ge=0.4, le=0.95)


class VideoIn(BaseModel):
    image_id: str = Id
    camera: str = Field("push_in", max_length=20)
    scene_motion: str | None = Field(None, max_length=20)
    note: str | None = Field(None, max_length=300)
    duration_s: int = 5
    aspect: Literal["9:16", "1:1", "16:9"] = "9:16"
    seed: int | None = None


class PersonIn(BaseModel):
    gender: str = "woman"
    age: str = "20s"
    look: str = "south_asian"
    body: str = "average"
    hair: str = "long_dark"
    pose: str = "standing"
    name: str | None = Field(None, max_length=60)
    count: int = Field(2, ge=1, le=4)
    seed: int | None = None


class OnModelIn(BaseModel):
    person_ids: list[str] = Field(min_length=1, max_length=4, description="AI models from this page, or photos")
    product_ids: list[str] = Field(min_length=1, max_length=2)
    category: str = Field(max_length=20)
    consent: bool = False
    where: str | None = Field(None, max_length=200, description="keep, studio, or a setting in words")
    note: str | None = Field(None, max_length=300)
    takes: int = Field(1, ge=1, le=4)
    seed: int | None = None


class ViewsIn(BaseModel):
    image_id: str = Id
    views: list[str] = Field(min_length=1, max_length=4)
    pose: str | None = Field(None, max_length=20)


class ColoursIn(BaseModel):
    image_id: str = Id
    colours: list[str] = Field(min_length=1, max_length=6)


class RoomIn(BaseModel):
    room_id: str = Id
    product_id: str = Id
    where: str | None = Field(None, max_length=200)
    size_cm: int | None = Field(None, ge=1, le=1000)
    takes: int = Field(2, ge=1, le=4)
    seed: int | None = None


class PackagingIn(BaseModel):
    design_id: str = Id
    kinds: list[str] = Field(min_length=1, max_length=8)
    scene_id: str | None = Field(None, max_length=40)
    aspect: Literal["1:1", "16:9", "9:16", "4:3", "3:4"] = "1:1"


class NewProductIn(BaseModel):
    what: str = Field(min_length=1, max_length=200, description="What the product is, e.g. golden jaggery cubes")
    look: str | None = Field(None, max_length=200, description="Anything about how it should look")
    count: int = Field(4, ge=1, le=4)
    seed: int | None = None


class LogoIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    what: str | None = Field(None, max_length=60, description="What the brand sells; goes round the seal")
    tagline: str | None = Field(None, max_length=60)
    feel: str = Field("natural", max_length=20)
    palette: list[str] = Field(default_factory=list, max_length=3)
    count: int = Field(3, ge=1, le=4)
    seed: int | None = None


class BrandSaveIn(BaseModel):
    logo_id: str = Id
    name: str = Field(min_length=1, max_length=40)
    tagline: str | None = Field(None, max_length=60)
    feel: str = Field("natural", max_length=20)
    palette: list[str] = Field(default_factory=list, max_length=3)
    kit_id: str | None = Field(None, max_length=60, description="Put the logo into this kit instead of a new one")


class PacksIn(BaseModel):
    kit_id: str = Id
    product_id: str | None = Field(None, max_length=60, description="A picture of the product to show with the pack")
    what: str | None = Field(None, max_length=50, description="What it is, printed under the logo")
    weight: str | None = Field(None, max_length=20)
    line: str | None = Field(None, max_length=50)
    kinds: list[str] = Field(min_length=1, max_length=7)
    show: Literal["beside", "spilling", "pack_only"] = "beside"
    aspect: Literal["1:1", "4:3", "3:4"] = "1:1"
    takes: int = Field(1, ge=1, le=2)
    seed: int | None = None


class ListingIn(BaseModel):
    product_id: str = Id
    group: str = Field("home", max_length=20)
    marketplace: str = Field("daraz", max_length=20)


class Note(BaseModel):
    text: str = Field(min_length=1, max_length=60)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class CalloutsIn(BaseModel):
    image_id: str = Id
    notes: list[Note] = Field(min_length=1, max_length=6)
    language: str | None = Field(None, max_length=10)
    theme: Literal["light", "dark"] = "light"


class LookIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    recipe: dict
    from_media_id: str | None = Field(None, max_length=60)


def _batch(out: dict) -> dict:
    return {"items": out.get("items", []), "jobs": out.get("jobs", [])}


# ---------------------------------------------------------------- options and products

@router.get("/options")
def options(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    folder = ps.results_folder(db, cur.workspace_id)
    db.commit()
    return {**rc.options(), "packaging": list(ps.PACKAGING), "takes": {"min": 1, "max": 4}, "folder_id": folder,
            "new_product": bp.options()}


@router.get("/products")
def products(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return ps.list_products(db, cur.workspace_id)


@router.post("/products", status_code=201)
def add_product(body: ProductIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    out = ps.add_product(db, cur.workspace_id, cur.id, body.source_id, body.title)
    db.commit()
    return out


@router.get("/products/{product_id}")
def product(product_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return ps.product_out(db, ps._product(db, cur.workspace_id, product_id))


@router.delete("/products/{product_id}", status_code=204)
def remove_product(product_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    ps.delete_product(db, cur.workspace_id, product_id)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- photos, packshots, videos

@router.post("/photos", status_code=202)
def photos(body: PhotosIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    if body.shadow not in rc.SHADOWS:
        raise HTTPException(422, f"Unknown shadow '{body.shadow}'")
    return _batch(ps.photos(db, cur, body))


@router.post("/packshot", status_code=201)
def packshot(body: PackshotIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    if body.shadow not in rc.SHADOWS:
        raise HTTPException(422, f"Unknown shadow '{body.shadow}'")
    out = ps.packshot(db, cur, body)
    db.commit()
    return {"items": lib.items_out(db, out["items"])}


@router.post("/videos", status_code=202)
def videos(body: VideoIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return ps.video(db, cur, body)["item"]


@router.get("/suggest-motion/{image_id}")
def suggest_motion(image_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return ps.suggest_motion(db, cur.workspace_id, image_id)


# ---------------------------------------------------------------- on a model

@router.get("/models", response_model=list[MediaItemOut])
def models(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return ps.list_models(db, cur.workspace_id)


@router.post("/models", status_code=202)
def make_model(body: PersonIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.make_model(db, cur, body))


@router.post("/on-model", status_code=202)
def on_model(body: OnModelIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.on_model(db, cur, body))


@router.post("/views", status_code=202)
def views(body: ViewsIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.views(db, cur, body))


@router.post("/colours", status_code=202)
def colours(body: ColoursIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.recolour(db, cur, body))


# ---------------------------------------------------------------- more: rooms, packaging, listing set, call-outs

@router.post("/room", status_code=202)
def room(body: RoomIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.in_room(db, cur, body))


@router.post("/packaging", status_code=202)
def packaging(body: PackagingIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(ps.packaging(db, cur, body))


# ---------------------------------------------------------------- new product: from words, logo, packs

@router.get("/new", response_model=list[MediaItemOut])
def new_drafts(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return bp.drafts(db, cur.workspace_id)


@router.post("/new", status_code=202)
def new_product(body: NewProductIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(bp.make_products(db, cur, body))


@router.get("/logos", response_model=list[MediaItemOut])
def logos(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return bp.logos(db, cur.workspace_id)


@router.post("/logos/exact", status_code=201, response_model=list[MediaItemOut])
def exact_logos(body: LogoIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    out = bp.exact_logos(db, cur, body)
    db.commit()
    return out


@router.post("/logos/designed", status_code=202)
def designed_logos(body: LogoIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(bp.designed_logos(db, cur, body))


@router.post("/brand", status_code=201)
def save_brand(body: BrandSaveIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    out = bp.save_brand(db, cur, body)
    db.commit()
    return out


@router.get("/packs", response_model=list[MediaItemOut])
def kit_packs(kit_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return bp.kit_packs(db, cur.workspace_id, kit_id)


@router.post("/packs", status_code=202)
def packs(body: PacksIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    return _batch(bp.packs(db, cur, body))


@router.post("/listing-set", status_code=202)
def listing_set(body: ListingIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    if body.marketplace not in rc.MARKETPLACES:
        raise HTTPException(422, f"Unknown marketplace '{body.marketplace}'")
    out = ps.listing_set(db, cur, body)
    db.commit()
    return {"packshots": lib.items_out(db, out["packshots"]), "items": out["items"], "jobs": out["jobs"]}


@router.post("/callouts", status_code=201, response_model=MediaItemOut)
def callouts(body: CalloutsIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    _, g = ps._gen_of(db, cur.workspace_id, body.image_id)
    img = Image.open(get_settings().data_dir / g.file_path)
    out = compose.callouts(img, [n.model_dump() for n in body.notes], body.language, body.theme)
    item = ps.store_picture(db, cur.workspace_id, cur.id, out, "Product Shoot · call-outs", home=None,
                            folder_id=ps.results_folder(db, cur.workspace_id), fmt="jpg",
                            params={"product_shoot": {**((g.params or {}).get("product_shoot") or {}),
                                                      "tab": "callouts", "from_id": g.id}})
    db.commit()
    return lib.items_out(db, [item])[0]


# ---------------------------------------------------------------- saved looks

def _look_out(row: ProductLook) -> dict:
    return {"id": row.id, "name": row.name, "recipe": row.recipe, "preview_id": row.preview_generation_id,
            "created_at": row.created_at.isoformat() if row.created_at else None}


@router.get("/looks")
def looks(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(select(ProductLook).where(ProductLook.workspace_id == cur.workspace_id)
                      .order_by(ProductLook.created_at.desc())).all()
    return [_look_out(r) for r in rows]


LOOK_KEYS = {"mode", "scene_id", "scene_text", "shot", "aspect", "marketplaces", "backdrop", "spot", "match_light",
             "shadow", "props", "style_id"}


@router.post("/looks", status_code=201)
def save_look(body: LookIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    recipe = {k: v for k, v in body.recipe.items() if k in LOOK_KEYS}
    if recipe.get("scene_id") and recipe["scene_id"] not in rc.SCENES:
        raise HTTPException(422, "Unknown scene")
    preview = None
    if body.from_media_id:
        preview = ps._gen_of(db, cur.workspace_id, body.from_media_id)[1].id
    row = ProductLook(id=new_id(), workspace_id=cur.workspace_id, created_by=cur.id, name=body.name.strip(),
                      recipe=recipe, preview_generation_id=preview)
    db.add(row)
    db.commit()
    return _look_out(row)


@router.delete("/looks/{look_id}", status_code=204)
def delete_look(look_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    row = db.get(ProductLook, look_id)
    if row is None or row.workspace_id != cur.workspace_id:
        raise HTTPException(404, "Look not found")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
