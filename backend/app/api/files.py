"""Signed download links (app.file_links). No session or token: the signature is the permission."""
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import file_links, reel, stories
from app.api.media import resolve_media_path
from app.config import get_settings
from app.db import get_db, release
from app.models import Generation, Job, Project
from app.moderation import removed_generation
from app.services import READY_STATES

router = APIRouter(tags=["generations"])


@router.get("/files/{signed}")
def signed_download(signed: str, db: Session = Depends(get_db)):
    found = file_links.read(signed)
    g = db.get(Generation, found[0]) if found else None
    # one answer for expired, tampered and gone, so a link can't be probed
    # adult-mode work never leaves the studio, not even by a link that only works for ten minutes
    if (g is None or g.workspace_id != found[1] or g.status not in READY_STATES or removed_generation(db, g)
            or (g.params or {}).get("adult")):
        raise HTTPException(404, "This link has expired or the file is gone")
    path = resolve_media_path(g.file_path or "", g.workspace_id, get_settings().data_dir)
    if path is None:
        raise HTTPException(404, "This link has expired or the file is gone")
    name = reel.download_name(db.get(Project, g.project_id) if g.project_id else None, g)
    release(db)
    return FileResponse(path, media_type=g.media_type or None, filename=name,
                        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})


@router.get("/files/comic/{signed}")
def signed_comic_file(signed: str, db: Session = Depends(get_db)):
    from app.comics import service as comics
    from app.models import Comic

    found = file_links.read_comic(signed)
    c = db.get(Comic, found[0]) if found else None
    if c is None or c.workspace_id != found[1] or found[2] not in ("read", "booklet", "zip"):
        raise HTTPException(404, "This link has expired or the file is gone")
    if found[2] == "zip":
        return Response(comics.zip_bytes(db, c), media_type="application/zip",
                        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
                                 "Content-Disposition": 'attachment; filename="comic.zip"'})
    path = comics.pdf_file(db, c, found[2])
    release(db)
    return FileResponse(path, media_type="application/pdf", filename=path.name,
                        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})


@router.get("/files/story/{signed}")
def signed_story_file(signed: str, db: Session = Depends(get_db)):
    found = file_links.read_story(signed)
    job = db.get(Job, found[0]) if found else None
    gone = HTTPException(404, "This link has expired or the file is gone")
    if job is None or job.workspace_id != found[1] or job.status != "done" \
            or job.type not in (stories.AUDIO_JOB, stories.VIDEO_JOB) or found[2] not in stories.file_names(job.result):
        raise gone
    folder = stories.story_dir(job.workspace_id, job.id).resolve()
    path = (folder / found[2]).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise gone
    release(db)
    return FileResponse(path, filename=found[2],
                        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})
