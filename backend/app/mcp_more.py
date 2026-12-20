"""More MCP tools: the studios that came after the first set (Product Shoot's other tabs, image-to-image,
maps, uploads, models, Library zips, brand kits). Same rules as app.mcp_server: each tool calls the route
function it mirrors, so checks, rights and queueing stay in one place. Imported at the end of mcp_server.
"""
import base64
import binascii
from typing import Annotated, Literal

from fastapi.concurrency import run_in_threadpool
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import library as lib
from app.limits import PROMPT_MAX
from app.mcp_server import TOOL_FEATURE, _item, _job, _origin, _shoot_product, acting, tool
from app.models import Job, MediaItem
from app.schemas import ImageControlIn, Img2ImgIn, JobOut, MediaItemOut

NEXT = "wait_for_job with each job_id; the finished job carries a download_url"
UPLOAD_MAX_BYTES = 25 * 1024**2


def _shape(db: Session, v):
    """Route answers made readable: Library items and jobs in the same shape as every other tool."""
    if isinstance(v, MediaItemOut):
        return _item(v)
    if isinstance(v, MediaItem):
        return _item(lib.items_out(db, [v])[0])
    if isinstance(v, (Job, JobOut)):
        return _job(v)
    if isinstance(v, BaseModel):
        # field by field, so the items and jobs inside keep their shape
        return {k: _shape(db, getattr(v, k)) for k in type(v).model_fields}
    if isinstance(v, dict):
        return {k: _shape(db, x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_shape(db, x) for x in v]
    return v


def _out(db: Session, v, **extra) -> dict:
    data = _shape(db, v)
    if not isinstance(data, dict):
        data = {"items": data}
    if data.get("jobs"):
        data["next"] = NEXT
    return {**data, **extra}


def _pid(db, cur, ref: str | None) -> str | None:
    if not ref:
        return None
    pid, waiting = _shoot_product(db, cur, ref)
    if waiting:
        raise ToolError(f"The product is still being cut out (job {waiting['job_id']}). Wait for it, then call "
                        f"again with product {waiting['product_id']}")
    return pid


# ---------------------------------------------------------------- uploads and models

@tool("generate", title="Upload a file")
async def upload_media(
    ctx: Context,
    filename: Annotated[str, Field(min_length=1, max_length=200, description="With its extension, e.g. shoe.jpg")],
    data_base64: Annotated[str, Field(min_length=4, description="The file's bytes, base64 encoded (up to 25 MB)")],
    title: Annotated[str | None, Field(max_length=300)] = None,
) -> dict:
    """Put a picture, video or audio file into the Library, so the other tools can use its media_id."""
    from app import uploads
    from app.catalogue import importer

    try:
        data = base64.b64decode(data_base64, validate=False)
    except (binascii.Error, ValueError):
        raise ToolError("data_base64 isn't valid base64") from None
    if len(data) > UPLOAD_MAX_BYTES:
        raise ToolError("Over 25 MB: upload it in the studio or with POST /api/media/upload instead")
    with acting(ctx, "generate") as (db, cur):
        folder, rel = lib.media_dir(cur.workspace_id)
        got = uploads.from_bytes(data, filename, folder, title=title)
        try:
            item, _ = await run_in_threadpool(importer.store, db, cur.workspace_id, cur.id, got, folder, rel)
        except BaseException:
            got.path.unlink(missing_ok=True)
            raise
        return _item(lib.item_out(db, item))


@tool("read", title="List models")
def list_models(
    ctx: Context,
    type: Annotated[Literal["image", "edit", "video", "upscale", "audio", "model3d"] | None, Field()] = None,
) -> dict:
    """The models this account can use, with their speeds. negative: whether a negative prompt does anything
    on it (the fast turbo / Lightning speeds skip it)."""
    from app import models_catalog as mc
    from app import rights
    from app.config import get_settings

    with acting(ctx, "read") as (db, cur):
        rows = mc.catalog(type, None, driver=get_settings().gen_driver)
        r = rights.effective(db, cur.user)
        out = []
        for m in rows:
            if not (r.admin or m.get("auto") or r.model_ok(m["id"])):
                continue
            row = {k: m[k] for k in ("id", "type", "label", "description", "default", "est_seconds", "negative",
                                     "max_refs", "best_for") if m.get(k) is not None}
            if m.get("speeds"):
                row["speeds"] = [{k: s[k] for k in ("id", "label", "steps", "negative") if k in s} for s in m["speeds"]]
            out.append(row)
        return {"models": out}


# ---------------------------------------------------------------- images

ASPECT_SRC = Literal["source", "1:1", "16:9", "9:16", "4:3", "3:4", "2:3", "3:2"]
MagicMode = Literal["off", "auto", "on"]


@tool("generate", title="Image to image")
def image_to_image(
    ctx: Context,
    source_id: Annotated[str, Field(description="The picture to start from: media_id or generation_id")],
    prompt: Annotated[str, Field(max_length=PROMPT_MAX, description="The picture you want; may be empty with a "
                                                                    "style")] = "",
    style: Annotated[str | None, Field(max_length=40, description="A style id, e.g. anime, watercolor")] = None,
    strength: Annotated[float, Field(ge=0.1, le=0.9, description="Low keeps the layout, high keeps little more "
                                                                 "than the colours")] = 0.45,
    model: Annotated[str | None, Field(max_length=60)] = None,
    aspect: Annotated[ASPECT_SRC, Field()] = "source",
    count: Annotated[int, Field(ge=1, le=4)] = 1,
    negative: Annotated[str | None, Field(max_length=PROMPT_MAX)] = None,
    seed: Annotated[int | None, Field(ge=0, le=2**31 - 1)] = None,
    magic_prompt: Annotated[MagicMode | None, Field(description="off: use the prompt exactly as written")] = None,
) -> dict:
    """Restyle or vary a picture: a new image that keeps as much of the source as strength says."""
    from app.api import library

    with acting(ctx, "generate") as (db, cur):
        out = library.img2img(Img2ImgIn(source_id=source_id, prompt=prompt, style=style, strength=strength,
                                        model=model, aspect=aspect, count=count, negative=negative, seed=seed,
                                        magic_prompt=magic_prompt), db=db, cur=cur)
        return _out(db, out)


@tool("generate", title="Image from a pose, depth or sketch")
def image_from_map(
    ctx: Context,
    source_id: Annotated[str, Field(description="A photo, or a ready map / sketch (then use_as_is)")],
    control: Annotated[Literal["depth", "canny", "pose", "hed", "scribble"], Field()],
    prompt: Annotated[str, Field(min_length=1, max_length=PROMPT_MAX)],
    use_as_is: Annotated[bool, Field(description="The picture already is the map or sketch")] = False,
    strength: Annotated[float, Field(ge=0.65, le=1.0)] = 0.8,
    aspect: Annotated[ASPECT_SRC, Field()] = "source",
    count: Annotated[int, Field(ge=1, le=4)] = 1,
    negative: Annotated[str | None, Field(max_length=PROMPT_MAX)] = None,
    seed: Annotated[int | None, Field(ge=0, le=2**31 - 1)] = None,
) -> dict:
    """A new picture that follows the pose, depth, edges or sketch of another one."""
    from app.api import library

    with acting(ctx, "generate") as (db, cur):
        out = library.image_control(ImageControlIn(source_id=source_id, control=control, use_as_is=use_as_is,
                                                   prompt=prompt, strength=strength, aspect=aspect, count=count,
                                                   negative=negative, seed=seed), db=db, cur=cur)
        return _out(db, out)


# ---------------------------------------------------------------- Library

@tool("read", title="Zip Library items")
def download_zip(
    ctx: Context,
    ids: Annotated[list[str] | None, Field(max_length=20000, description="media_ids to zip; empty: everything that "
                                                                         "matches kind / folder_id")] = None,
    kind: Annotated[Literal["image", "video", "audio", "model"] | None, Field()] = None,
    folder_id: Annotated[str | None, Field()] = None,
) -> dict:
    """One zip of finished Library items, however many. Returns a job; when it's done its result has the
    download link (wait_for_job)."""
    from app.api import organise
    from app.schemas import BatchIn

    with acting(ctx, "read") as (db, cur):
        if ids:
            out = organise.media_batch(BatchIn(action="download", refs=ids), db=db, cur=cur)
        else:
            out = organise.download_view(kind=kind, origin=None, q=None, tag=None, include=None, folder_id=folder_id,
                                         favourite=False, home=None, include_home=None, db=db, cur=cur)
        data = _out(db, out)
        data["next"] = "wait_for_job with the job_id; when done, get_job gives the zip's download_url"
        return data


@tool("read", title="List brand kits")
def list_brand_kits(ctx: Context) -> dict:
    """Brand kits (name, colours, logo) to pass as brand_kit_id or kit_id."""
    from app.api import brands

    with acting(ctx, "read") as (db, cur):
        return {"kits": [{"kit_id": k.id, "name": k.name, "default": k.is_default, "tagline": k.tagline,
                 "palette": [p.get("hex") for p in (k.palette or []) if isinstance(p, dict)],
                 "logo_id": ((k.logos or {}).get("primary") or {}).get("media_id")}
                for k in brands.list_kits(db=db, cur=cur)]}


# ---------------------------------------------------------------- Product Shoot

@tool("read", title="Product Shoot options")
def product_shoot_options(ctx: Context) -> dict:
    """Every id the Product Shoot tools take: scenes, shots, packaging, views, colours, rooms, marketplaces,
    and for a new product the logo feels, pack kinds and how the product shows."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "read") as (db, cur):
        return _shape(db, api_ps.options(db=db, cur=cur))


@tool("read", title="Product Shoot products")
def product_shoot_products(ctx: Context) -> dict:
    """Your products (cut out and ready to shoot), with their product_id."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "read") as (db, cur):
        return {"products": _shape(db, api_ps.products(db=db, cur=cur))}


@tool("generate", title="New product from words")
def product_shoot_new_product(
    ctx: Context,
    what: Annotated[str, Field(min_length=1, max_length=200, description="e.g. golden jaggery cubes")],
    look: Annotated[str | None, Field(max_length=200, description="Anything about how it should look")] = None,
    count: Annotated[int, Field(ge=1, le=4)] = 4,
    seed: Annotated[int | None, Field(ge=0, le=2**31 - 1)] = None,
) -> dict:
    """Pictures of a product that doesn't exist yet, on white, to choose from. Pass the one you like to
    product_shoot_photos (or any tool's product) to make it a product."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        return _out(db, api_ps.new_product(api_ps.NewProductIn(what=what, look=look, count=count, seed=seed),
                                           db=db, cur=cur))


@tool("generate", title="Brand logos")
def product_shoot_logos(
    ctx: Context,
    name: Annotated[str, Field(min_length=1, max_length=40, description="The brand name, spelt as it must appear")],
    what: Annotated[str | None, Field(max_length=60, description="What the brand sells")] = None,
    tagline: Annotated[str | None, Field(max_length=60)] = None,
    feel: Annotated[str, Field(max_length=20, description="natural, desi, premium, modern or playful")] = "natural",
    palette: Annotated[list[str], Field(max_length=3, description="Up to three #hex colours: main, accent, "
                                                                  "light")] = [],  # noqa: B006
    designed: Annotated[bool, Field(description="Also make artistic logos on the image model (slower)")] = True,
) -> dict:
    """Logos for a brand name: three exact-spelling logos at once (seal, wordmark, badge), and optionally
    designed ones as jobs. Save the chosen one with product_shoot_save_brand."""
    from app.api import product_shoot as api_ps

    body = api_ps.LogoIn(name=name, what=what, tagline=tagline, feel=feel, palette=palette)
    with acting(ctx, "generate") as (db, cur):
        out = {"exact": api_ps.exact_logos(body, db=db, cur=cur)}
        if designed:
            out.update(api_ps.designed_logos(body, db=db, cur=cur))
        return _out(db, out)


@tool("generate", title="Save a logo as a brand kit")
def product_shoot_save_brand(
    ctx: Context,
    logo_id: Annotated[str, Field(description="The chosen logo's media_id")],
    name: Annotated[str, Field(min_length=1, max_length=40)],
    tagline: Annotated[str | None, Field(max_length=60)] = None,
    feel: Annotated[str, Field(max_length=20)] = "natural",
    palette: Annotated[list[str], Field(max_length=3)] = [],  # noqa: B006
    kit_id: Annotated[str | None, Field(description="Put it into this kit instead of a new one")] = None,
) -> dict:
    """The logo becomes a brand kit (its white background removed), usable for packs, ads and print."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        return _shape(db, api_ps.save_brand(api_ps.BrandSaveIn(logo_id=logo_id, name=name, tagline=tagline, feel=feel,
                                                               palette=palette, kit_id=kit_id), db=db, cur=cur))


