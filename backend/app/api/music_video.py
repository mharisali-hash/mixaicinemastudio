"""Music Video (M28): a song in, a finished video out; then any shot can be made again."""
import copy
import re
import shutil
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audio_analysis as aa
from app import content_policy as cp
from app import visibility as vis
from app.api.audio import LANGUAGES
from app.api.videos import _audio, _start_image
from app.db import get_db
from app.limits import PROMPT_MAX
from app.models import Character, MediaItem, MusicVideo
from app.montage import SIZES
from app.music_video import listen
from app.music_video import service as svc
from app.schemas import JobOut
from app.security import CurrentUser, get_current_user, require_editor, require_feature
from app.services import generation_file, get_owned, job_out

router = APIRouter(prefix="/music-videos", tags=["music-videos"], dependencies=[Depends(require_feature("video"))])

LYRICS_MAX = 12000


class PerformerIn(BaseModel):
    name: str = Field("", max_length=40)
    media_id: str | None = Field(None, max_length=36, description="A Library photo of one adult")
    character_id: str | None = Field(None, max_length=36, description="Or a Character Studio character")
    sings: Literal["auto", "him", "her", "both", "none"] = Field(
        "auto", description="Whose lines they are seen singing: the man's, the woman's, all of them, or none")


class CreateIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "song_id": "<a Library song's id>", "length": "60", "look": "bollywood", "aspect": "16:9",
        "idea": "They meet at a small railway station in the rain"}]})

    song_id: str = Field(max_length=36, description="A song from the Library (upload one first)")
    length: str = Field("whole", max_length=8, description="whole, or the best 30 or 60 seconds")
    lyrics: str = Field("", max_length=LYRICS_MAX,
                        description="Optional; [verse: him] and [chorus: both] say who sings. Empty: we listen")
    language: str = Field("auto", max_length=12, description="The song's language; auto finds out by listening")
    performers: list[PerformerIn] = Field(default_factory=list, max_length=svc.MAX_PERFORMERS)
    idea: str = Field("", max_length=PROMPT_MAX, description="Optional: what should happen in it")
    title: str = Field("", max_length=120)
    look: str = Field("cinema", max_length=20)
    aspect: str = Field("16:9", max_length=8)
    captions: bool = Field(False, description="The words of the song on screen")
    quality: Literal["standard", "high"] = "standard"
    adults: bool = Field(False, description="Everyone in the photos is an adult and has agreed; required with photos")

    @field_validator("length", "language", "look", "aspect")
    @classmethod
    def known(cls, v: str, info):
        v = v.strip().lower()
        if v not in {"length": svc.LENGTHS, "language": {"auto", *LANGUAGES}, "look": svc.LOOKS, "aspect": SIZES}[info.field_name]:
            raise ValueError(f"unknown {info.field_name} '{v}'")
        return v


class VideoPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    captions: bool | None = None


class ShotPatch(BaseModel):
    scene: str | None = Field(None, min_length=1, max_length=600, description="A new description: a new picture and clip")
    change: str | None = Field(None, min_length=1, max_length=600, description="Or what to change in the picture there is")
    action: str | None = Field(None, min_length=1, max_length=300, description="What moves in it: a new clip")
    people: list[str] | None = Field(None, max_length=svc.MAX_PERFORMERS, description="Who is in it, by cast id")
    keep_picture: bool = Field(False, description="With nothing else: only the movement is made again")


def _video(db: Session, cur: CurrentUser, video_id: str, *, idle: bool = False) -> MusicVideo:
    mv = get_owned(db, MusicVideo, video_id, cur.workspace_id, "Music video")
    if idle:
        svc.ensure_idle(db, mv)
    return mv


def _allowed(*texts: str | None) -> None:
    # the worker checks again, with the writer model
    if why := cp.quick_refusal(" ".join(t for t in texts if t), admin=False):
        raise HTTPException(422, why)


@router.get("/options", summary="Looks, shapes and lengths a music video can have")
def options(cur: CurrentUser = Depends(get_current_user)):
    return {"looks": [{"id": k, "label": v[0]} for k, v in svc.LOOKS.items()], "aspects": list(SIZES),
            "languages": [{"id": "auto", "label": "Find out by listening"}, *({"id": k, "label": v} for k, v in LANGUAGES.items())],
            "min_s": listen.MIN_S, "max_s": listen.MAX_S, "max_performers": svc.MAX_PERFORMERS,
            # minutes for a few lengths, so the form can say how long it takes
            "minutes": {q: [{"seconds": s, "minutes": svc.minutes(s, q)} for s in (15, 30, 60, 120, 180, 240, 300, 360)]
                        for q in svc.PER_SECOND}}


