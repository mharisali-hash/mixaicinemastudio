"""Music Video records: settings, stages, shots, and the shape the API hands back.

A performer's pictures and every shot's picture and clip are ordinary generations (target_type "music_performer" /
"music_shot"). The song's cut and its separated vocals sit in workspaces/<ws>/music_videos/<id>/ with the subtitles;
the finished video is a Library item in the Music Videos folder, a new version each time it is put together again.
"""
import copy
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import library as lib
from app import montage as mt
from app.config import get_settings
from app.models import Folder, Generation, Job, MediaItem, MusicVideo, new_id
from app.music_video.cuts import FPS
from app.services import gen_out, generation_file, job_out, new_seed, next_version

JOB, RENDER_JOB = "music_video", "music_video_render"
PERFORMER, SHOT = "music_performer", "music_shot"
STAGES = (("song", "Song"), ("story", "Story"), ("performers", "Performers"), ("pictures", "Pictures"),
          ("shots", "Shots"), ("final", "Final"))
STAGE_KEYS = tuple(k for k, _ in STAGES)
LIVE = ("queued", "generating")
FINISHED = ("ready", "approved")
ATTEMPTS = 2
MAX_PERFORMERS = 2
FOLDER = "Music Videos"
LENGTHS = {"whole": None, "30": 30.0, "60": 60.0}

LOOKS = {
    "cinema": ("Cinematic", "photorealistic cinematic film still, anamorphic lens, soft natural light, rich film colour"),
    "bollywood": ("Bollywood colour", "photorealistic big-budget Bollywood song sequence, lavish saturated colour, golden "
                                      "backlight, flowing fabric, sweeping scenery"),
    "vintage": ("Vintage film", "photorealistic 1970s film still, warm faded colour, soft grain, gentle halation"),
    "dreamy": ("Dreamy", "photorealistic dreamy romantic film still, soft focus glow, pastel haze, floating light, petals "
                         "and mist"),
    "city": ("City night", "photorealistic night-time city film still, neon reflections, wet streets, bokeh, teal and magenta "
                           "light"),
    "nature": ("Nature", "photorealistic film still in wide open nature, mountains, fields and water, clear golden-hour light"),
    "cartoon": ("3D cartoon", "3D animated film still, soft rounded characters, warm cinematic light, rich detail"),
    "anime": ("Anime", "hand-drawn anime film still, clean lines, luminous painted backgrounds, expressive eyes"),
}
DEFAULTS = {"song_id": None, "song_generation_id": None, "length": "whole", "lyrics": "", "language": "auto", "performers": [],
            "idea": "", "look": "cinema", "aspect": "16:9", "captions": False, "quality": "standard"}


def settings_of(mv: MusicVideo) -> dict:
    return {**DEFAULTS, **(mv.settings or {})}


def look_of(mv: MusicVideo) -> str:
    return LOOKS[settings_of(mv)["look"]][1]


def stage(mv: MusicVideo, key: str) -> dict:
    return dict((mv.stages or {}).get(key) or {"status": "pending"})


def put_stage(mv: MusicVideo, key: str, rec: dict) -> None:
    mv.stages = {**(mv.stages or {}), key: rec}
    flag_modified(mv, "stages")


def done(mv: MusicVideo, key: str) -> bool:
    return stage(mv, key).get("status") == "done"


def reset_from(mv: MusicVideo, key: str) -> None:
    for k in STAGE_KEYS[STAGE_KEYS.index(key):]:
        put_stage(mv, k, {"status": "pending"})
    mv.stage = key


def busy(db: Session, mv: MusicVideo) -> Job | None:
    j = db.get(Job, mv.job_id) if mv.job_id else None
    return j if j is not None and j.status in ("queued", "running") else None


def ensure_idle(db: Session, mv: MusicVideo) -> None:
    if busy(db, mv) is not None:
        raise HTTPException(409, "The video is still being made; wait for it to finish, or cancel it")


def queue(db: Session, mv: MusicVideo) -> Job:
    ensure_idle(db, mv)
    job = Job(workspace_id=mv.workspace_id, type=JOB, message="Waiting for a worker · Music video",
              payload={"music_video_id": mv.id})
    db.add(job)
    db.flush()
    mv.job_id = job.id
    return job