@tool("generate", title="Product packaging")
def product_shoot_packs(
    ctx: Context,
    kit_id: Annotated[str, Field(description="The brand kit whose logo goes on the pack")],
    kinds: Annotated[list[str], Field(min_length=1, max_length=7, description="stand_pouch, window_pouch, kraft_pouch, "
                                                                              "tuck_box, gift_box, jar, tin")],
    product: Annotated[str | None, Field(description="A picture of the product to show with the pack")] = None,
    what: Annotated[str | None, Field(max_length=50, description="Printed under the logo")] = None,
    weight: Annotated[str | None, Field(max_length=20)] = None,
    line: Annotated[str | None, Field(max_length=50, description="One more printed line")] = None,
    show: Annotated[Literal["beside", "spilling", "pack_only"], Field()] = "beside",
    aspect: Annotated[Literal["1:1", "4:3", "3:4"], Field()] = "1:1",
    takes: Annotated[int, Field(ge=1, le=2)] = 1,
) -> dict:
    """Pouches, boxes, jars and tins with the brand's logo and only the words given. The brand name is read
    back off each pack and redrawn once if it's misspelt."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        return _out(db, api_ps.packs(api_ps.PacksIn(kit_id=kit_id, product_id=product, what=what, weight=weight,
                                                     line=line, kinds=kinds, show=show, aspect=aspect, takes=takes),
                                     db=db, cur=cur))


@tool("generate", title="AI fashion model")
def product_shoot_model(
    ctx: Context,
    gender: Annotated[str, Field(max_length=20)] = "woman",
    age: Annotated[str, Field(max_length=20)] = "20s",
    look: Annotated[str, Field(max_length=30)] = "south_asian",
    body: Annotated[str, Field(max_length=20)] = "average",
    hair: Annotated[str, Field(max_length=30)] = "long_dark",
    pose: Annotated[str, Field(max_length=20)] = "standing",
    count: Annotated[int, Field(ge=1, le=4)] = 2,
) -> dict:
    """A made-up person to dress with try_on. Ids for each field are in product_shoot_options."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        return _out(db, api_ps.make_model(api_ps.PersonIn(gender=gender, age=age, look=look, body=body, hair=hair,
                                                          pose=pose, count=count), db=db, cur=cur))


