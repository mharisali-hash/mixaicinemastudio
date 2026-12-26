"""Comics (M26): an idea in, a finished comic book out; then any line, balloon, panel or page can be changed."""
import copy
import re
import shutil
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import content_policy as cp
from app import visibility as vis
from app.comics import layouts as lo
from app.comics import script as sc
from app.comics import service as svc
from app.db import get_db
from app.limits import PROMPT_MAX
from app.models import Character, Comic
from app.schemas import JobOut
from app.security import CurrentUser, get_current_user, require_editor, require_feature
from app.services import get_owned, job_out

router = APIRouter(prefix="/comics", tags=["comics"], dependencies=[Depends(require_feature("image"))])


class CreateIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "idea": "A shy robot opens a tea stall in old Lahore and waits for its first customer", "pages": 4,
        "language": "en", "style": "clear"}]})

    idea: str = Field("", max_length=PROMPT_MAX, description="What happens; or give your own script")
    script: str = Field("", max_length=12000, description="Your own script; its dialogue is kept word for word")
    title: str = Field("", max_length=120)
    author: str = Field("", max_length=80, description="Printed on the cover")
    pages: int = Field(4, ge=1, le=svc.MAX_PAGES, description="The whole book, its cover included")
    language: str = Field("en", max_length=12)
    style: str = Field("hero", max_length=20)
    size: str = Field("a5", max_length=12)
    cover: bool = Field(True, description="The first page is a cover (not for a one-page comic)")
    character_ids: list[str] = Field(default_factory=list, max_length=sc.MAX_CAST,
                                     description="Character Studio characters to star in it")

    @field_validator("language", "style", "size")
    @classmethod
    def known(cls, v: str, info):
        v = v.strip().lower()
        if v not in {"language": sc.LANGUAGES, "style": svc.STYLES, "size": lo.SIZES}[info.field_name]:
            raise ValueError(f"unknown {info.field_name} '{v}'")
        return v

    @model_validator(mode="after")
    def something_to_draw(self):
        if not self.idea.strip() and not self.script.strip():
            raise ValueError("give an idea or your own script")
        return self


class ComicPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    author: str | None = Field(None, max_length=80)


class PagePatch(BaseModel):
    layout: str = Field(max_length=8)


class LineIn(BaseModel):
    id: str | None = Field(None, max_length=36)
    kind: Literal["speech", "thought", "shout", "caption", "sfx"] = "speech"
    who: str | None = Field(None, max_length=36, description="A cast member's id")
    text: str = Field(min_length=1, max_length=sc.LINE_CHARS)
    # the balloon's middle in shares of the panel; leave out to have it placed
    x: float | None = Field(None, ge=0, le=1)
    y: float | None = Field(None, ge=0, le=1)


class PanelPatch(BaseModel):
    lines: list[LineIn] = Field(max_length=5)


class RedrawIn(BaseModel):
    scene: str | None = Field(None, min_length=1, max_length=600, description="A new description of the picture")
    change: str | None = Field(None, min_length=1, max_length=600, description="Or what to change in the picture there is")


def _comic(db: Session, cur: CurrentUser, comic_id: str, *, idle: bool = False) -> Comic:
    c = get_owned(db, Comic, comic_id, cur.workspace_id, "Comic")
    if idle:
        svc.ensure_idle(db, c)
    return c


def _allowed(*texts: str | None) -> None:
    """Comics are for all ages, whoever makes them. The worker checks again with the writer model."""
    why = cp.quick_refusal(" ".join(t for t in texts if t), admin=False)
    if why:
        raise HTTPException(422, why)


def _words_allowed(*texts: str | None) -> None:
    # edited words go straight onto the page without passing the worker, so this is their only full check
    why = cp.prompt_refusal(" ".join(t for t in texts if t), admin=False)
    if why:
        raise HTTPException(422, why)


@router.get("/options", summary="Styles, sizes and languages a comic can have")
def options(cur: CurrentUser = Depends(get_current_user)):
    return {"styles": [{"id": k, "label": v[0]} for k, v in svc.STYLES.items()],
            "sizes": [{"id": k, "label": v["label"], "mm": list(v["mm"])} for k, v in lo.SIZES.items()],
            "languages": [{"id": k, "label": v, "rtl": sc.is_rtl(k)} for k, v in sc.LANGUAGES.items()],
            "pages": [{"pages": n, "minutes": svc.minutes(n)} for n in svc.PAGES], "max_characters": sc.MAX_CAST}