def save_story(mv: MusicVideo, story: dict) -> None:
    mv.story = copy.deepcopy(story)
    flag_modified(mv, "story")


def save_shots(mv: MusicVideo, shots: list[dict]) -> None:
    mv.shots = copy.deepcopy(shots)
    flag_modified(mv, "shots")


def find_shot(shots: list[dict], shot_id: str) -> dict:
    s = next((s for s in shots if s["id"] == shot_id), None)
    if s is None:
        raise HTTPException(404, "Shot not found")
    return s


def finished(db: Session, gen_id: str | None) -> Generation | None:
    g = db.get(Generation, gen_id) if gen_id else None
    if g is None or g.status not in FINISHED:
        return None
    f = generation_file(g)
    return g if f is not None and f.is_file() else None


def fresh_tries(db: Session, mv: MusicVideo) -> None:
    """Carrying on after a stop: what failed or was cancelled gets its tries back."""
    story, shots = copy.deepcopy(mv.story or {}), copy.deepcopy(mv.shots or [])

    def gone(gen_id: str | None) -> bool:
        g = db.get(Generation, gen_id or "")
        return g is None or g.status not in (*LIVE, *FINISHED)

    for m in story.get("cast") or []:
        for o in m.get("outfits") or []:
            if gone(o.get("gen")):
                o["tries"] = 0
    for s in shots:
        if gone(s.get("picture")):
            s.update(picture_tries=0, error=None)
        if gone(s.get("clip")):
            s.update(clip_tries=0, error=None)
    save_story(mv, story)
    save_shots(mv, shots)


def files_dir(mv: MusicVideo) -> Path:
    return get_settings().data_dir / "workspaces" / mv.workspace_id / "music_videos" / mv.id


def srt_file(mv: MusicVideo) -> Path | None:
    name = (mv.outputs or {}).get("srt")
    f = files_dir(mv) / name if name else None
    return f if f is not None and f.is_file() else None


def folder_id(db: Session, ws: str) -> str:
    f = db.scalar(select(Folder).where(Folder.workspace_id == ws, Folder.name == FOLDER, Folder.parent_id.is_(None)))
    if f is None:
        f = Folder(id=new_id(), workspace_id=ws, name=FOLDER, kind="any")
        db.add(f)
        db.flush()
    return f.id


def library_version(db: Session, mv: MusicVideo) -> tuple[MediaItem, Generation]:
    st = settings_of(mv)
    title = (mv.title or "Music video")[:300]
    item = db.get(MediaItem, (mv.outputs or {}).get("media_id") or "")
    w, h = mt.SIZES[st["aspect"]]
    if item is None or item.workspace_id != mv.workspace_id or item.removed_at is not None:
        item = MediaItem(id=new_id(), workspace_id=mv.workspace_id, kind="video", origin="generated", title=title,
                         tags=["music video"], width=w, height=h, folder_id=folder_id(db, mv.workspace_id))
        db.add(item)
        db.flush()
    item.title = title
    g = Generation(id=new_id(), workspace_id=mv.workspace_id, project_id=None, target_type="media", target_id=item.id,
                   kind="video", version=next_version(db, "media", item.id, "video"), status="queued", prompt=title,
                   seed=new_seed(), parent_id=item.generation_id,
                   params={"music_video_id": mv.id, "has_audio": True, "aspect_ratio": st["aspect"],
                           "created_by": {"user_id": mv.created_by, "flow": "music_video"}})
    db.add(g)
    db.flush()
    if item.generation_id is None:
        item.generation_id = g.id
    lib.touch(item)
    return item, g


# minutes, from the speeds measured on the server: a picture with its check, a clip's fixed cost, seconds of work per
# second of video, and the listening and writing at the start
PICTURE_S, CLIP_S = 26, 10
PER_SECOND = {"standard": 7.0, "high": 30.0}
START_S = 260
SHOT_S = 4.3


def minutes(seconds: float, quality: str = "standard") -> int:
    shots = max(1, seconds / SHOT_S)
    return max(3, round((START_S + shots * (PICTURE_S + CLIP_S) + seconds * 1.15 * PER_SECOND[quality]) / 60))


# ---------------------------------------------------------------- output