@tool("generate", title="Product views and colours")
def product_shoot_variants(
    ctx: Context,
    image_id: Annotated[str, Field(description="A finished product picture")],
    views: Annotated[list[str], Field(max_length=4, description="Other angles, e.g. back, side, top")] = [],  # noqa: B006
    colours: Annotated[list[str], Field(max_length=6, description="Other colourways, e.g. navy, #c0392b")] = [],  # noqa: B006
) -> dict:
    """The same product from other angles, or in other colours. Give views, colours or both."""
    from app.api import product_shoot as api_ps

    if not views and not colours:
        raise ToolError("Give views, colours or both")
    with acting(ctx, "generate") as (db, cur):
        out: dict = {"items": [], "jobs": []}
        for part in ([api_ps.views(api_ps.ViewsIn(image_id=image_id, views=views), db=db, cur=cur)] if views else []) + \
                ([api_ps.colours(api_ps.ColoursIn(image_id=image_id, colours=colours), db=db, cur=cur)] if colours else []):
            out["items"] += part.get("items", [])
            out["jobs"] += part.get("jobs", [])
        return _out(db, out)


@tool("generate", title="Product in a room")
def product_shoot_room(
    ctx: Context,
    room_id: Annotated[str, Field(description="A photo of the room: media_id")],
    product: Annotated[str, Field(description="The product: a photo or product_id")],
    where: Annotated[str | None, Field(max_length=200, description="e.g. on the side table by the window")] = None,
    size_cm: Annotated[int | None, Field(ge=1, le=1000, description="The product's real width, for scale")] = None,
    takes: Annotated[int, Field(ge=1, le=4)] = 2,
) -> dict:
    """Place furniture or decor into a photo of a real room, at its real size."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        pid = _pid(db, cur, product)
        return _out(db, api_ps.room(api_ps.RoomIn(room_id=room_id, product_id=pid, where=where, size_cm=size_cm,
                                                  takes=takes), db=db, cur=cur))


@tool("generate", title="Packaging mock-ups from a flat design")
def product_shoot_mockups(
    ctx: Context,
    design_id: Annotated[str, Field(description="A flat label or box design: media_id")],
    kinds: Annotated[list[str], Field(min_length=1, max_length=8, description="Packaging ids from "
                                                                              "product_shoot_options")],
    scene: Annotated[str | None, Field(max_length=40)] = None,
    aspect: Annotated[Literal["1:1", "16:9", "9:16", "4:3", "3:4"], Field()] = "1:1",
) -> dict:
    """Your own artwork wrapped onto boxes, bottles, bags and more."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        return _out(db, api_ps.packaging(api_ps.PackagingIn(design_id=design_id, kinds=kinds, scene_id=scene,
                                                            aspect=aspect), db=db, cur=cur))


