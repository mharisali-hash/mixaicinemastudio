"""Comic records: settings, stage records, pages and panels, and the shape the API hands back.

Character references and panels are ordinary generations (target_type "comic_cast" / "comic_panel"). A finished page
is a Library picture in the Comics folder; lettering a page again replaces that picture's file. The PDFs sit in
workspaces/<ws>/comics/<comic id>/ and are made again when a page is newer than they are.
"""
import copy
import io
import uuid
import zipfile
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import library as lib
from app import models_catalog as mc
from app import thumbs
from app.comics import layouts as lo
from app.comics import pages as pg
from app.comics import script as sc
from app.config import get_settings
from app.models import Comic, Folder, Generation, Job, MediaItem, new_id
from app.services import gen_out, generation_file, job_out, media_url

JOB = "comic_book"
CAST, PANEL = "comic_cast", "comic_panel"
STAGES = (("story", "Story"), ("cast", "Characters"), ("panels", "Panels"), ("pages", "Pages"))
STAGE_KEYS = tuple(k for k, _ in STAGES)
LIVE = ("queued", "generating")
FINISHED = ("ready", "approved")
ATTEMPTS = 2
PAGES = (1, 4, 8, 12, 16, 24)
MAX_PAGES = 24
FOLDER = "Comics"
# a booklet needs a sheet folded once: four pages
BOOKLET_FROM = 3

STYLES = {
    "hero": ("Superhero", "modern superhero comic book art, bold inks, dramatic shadows, rich saturated colour"),
    "manga": ("Manga", "black and white manga art, crisp ink lines, screentone shading, expressive faces"),
    "clear": ("Clear line", "European clear-line comic art, even clean outlines, flat warm colours, detailed backgrounds"),
    "kids": ("Kids", "cheerful children's comic art, rounded friendly shapes, thick outlines, bright flat colours"),
    "water": ("Watercolour", "hand-painted watercolour comic art, fine ink outlines, soft washes, paper grain"),
    "noir": ("Noir", "noir comic art, stark black and white with deep shadows, one muted accent colour, heavy ink"),
    "retro": ("Retro newspaper", "1960s newspaper comic art, halftone dots, limited faded palette, bold outlines"),
    "cartoon": ("3D cartoon", "3D animated film still, soft rounded characters, warm cinematic light, rich detail"),
}
DEFAULTS = {"idea": "", "script": "", "title": "", "author": "", "pages": 4, "style": "hero", "size": "a5",
            "cover": True, "character_ids": []}


def settings_of(c: Comic) -> dict:
    return {**DEFAULTS, **(c.settings or {})}


def stage(c: Comic, key: str) -> dict:
    return dict((c.stages or {}).get(key) or {"status": "pending"})


def put_stage(c: Comic, key: str, rec: dict) -> None:
    c.stages = {**(c.stages or {}), key: rec}
    flag_modified(c, "stages")


def done(c: Comic, key: str) -> bool:
    return stage(c, key).get("status") == "done"


def reset_from(c: Comic, key: str) -> None:
    for k in STAGE_KEYS[STAGE_KEYS.index(key):]:
        put_stage(c, k, {"status": "pending"})
    c.stage = key


def busy(db: Session, c: Comic) -> Job | None:
    j = db.get(Job, c.job_id) if c.job_id else None
    return j if j is not None and j.status in ("queued", "running") else None


def ensure_idle(db: Session, c: Comic) -> None:
    if busy(db, c) is not None:
        raise HTTPException(409, "The comic is still being made; wait for it to finish, or cancel it")


def queue(db: Session, c: Comic) -> Job:
    ensure_idle(db, c)
    job = Job(workspace_id=c.workspace_id, type=JOB, message="Waiting for a worker · Comic", payload={"comic_id": c.id})
    db.add(job)
    db.flush()
    c.job_id = job.id
    return job


def rtl(c: Comic) -> bool:
    return sc.is_rtl(c.language)


def fresh_tries(db: Session, c: Comic) -> None:
    """Carrying on after a stop: pictures that failed or were cancelled get their tries back."""
    def reset(q: dict) -> None:
        g = db.get(Generation, q.get("gen") or "")
        if g is None or g.status not in (*LIVE, *FINISHED):
            q.update(tries=0, error=None)

    story, pages = copy.deepcopy(c.story or {}), copy.deepcopy(c.pages or [])
    for m in story.get("cast") or []:
        reset(m)
    for p in pages:
        for q in p["panels"]:
            if q.get("error"):
                p["drawn"] = False
            reset(q)
    save_story(c, story)
    save_pages(c, pages)


# ---------------------------------------------------------------- pages and panels

def save_pages(c: Comic, pages: list[dict]) -> None:
    c.pages = copy.deepcopy(pages)
    flag_modified(c, "pages")