def _performer(db: Session, cur: CurrentUser, p: PerformerIn, n: int) -> dict:
    if bool(p.media_id) == bool(p.character_id):
        raise HTTPException(422, "Give every performer a photo or a character")
    name = " ".join(p.name.split())
    if p.character_id:
        ch = db.get(Character, p.character_id)
        if ch is None or ch.workspace_id != cur.workspace_id:
            raise HTTPException(422, "That character isn't in this workspace")
        name = name or ch.name[:40]
    else:
        _start_image(db, cur.workspace_id, p.media_id, "Photo")
        if db.get(MediaItem, p.media_id) is None:
            raise HTTPException(422, "Choose the photo from the Library")
    return {"name": name or f"Performer {n}", "media_id": p.media_id, "character_id": p.character_id, "sings": p.sings}


@router.post("", status_code=201, summary="Make a music video",
             description="Starts straight away and runs to the finished video: it listens to the song, writes a story to its "
                         "words, films every shot and cuts them to the beat.")
def create_video(body: CreateIn, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    _allowed(body.title, body.idea, body.lyrics, *(p.name for p in body.performers))
    g = _audio(db, cur.workspace_id, body.song_id)
    path = generation_file(g)
    length = aa.stream_info(path).duration or 0.0
    if length < listen.MIN_S:
        raise HTTPException(422, f"The song has to be at least {listen.MIN_S:.0f} seconds long")
    used = min(length, svc.LENGTHS[body.length] or length)
    if used > listen.MAX_S:
        raise HTTPException(422, f"A video can be up to {listen.MAX_S / 60:.0f} minutes; choose the best 30 or 60 seconds instead")
    people = [_performer(db, cur, p, i) for i, p in enumerate(body.performers, 1)]
    if len({p["name"].casefold() for p in people}) < len(people):
        raise HTTPException(422, "Give the two performers different names")
    if any(p["media_id"] for p in people) and not body.adults:
        raise HTTPException(422, "Confirm that everyone in the photos is an adult and has agreed to this")
    sp = g.params or {}
    # songs made here know their words and language already
    lyrics = body.lyrics.strip() or (sp.get("lyrics") or "")[:LYRICS_MAX]
    language = body.language if body.language != "auto" else (sp.get("language") or "auto")[:12]
    mv = MusicVideo(workspace_id=cur.workspace_id, title=body.title.strip(), language=language, stage="song", stages={},
                    settings={**body.model_dump(exclude={"title", "adults"}), "lyrics": lyrics, "idea": body.idea.strip(),
                              "performers": people, "song_generation_id": g.id,
                              **({"adults_confirmed_by": cur.id} if body.adults else {})},
                    song={}, story={}, shots=[], outputs={}, created_by=cur.id)
    db.add(mv)
    db.flush()
    svc.queue(db, mv)
    db.commit()
    return svc.video_out(db, mv)


@router.get("", summary="List music videos")
def list_videos(db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(select(MusicVideo).where(MusicVideo.workspace_id == cur.workspace_id,
                                               *vis.where(MusicVideo, vis.wanted(cur)))
                      .order_by(MusicVideo.updated_at.desc()).limit(200)).all()
    return [svc.summary_out(db, mv) for mv in rows]


@router.get("/{video_id}")
def get_video(video_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    return svc.video_out(db, _video(db, cur, video_id))


@router.delete("/{video_id}", status_code=204, summary="Delete a music video",
               description="The finished video stays in the Library's Music Videos folder.")
def delete_video(video_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    mv = _video(db, cur, video_id, idle=True)
    folder = svc.files_dir(mv)
    db.delete(mv)
    db.commit()
    shutil.rmtree(folder, ignore_errors=True)
    return Response(status_code=204)


@router.post("/{video_id}/continue", response_model=JobOut, status_code=202, summary="Carry on, or update the video",
             description="After a stop it carries on from what is finished. After changes it makes the changed shots and puts "
                         "the video together again.")
def continue_video(video_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    mv = _video(db, cur, video_id, idle=True)
    failed = any(s.get("error") for s in mv.shots or [])
    first = next((k for k in svc.STAGE_KEYS if not svc.done(mv, k)), "pictures" if failed else None)
    if first is None:
        raise HTTPException(409, "This video is finished and nothing has changed")
    svc.fresh_tries(db, mv)
    svc.reset_from(mv, first)
    job = svc.queue(db, mv)
    db.commit()
    return job_out(job)


def _editable(mv: MusicVideo) -> list[dict]:
    if not mv.shots or not all(s.get("scene") for s in mv.shots):
        raise HTTPException(409, "The shots aren't written yet; carry on with the video first")
    return copy.deepcopy(mv.shots)


def _back_to(mv: MusicVideo, key: str) -> None:
    """Later stages are open again, unless an earlier one is anyway."""
    first = next((k for k in svc.STAGE_KEYS if not svc.done(mv, k)), key)
    svc.reset_from(mv, min(first, key, key=svc.STAGE_KEYS.index))


@router.patch("/{video_id}", summary="Change the title, or the words on screen",
              description="Nothing is made yet: `continue` puts the video together again.")
def patch_video(video_id: str, body: VideoPatch, db: Session = Depends(get_db), cur: CurrentUser = Depends(require_editor)):
    mv = _video(db, cur, video_id, idle=True)
    _allowed(body.title)
    if body.title is not None:
        mv.title = body.title.strip() or mv.title
        item = db.get(MediaItem, (mv.outputs or {}).get("media_id") or "")
        if item is not None and item.workspace_id == mv.workspace_id:
            item.title = mv.title
    if body.captions is not None and body.captions != svc.settings_of(mv)["captions"]:
        if body.captions and mv.song and not mv.song.get("lines"):
            raise HTTPException(422, "There are no words in this song to show")
        mv.settings = {**(mv.settings or {}), "captions": body.captions}
        if mv.outputs:
            # changing it back again leaves the finished video as it is
            stale = not mv.outputs.get("stale")
            mv.outputs = {**mv.outputs, "stale": stale}
            if stale or any(s.get("changed") for s in mv.shots or []):
                _back_to(mv, "final")
            elif all(svc.done(mv, k) for k in svc.STAGE_KEYS[:-1]):
                svc.put_stage(mv, "final", {"status": "done"})
    db.commit()
    return svc.video_out(db, mv)


@router.patch("/{video_id}/shots/{shot_id}", summary="Make one shot again",
              description="As it is described, from a new description (scene), by changing the picture there is (change), or only "
                          "its movement. Nothing is made yet, so several shots can be changed first: `continue` makes them.")
def patch_shot(video_id: str, shot_id: str, body: ShotPatch, db: Session = Depends(get_db),
               cur: CurrentUser = Depends(require_editor)):
    mv = _video(db, cur, video_id, idle=True)
    _allowed(body.scene, body.change, body.action)
    shots = _editable(mv)
    s = svc.find_shot(shots, shot_id)
    now = svc.finished(db, s.get("picture"))
    # a shot changed twice before the update still has its last picture to work from
    old = now or svc.finished(db, s.get("was"))
    if body.change and old is None:
        raise HTTPException(409, "There is no picture to change yet; describe the shot instead")
    if body.people is not None:
        cast = {m["id"]: m for m in (mv.story or {}).get("cast") or []}
        people = list(dict.fromkeys(body.people))
        if any(p not in cast for p in people):
            raise HTTPException(422, "That performer isn't in this video")
        if s["kind"] != "sing" or not people:
            s["kind"] = {0: "place", 1: "story"}.get(len(people), "together")
        s["people"] = people
    if body.scene:
        s["scene"] = " ".join(body.scene.split())
    if body.action:
        s["action"] = " ".join(body.action.split())
    s.pop("change", None)
    s.pop("change_from", None)
    only_clip = now is not None and not (body.scene or body.change or body.people is not None) and (body.keep_picture or body.action)
    if not only_clip:
        if body.change:
            s.update(change=" ".join(body.change.split()), change_from=old.id)
        s.update(picture=None, picture_tries=0, seen=None, was=old.id if old is not None else None)
    s.update(clip=None, clip_tries=0, error=None, changed=True)
    svc.save_shots(mv, shots)
    _back_to(mv, "shots" if only_clip else "pictures")
    db.commit()
    return svc.video_out(db, mv)


@router.get("/{video_id}/file/srt", summary="Download the subtitles")
def subtitles_file(video_id: str, db: Session = Depends(get_db), cur: CurrentUser = Depends(get_current_user)):
    mv = _video(db, cur, video_id)
    f = svc.srt_file(mv)
    if f is None:
        raise HTTPException(404, "This video has no subtitles yet")
    stem = re.sub(r'[\\/:*?"<>|\r\n]+', " ", mv.title or "").strip()[:80] or "Music video"
    return FileResponse(f, media_type="application/x-subrip", filename=f"{stem}.srt", headers={"Cache-Control": "private, no-store"})