@tool("generate", title="Marketplace listing set")
def product_shoot_listing_set(
    ctx: Context,
    product: Annotated[str, Field(description="The product: a photo or product_id")],
    group: Annotated[str, Field(max_length=20, description="The product group, e.g. home, fashion, food")] = "home",
    marketplace: Annotated[str, Field(max_length=20, description="daraz, amazon, shopify...")] = "daraz",
) -> dict:
    """A full listing: the marketplace's packshots plus the lifestyle and detail pictures it expects."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        pid = _pid(db, cur, product)
        return _out(db, api_ps.listing_set(api_ps.ListingIn(product_id=pid, group=group, marketplace=marketplace),
                                           db=db, cur=cur))


class CallNote(BaseModel):
    text: str = Field(min_length=1, max_length=60)
    x: float = Field(ge=0, le=1, description="0 left .. 1 right, where the line points")
    y: float = Field(ge=0, le=1, description="0 top .. 1 bottom")


@tool("generate", title="Feature call-outs")
def product_shoot_callouts(
    ctx: Context,
    image_id: Annotated[str, Field(description="A finished product picture")],
    notes: Annotated[list[CallNote], Field(min_length=1, max_length=6)],
    language: Annotated[str | None, Field(max_length=10, description="e.g. en, ur")] = None,
    theme: Annotated[Literal["light", "dark"], Field()] = "light",
) -> dict:
    """Labelled lines pointing at the product's features, drawn on the picture (no AI lettering)."""
    from app.api import product_shoot as api_ps

    with acting(ctx, "generate") as (db, cur):
        body = api_ps.CalloutsIn(image_id=image_id, notes=[api_ps.Note(**n.model_dump()) for n in notes],
                                 language=language, theme=theme)
        return _item(api_ps.callouts(body, db=db, cur=cur))