def save_story(c: Comic, story: dict) -> None:
    c.story = copy.deepcopy(story)
    flag_modified(c, "story")


def new_page(n: int, panels: list[dict], kind: str = "page") -> dict:
    return {"id": new_id()[:8], "n": n, "kind": kind, "panels": panels, "media_id": None, "drawn": False,
            "layout": "cover" if kind == "cover" else lo.pick(len(panels), n)}


def find_page(pages: list[dict], page_id: str) -> dict:
    p = next((p for p in pages if p["id"] == page_id), None)
    if p is None:
        raise HTTPException(404, "Page not found")
    return p


def find_panel(pages: list[dict], panel_id: str) -> tuple[dict, dict]:
    for p in pages:
        for q in p["panels"]:
            if q["id"] == panel_id:
                return p, q
    raise HTTPException(404, "Panel not found")


def panel_box(c: Comic, page: dict, panel: dict):
    i = [q["id"] for q in page["panels"]].index(panel["id"])
    return lo.boxes(page["layout"], settings_of(c)["size"], rtl(c))[i]


def folder_id(db: Session, ws: str) -> str:
    f = db.scalar(select(Folder).where(Folder.workspace_id == ws, Folder.name == FOLDER, Folder.parent_id.is_(None)))
    if f is None:
        f = Folder(id=new_id(), workspace_id=ws, name=FOLDER, kind="any")
        db.add(f)
        db.flush()
    return f.id