@router.post("", status_code=201, summary="Make a comic",
             description="Starts straight away and runs to the finished book: story, characters, panels, pages and PDF.")
def create_comic(body: CreateIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    _allowed(body.title, body.author, body.idea, body.script)
    ids = list(dict.fromkeys(body.character_ids))
    for cid in ids:
        ch = db.get(Character, cid)
        if ch is None or ch.workspace_id != cur.workspace_id:
            raise HTTPException(422, "That character isn't in this workspace")
    c = Comic(workspace_id=cur.workspace_id, title=body.title.strip(), language=body.language, stage="story", stages={},
              settings={**body.model_dump(), "character_ids": ids, "idea": body.idea.strip(), "script": body.script.strip(),
                        "title": body.title.strip(), "author": body.author.strip()},
              story={}, pages=[], created_by=cur.id)
    db.add(c)
    db.flush()
    svc.queue(db, c)
    db.commit()
    return svc.comic_out(db, c)


@router.get("", summary="List comics")
def list_comics(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(select(Comic).where(Comic.workspace_id == cur.workspace_id, *vis.where(Comic, vis.wanted(cur)))
                      .order_by(Comic.updated_at.desc()).limit(200)).all()
    return [svc.summary_out(db, c) for c in rows]


@router.get("/{comic_id}")
def get_comic(comic_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return svc.comic_out(db, _comic(db, cur, comic_id))


@router.delete("/{comic_id}", status_code=204, summary="Delete a comic",
               description="Its pages stay in the Library's Comics folder.")
def delete_comic(comic_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    folder = svc.files_dir(c)
    db.delete(c)
    db.commit()
    shutil.rmtree(folder, ignore_errors=True)
    return Response(status_code=204)


@router.post("/{comic_id}/continue", response_model=JobOut, status_code=202, summary="Carry on after a stop")
def continue_comic(comic_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    failed = any(q.get("error") for p in c.pages or [] for q in p["panels"])
    first = next((k for k in svc.STAGE_KEYS if not svc.done(c, k)), "panels" if failed else None)
    if first is None:
        raise HTTPException(409, "This comic is finished")
    svc.fresh_tries(db, c)
    svc.reset_from(c, first)
    job = svc.queue(db, c)
    db.commit()
    return job_out(job)


@router.post("/{comic_id}/dialogue", status_code=202, summary="Add speech bubbles",
             description="Writes speech for the pages that have little, over the pictures they have. Words already there "
                         "stay. No picture is drawn again.")
def add_dialogue(comic_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    if not any(p["kind"] == "page" and sc.quiet(p["panels"]) for p in _editable(c)):
        raise HTTPException(409, "Every page has speech already; choose a panel to add more")
    svc.save_story(c, {**(c.story or {}), "add_words": True})
    svc.reset_from(c, "pages")
    svc.queue(db, c)
    db.commit()
    return svc.comic_out(db, c)


def _redraw_pages(db: Session, c: Comic, pages: list[dict], which: list[dict]) -> dict:
    for p in which:
        svc.draw_page(db, c, p)
    svc.save_pages(c, pages)
    db.commit()
    return svc.comic_out(db, c)


def _editable(c: Comic) -> list[dict]:
    if not c.pages or not all(p.get("drawn") for p in c.pages):
        raise HTTPException(409, "The comic isn't finished yet; carry on with it first")
    return copy.deepcopy(c.pages)


@router.patch("/{comic_id}", summary="Change the title or author", description="The cover is lettered again; no GPU.")
def patch_comic(comic_id: str, body: ComicPatch, db: Session = Depends(get_db),
                cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    _words_allowed(body.title, body.author)
    pages = _editable(c)
    if body.title is not None:
        c.title = body.title.strip() or c.title
    if body.author is not None:
        c.settings = {**(c.settings or {}), "author": body.author.strip()}
    return _redraw_pages(db, c, pages, [p for p in pages if p["kind"] == "cover"])


@router.patch("/{comic_id}/pages/{page_id}", summary="Change a page's layout",
              description="The same pictures in other frames, cropped to fit; no GPU.")
def patch_page(comic_id: str, page_id: str, body: PagePatch, db: Session = Depends(get_db),
               cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    pages = _editable(c)
    page = svc.find_page(pages, page_id)
    if page["kind"] == "cover" or body.layout not in lo.options(len(page["panels"])):
        raise HTTPException(422, "That layout doesn't fit this page")
    page["layout"] = body.layout
    return _redraw_pages(db, c, pages, [page])


@router.patch("/{comic_id}/panels/{panel_id}", summary="Change the words or move a balloon",
              description="Replaces the panel's lines, in reading order. No GPU; the page is lettered again.")
def patch_panel(comic_id: str, panel_id: str, body: PanelPatch, db: Session = Depends(get_db),
                cur: CurrentUser = Depends(require_editor)):
    c = _comic(db, cur, comic_id, idle=True)
    _words_allowed(*(ln.text for ln in body.lines))
    pages = _editable(c)
    page, panel = svc.find_panel(pages, panel_id)
    if page["kind"] == "cover":
        raise HTTPException(422, "The cover has only its title and author")
    cast = {m["id"] for m in (c.story or {}).get("cast") or []}
    old = {ln["id"] for ln in panel["lines"]}
    lines = []
    for ln in body.lines:
        if ln.who and ln.who not in cast:
            raise HTTPException(422, "That speaker isn't in this comic")
        text = " ".join(ln.text.split())
        if not text:
            raise HTTPException(422, "A balloon needs some words; remove it instead")
        new = sc.new_line(ln.kind, ln.who, text)
        lines.append({**new, "id": ln.id if ln.id in old else new["id"], "x": ln.x, "y": ln.y})
    panel["lines"] = lines
    return _redraw_pages(db, c, pages, [page])


@router.post("/{comic_id}/panels/{panel_id}/redraw", status_code=202, summary="Draw one panel again",
             description="As it is described, from a new description (scene), or by changing the picture there is "
                         "(change). The other panels are left alone.")
def redraw_panel(comic_id: str, panel_id: str, body: RedrawIn, db: Session = Depends(get_db),
                 cur: CurrentUser = Depends(require_editor)):
    from app.models import Generation

    c = _comic(db, cur, comic_id, idle=True)
    _allowed(body.scene, body.change)
    pages = _editable(c)
    page, panel = svc.find_panel(pages, panel_id)
    g = db.get(Generation, panel.get("gen") or "")
    if body.change and (g is None or g.status not in svc.FINISHED):
        raise HTTPException(409, "There is no picture to change yet; draw the panel again instead")
    if body.scene:
        panel["scene"] = " ".join(body.scene.split())
    panel.pop("change", None)
    panel.pop("change_from", None)
    if body.change:
        panel.update(change=" ".join(body.change.split()), change_from=g.id)
    panel.update(gen=None, tries=0, error=None, heads=None)
    page["drawn"] = False
    svc.save_pages(c, pages)
    svc.reset_from(c, "panels")
    svc.queue(db, c)
    db.commit()
    return svc.comic_out(db, c)


def file_stem(c: Comic) -> str:
    # Urdu titles stay: browsers take them in the UTF-8 file name
    return re.sub(r'[\\/:*?"<>|\r\n]+', " ", c.title or "").strip()[:80] or "Comic"


@router.get("/{comic_id}/file/{which}", summary="Download the comic",
            description="read: a PDF, one page after another. booklet: a PDF to print on both sides, fold and staple. "
                        "zip: every page as a picture.")
def comic_file(comic_id: str, which: Literal["read", "booklet", "zip"], db: Session = Depends(get_db),
               cur: CurrentUser = Depends(get_current_user)):
    c = _comic(db, cur, comic_id)
    stem = file_stem(c)
    private = {"Cache-Control": "private, no-store"}
    if which != "zip":
        name = f"{stem}{' booklet' if which == 'booklet' else ''}.pdf"
        return FileResponse(svc.pdf_file(db, c, which), media_type="application/pdf", filename=name, headers=private)
    return Response(svc.zip_bytes(db, c), media_type="application/zip",
                    headers={**private, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(stem)}.zip"})