# ---------------------------------------------------------------- dubbing

@tool("generate", title="Dub a video")
def dub_video(
    ctx: Context,
    video_id: Annotated[str, Field(description="A finished video: media_id or generation_id")],
    targets: Annotated[list[str], Field(min_length=1, max_length=8, description="Languages to dub into, e.g. "
                                                                               "ur, en, ar, hi")],
    source_language: Annotated[str | None, Field(max_length=12, description="Empty or auto: detected")] = None,
    speakers: Annotated[int | None, Field(ge=1, le=12, description="Empty: counted automatically")] = None,
    keep_background: Annotated[bool, Field(description="Keep the music and sound under the new voices")] = True,
    title: Annotated[str | None, Field(max_length=200)] = None,
) -> dict:
    """Start dubbing a video into other languages. It runs in steps (listen, translate, voices, mix) and
    stops for review after some; call get_dub to see where it is and continue_dub to go on."""
    from app.api import dub as api_dub
    from app.dub.schemas import DubIn, DubSettingsIn

    with acting(ctx, "generate") as (db, cur):
        out = api_dub.create_dub(DubIn(video_id=video_id, targets=targets, source_language=source_language,
                                       speakers=speakers or "auto", title=title,
                                       settings=DubSettingsIn(keep_background=keep_background)), db=db, cur=cur)
        return _dub(db, out)