def draw_page(db: Session, c: Comic, page: dict) -> None:
    """Letter and store one page (CPU only). The caller saves the pages."""
    st = settings_of(c)
    art = {}
    for q in page["panels"]:
        g = db.get(Generation, q.get("gen") or "")
        f = generation_file(g) if g is not None and g.status in FINISHED else None
        if f is not None and f.is_file():
            art[q["id"]] = f
    img, where = pg.render(page, art, size=st["size"], language=c.language, rtl=rtl(c), caps=st["style"] != "kids",
                           title=c.title, author=st.get("author") or "")
    for q in page["panels"]:
        for ln in q["lines"]:
            ln["box"] = where.get(ln["id"])
    folder, rel = lib.media_dir(c.workspace_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.jpg"
    path.write_bytes(pg.jpeg(img, lo.SIZES[st["size"]]["dpi"]))
    thumbs.ensure_all(path, "image/jpeg")
    label = "cover" if page["kind"] == "cover" else f"page {page['n']}"
    title = f"{c.title or 'Comic'} · {label}"[:300]
    item = db.get(MediaItem, page.get("media_id") or "")
    if item is not None and (item.workspace_id != c.workspace_id or item.removed_at is not None):
        item = None
    g = db.get(Generation, page.get("generation_id") or "") if item is not None else None
    if g is None:
        item = MediaItem(id=new_id(), workspace_id=c.workspace_id, kind="image", origin="generated", title=title,
                         tags=["comic"], width=img.width, height=img.height, folder_id=folder_id(db, c.workspace_id))
        g = Generation(id=new_id(), workspace_id=c.workspace_id, project_id=None, target_type="media",
                       target_id=item.id, kind="image", version=1, status="ready", prompt=title, seed=0,
                       file_path=f"{rel}/{path.name}", media_type="image/jpeg",
                       params={"width": img.width, "height": img.height, "comic": c.id,
                               "created_by": {"user_id": c.created_by, "flow": "comics"}})
        db.add_all([item, g])
        db.flush()
        item.generation_id = g.id
    else:
        old = generation_file(g)
        g.file_path = f"{rel}/{path.name}"
        item.title, item.width, item.height = title, img.width, img.height
        if old is not None and old != path:
            thumbs.remove_for(old)
            old.unlink(missing_ok=True)
    lib.touch(item)
    page.update(media_id=item.id, generation_id=g.id, drawn=True)


# ---------------------------------------------------------------- the PDFs

def files_dir(c: Comic) -> Path:
    return get_settings().data_dir / "workspaces" / c.workspace_id / "comics" / c.id


def page_files(db: Session, c: Comic) -> list[Path]:
    out = []
    for p in c.pages or []:
        g = db.get(Generation, p.get("generation_id") or "")
        f = generation_file(g) if g is not None else None
        if not p.get("drawn") or f is None or not f.is_file():
            raise HTTPException(409, "Some pages aren't finished yet")
        out.append(f)
    if not out:
        raise HTTPException(409, "This comic has no pages yet")
    return out


def pdf_file(db: Session, c: Comic, which: str) -> Path:
    """The PDF, made now unless the pages haven't changed since the last one."""
    import hashlib

    files = page_files(db, c)
    if which == "booklet" and len(files) < BOOKLET_FROM:
        raise HTTPException(422, "A booklet needs at least three pages")
    st = settings_of(c)
    # every lettering writes a new file name, so the names say whether anything moved
    key = hashlib.sha256("|".join([c.title, st["size"], *(f.name for f in files)]).encode()).hexdigest()[:16]
    dest = files_dir(c) / f"{which}-{key}.pdf"
    if dest.is_file():
        return dest
    make = pg.booklet_pdf(files, st["size"], c.title, rtl(c)) if which == "booklet" else \
        pg.reading_pdf(files, st["size"], c.title)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(make)
    tmp.replace(dest)
    for old in dest.parent.glob(f"{which}-*.pdf"):
        if old != dest:
            old.unlink(missing_ok=True)
    return dest


def zip_bytes(db: Session, c: Comic) -> bytes:
    buf = io.BytesIO()
    # JPEGs don't shrink any further
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, f in enumerate(page_files(db, c), 1):
            z.write(f, f"{i:02d}.jpg")
    return buf.getvalue()


def minutes(pages: int) -> int:
    # about 4.5 panels a page, the cast's pictures, and the writer
    per = mc.default_for("edit").est_seconds or 20
    return max(2, round(((4.5 * pages + 3) * per + 60 + 12 * pages) / 60))


# ---------------------------------------------------------------- output

def _pic(db: Session, gen_id: str | None) -> dict | None:
    g = db.get(Generation, gen_id) if gen_id else None
    if g is None:
        return None
    o = gen_out(g)
    return {"id": g.id, "status": g.status, "url": o.media_url, "thumb_url": o.thumb_url}


def status_of(db: Session, c: Comic) -> str:
    if busy(db, c):
        return "running"
    if any(stage(c, k).get("status") == "failed" for k in STAGE_KEYS):
        return "failed"
    return "done" if all(stage(c, k).get("status") == "done" for k in STAGE_KEYS) else "idle"


def comic_out(db: Session, c: Comic) -> dict:
    st = settings_of(c)
    story = c.story or {}
    names = {m["id"]: m["name"] for m in story.get("cast") or []}
    size = st["size"]
    pages = []
    for p in c.pages or []:
        g = db.get(Generation, p.get("generation_id") or "")
        boxes = lo.boxes(p["layout"], size, rtl(c))
        pages.append({
            "id": p["id"], "n": p["n"], "kind": p["kind"], "layout": p["layout"],
            "layouts": [] if p["kind"] == "cover" else lo.options(len(p["panels"])),
            "media_id": p.get("media_id"), "drawn": bool(p.get("drawn")),
            "image_url": media_url(g.file_path) if g is not None else None,
            "panels": [{"id": q["id"], "box": list(b), "scene": q["scene"], "cast": [names.get(i, "") for i in q["cast"]],
                        "error": q.get("error"), "picture": _pic(db, q.get("gen")),
                        "lines": [{"id": ln["id"], "kind": ln["kind"], "who": ln.get("who"),
                                   "name": names.get(ln.get("who") or "", ""), "text": ln["text"],
                                   "x": ln.get("x"), "y": ln.get("y"), "box": ln.get("box")} for ln in q["lines"]]}
                       for q, b in zip(p["panels"], boxes)]})
    job = db.get(Job, c.job_id) if c.job_id else None
    ready = bool(pages) and all(p["drawn"] for p in pages)
    mm = lo.SIZES[size]["mm"]
    return {
        "id": c.id, "title": c.title, "language": c.language, "rtl": rtl(c), "status": status_of(db, c),
        "stage": c.stage, "settings": st, "aspect": round(mm[0] / mm[1], 4),
        "stages": [{"key": k, "label": label, "status": stage(c, k).get("status", "pending"),
                    "detail": stage(c, k).get("detail"), "started_at": stage(c, k).get("started_at"),
                    "finished_at": stage(c, k).get("finished_at")} for k, label in STAGES],
        "cast": [{"id": m["id"], "name": m["name"], "look": m["look"], "picture": _pic(db, m.get("gen"))}
                 for m in story.get("cast") or []],
        "pages": pages, "quiet": sc.wants_talk(st) and any(p["kind"] == "page" and sc.quiet(p["panels"]) for p in c.pages or []),
        "files": {"read": ready, "booklet": ready and len(pages) >= BOOKLET_FROM, "zip": ready},
        "job": job_out(job).model_dump(mode="json") if job is not None else None,
        "created_at": c.created_at, "updated_at": c.updated_at,
    }


def summary_out(db: Session, c: Comic) -> dict:
    st = settings_of(c)
    first = next((p for p in c.pages or [] if p.get("drawn")), None)
    g = db.get(Generation, first["generation_id"]) if first else None
    return {"id": c.id, "title": c.title or (st["idea"] or st["script"])[:80], "language": c.language,
            "status": status_of(db, c), "pages": st["pages"], "style": st["style"],
            "cover_url": media_url(g.file_path) if g is not None else None, "updated_at": c.updated_at}