def _pic(db: Session, gen_id: str | None) -> dict | None:
    g = db.get(Generation, gen_id) if gen_id else None
    if g is None:
        return None
    o = gen_out(g)
    return {"id": g.id, "status": g.status, "url": o.media_url, "thumb_url": o.thumb_url}


def status_of(db: Session, mv: MusicVideo) -> str:
    if busy(db, mv):
        return "running"
    if any(stage(mv, k).get("status") == "failed" for k in STAGE_KEYS):
        return "failed"
    return "done" if all(done(mv, k) for k in STAGE_KEYS) else "idle"


def video_out(db: Session, mv: MusicVideo) -> dict:
    st = settings_of(mv)
    song, story = mv.song or {}, mv.story or {}
    names = {m["id"]: m["name"] for m in story.get("cast") or []}
    places = story.get("places") or []
    lines, parts = song.get("lines") or [], song.get("parts") or []
    shots = []
    for n, s in enumerate(mv.shots or [], 1):
        shots.append({
            "id": s["id"], "n": n, "start_s": round(s["start"] / FPS, 3), "end_s": round(s["end"] / FPS, 3),
            "part": parts[s["part"]]["kind"] if s["part"] < len(parts) else "music", "kind": s["kind"],
            "people": s["people"], "names": [names.get(i, "") for i in s["people"]],
            "words": " / ".join(lines[i]["text"] for i in s["lines"] if i < len(lines)),
            "scene": s.get("scene") or "", "action": s.get("action") or "",
            "place": places[s["place"]]["name"] if places and s.get("place") is not None and s["place"] < len(places) else "",
            "picture": _pic(db, s.get("picture") or s.get("was")), "clip": _pic(db, s.get("clip")), "error": s.get("error"),
            "waiting": bool(s.get("changed"))})
    out = mv.outputs or {}
    item = db.get(MediaItem, out.get("media_id") or "")
    g = finished(db, out.get("generation_id"))
    job = db.get(Job, mv.job_id) if mv.job_id else None
    return {
        "id": mv.id, "title": mv.title, "language": mv.language, "status": status_of(db, mv), "stage": mv.stage,
        "settings": st,
        "stages": [{"key": k, "label": label, "status": stage(mv, k).get("status", "pending"),
                    "detail": stage(mv, k).get("detail"), "started_at": stage(mv, k).get("started_at"),
                    "finished_at": stage(mv, k).get("finished_at")} for k, label in STAGES],
        "song": {"duration_s": song.get("duration_s"), "bpm": song.get("bpm"), "sung": song.get("sung"),
                 "wave": song.get("wave") or [], "parts": parts, "from_s": song.get("from_s"),
                 "lines": [{k: ln[k] for k in ("text", "start", "end", "voice")} for ln in lines]} if song else None,
        "theme": story.get("theme") or "",
        "cast": [{"id": m["id"], "name": m["name"], "voice": m["voice"], "look": m.get("look") or "",
                  "pictures": [_pic(db, o.get("gen")) for o in m.get("outfits") or [] if o.get("gen")]}
                 for m in story.get("cast") or []],
        "shots": shots, "changes": sum(1 for s in mv.shots or [] if s.get("changed")) + (1 if out.get("stale") else 0),
        "video": {"media_id": item.id, "generation_id": g.id, "url": gen_out(g).media_url,
                  "thumb_url": gen_out(g).thumb_url, "duration_s": out.get("duration_s"), "srt": srt_file(mv) is not None}
        if g is not None and item is not None else None,
        "job": job_out(job).model_dump(mode="json") if job is not None else None,
        "created_at": mv.created_at, "updated_at": mv.updated_at,
    }


def summary_out(db: Session, mv: MusicVideo) -> dict:
    first = next((s for s in mv.shots or [] if finished(db, s.get("picture"))), None)
    pic = _pic(db, first["picture"]) if first else None
    return {"id": mv.id, "title": mv.title, "status": status_of(db, mv), "look": settings_of(mv)["look"],
            "aspect": settings_of(mv)["aspect"], "duration_s": (mv.song or {}).get("duration_s"),
            "cover_url": (pic["thumb_url"] or pic["url"]) if pic else None, "updated_at": mv.updated_at}