def _dub(db, out: dict) -> dict:
    keep = ("id", "title", "source_language", "targets", "stage", "stages", "duration_s", "segment_count",
            "speaker_count")
    data = {("dub_id" if k == "id" else k): out.get(k) for k in keep}
    data["languages_done"] = sorted(out.get("tracks") or {})
    if out.get("job"):
        data["job"] = _job(out["job"])
    review = [k for k, v in (out.get("stages") or {}).items() if isinstance(v, dict) and v.get("status") == "review"]
    data["next"] = ("continue_dub to accept the reviewed step and run the next" if review else
                    "wait_for_job with job.job_id, then get_dub" if data.get("job") and data["job"]["status"]
                    in ("queued", "running") else
                    "export_dub once every language is done" if data["languages_done"] else "get_dub")
    return data


@tool("read", title="Dub status")
def get_dub(ctx: Context, dub_id: Annotated[str, Field()]) -> dict:
    """Where a dub is: each step's status, and which languages are finished."""
    from app.api import dub as api_dub

    with acting(ctx, "read") as (db, cur):
        return _dub(db, api_dub.pj.dub_out(db, api_dub._owned(db, cur, dub_id), light=True))


@tool("generate", title="Continue a dub")
def continue_dub(ctx: Context, dub_id: Annotated[str, Field()]) -> dict:
    """Accept the step waiting for review and run the next one."""
    from app.api import dub as api_dub

    with acting(ctx, "generate") as (db, cur):
        return _dub(db, api_dub.continue_dub(dub_id, db=db, cur=cur))


@tool("generate", title="Export a dub")
def export_dub(
    ctx: Context,
    dub_id: Annotated[str, Field()],
    langs: Annotated[list[str], Field(min_length=1, max_length=8)],
    default_lang: Annotated[str, Field(max_length=12)],
    subtitles: Annotated[Literal["none", "srt", "burn"], Field()] = "none",
    include_original: Annotated[bool, Field()] = True,
) -> dict:
    """One video with the dubbed languages as audio tracks (and subtitles if asked), as a new version of the
    source video in the Library."""
    from app.api import dub as api_dub
    from app.dub.schemas import DubExportIn

    with acting(ctx, "generate") as (db, cur):
        out = api_dub.export(dub_id, DubExportIn(langs=langs, default_lang=default_lang, subtitles=subtitles,
                                                 include_original=include_original), db=db, cur=cur)
        return _out(db, out)


# ---------------------------------------------------------------- remix

@tool("generate", title="Remix recipes")
def list_remix_recipes(ctx: Context) -> dict:
    """What a song can be remixed into (new beat, new voice, key and tempo, mashup, effects...), and which
    are available right now."""
    from app.api import remix as api_remix

    with acting(ctx, "generate") as (db, cur):
        return api_remix.recipes(db=db, cur=cur)


@tool("generate", title="Remix a song")
def remix_song(
    ctx: Context,
    sources: Annotated[list[str], Field(min_length=1, max_length=3, description="Songs: media_id (a mashup takes "
                                                                               "two or three)")],
    recipes: Annotated[list[dict], Field(max_length=8, description='Steps, e.g. [{"recipe": "new_beat", '
                                                                   '"options": {"style": "lofi"}}]. Ids from '
                                                                   'list_remix_recipes')] = [],  # noqa: B006
    auto: Annotated[bool, Field(description="Let the studio pick a good set of versions")] = False,
) -> dict:
    """New versions of a song. Each recipe makes one version, a new Library item."""
    from app.api import remix as api_remix

    if not recipes and not auto:
        raise ToolError("Give recipes, or auto=true")
    with acting(ctx, "generate") as (db, cur):
        body = api_remix.RemixIn(sources=sources, auto=auto,
                                 recipes=[api_remix.RemixStep.model_validate(r) for r in recipes])
        return _out(db, api_remix.make(body, db=db, cur=cur))


# ---------------------------------------------------------------- story books

@tool("generate", title="Narrate a story book")
def narrate_story(
    ctx: Context,
    story: Annotated[dict, Field(description='{"language": "en", "cast": {"narrator": {"design": {"description": '
                                             '"warm gentle storyteller, female, 40s"}}, "Pip": {"preset": "..."}}, '
                                             '"pages": [{"key": "p1", "lines": [{"speaker": "narrator", "text": '
                                             '"..."}]}], "music": {"prompt": "soft lullaby"}}')],
) -> dict:
    """Every line spoken in its character's voice, one MP3 per page and the whole book, with music under it
    if asked. When the job is done, get_story_files gives the links; make_story_video turns it into a
    read-along video."""
    from app.api import stories as api_st

    with acting(ctx, "generate") as (db, cur):
        out = api_st.story_audio(api_st.StoryAudioIn.model_validate(story), db=db, cur=cur)
        return {**_job(out["job"]), "next": "wait_for_job with job_id, then get_story_files"}


@tool("generate", title="Story read-along video")
def make_story_video(
    ctx: Context,
    audio_job: Annotated[str, Field(description="The finished narrate_story job_id")],
    pages: Annotated[list[dict], Field(min_length=1, max_length=200, description='One picture per page: '
                                                                                 '[{"key": "p1", "media_id": "..."}]')],
    aspect: Annotated[Literal["16:9", "9:16"], Field()] = "16:9",
    title: Annotated[str | None, Field(max_length=200, description="A title card at the start")] = None,
    captions: Annotated[bool, Field()] = True,
) -> dict:
    """Each page's picture (or clip) for as long as its narration, with captions."""
    from app.api import stories as api_st

    with acting(ctx, "generate") as (db, cur):
        body = api_st.StoryVideoIn(audio_job=audio_job, aspect=aspect, captions=captions,
                                   pages=[api_st.StoryPicture.model_validate(p) for p in pages],
                                   title_card=api_st.TitleCard(title=title) if title else None)
        out = api_st.story_video(body, db=db, cur=cur)
        return {**_job(out["job"]), "next": "wait_for_job with job_id, then get_story_files"}


@tool("read", title="Story files")
def get_story_files(ctx: Context, job_id: Annotated[str, Field()]) -> dict:
    """Download links (ten minutes) for a finished story narration or video: page MP3s, the full book, the
    video and its subtitles. Files are kept for 7 days."""
    from app import file_links, stories

    with acting(ctx, "read") as (db, cur):
        job = db.get(Job, job_id)
        if job is None or job.workspace_id != cur.workspace_id or job.type not in (stories.AUDIO_JOB,
                                                                                   stories.VIDEO_JOB):
            raise ToolError("No story job with that id")
        if job.status != "done":
            return {**_job(job), "next": "wait_for_job with job_id"}
        origin = _origin(ctx)
        return {"job_id": job.id, "files": {n: file_links.story_url(job.id, job.workspace_id, n, origin)
                                            for n in sorted(stories.file_names(job.result))}}


TOOL_FEATURE.update({"image_to_image": "image", "image_from_map": "image", "dub_video": "dub", "get_dub": "dub",
                     "continue_dub": "dub", "export_dub": "dub", "list_remix_recipes": "audio",
                     "remix_song": "audio", "narrate_story": "stories", "make_story_video": "stories",
                     "get_story_files": "stories"})
