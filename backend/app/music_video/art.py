"""What the picture and video models are asked for."""
import logging
import re
from pathlib import Path

from pydantic import BaseModel

from app import library as lib
from app import mentions as mn
from app import models_catalog as mc
from app import rights
from app.config import get_settings
from app.content_policy import SAFE_NEGATIVE
from app.llm import LLMError, chat_sync
from app.models import Character, Generation, Job, MediaItem, MusicVideo
from app.music_video import listen
from app.music_video import service as svc
from app.music_video.cuts import FPS
from app.music_video.listen import CHORUS
from app.services import enqueue_generation
from app.vision import image_b64

log = logging.getLogger("mixai.music_video")

# a whole video waits behind people's single clips, and ahead of the admin's bulk runs
PRIORITY = -10
# frames a clip runs past its slot when it dissolves into the next one
DISSOLVE = 10
MAX_FRAMES, MIN_FRAMES = 257, 49
NEGATIVE = ("text, letters, words, subtitles, caption, watermark, logo, signature, split screen, collage, two pictures, extra "
            "people, duplicate person, twins, deformed hands, extra fingers, extra arms, blurry, " + SAFE_NEGATIVE)
CLIP_NEGATIVE = ("text, subtitles, watermark, scene change, cut, new person appears, morphing face, distorted hands, extra limbs, "
                 "jerky motion, flicker, blurry, " + SAFE_NEGATIVE)
SIZE = {"wide": "Wide shot, the whole place in view, people full length in the frame.",
        "medium": "Medium shot from the waist up.",
        "close": "Close-up, head and shoulders, shallow depth of field."}


def _params(mv: MusicVideo, **more) -> dict:
    return {"music_video": mv.id, "created_by": {"user_id": mv.created_by, "flow": "music_video"}, **more}


def _picture_params(mv: MusicVideo, w: int, h: int, **more) -> dict:
    return _params(mv, width=w, height=h, negative=NEGATIVE, **more)


def _queue(db, job: Job, mv: MusicVideo, target: str, target_id: str, kind: str, prompt: str, params: dict) -> Generation:
    prompt = " ".join(prompt.split())
    g = enqueue_generation(db, workspace_id=mv.workspace_id, project_id=None, target_type=target, target_id=target_id,
                           kind=kind, prompt=prompt, params={**params, "user_prompt": prompt})
    child = db.get(Job, g.job_id)
    child.priority = PRIORITY
    child.payload = {**(child.payload or {}), "parent_job_id": job.id}
    return g


def _from_words(db, prompt: str) -> dict:
    m, chosen = rights.choose(db, mc.default_for("image").id, "image", prompt)
    return {"model": m.id, **chosen}


def photo_of(db, mv: MusicVideo, member: dict) -> Generation | None:
    """The picture a performer was cast from: the photo given, or a saved character's portrait."""
    if member.get("character_id"):
        from app.character_sheet import panel_generation
        from app.storyboard import approved

        ch = db.get(Character, member["character_id"])
        if ch is None or ch.workspace_id != mv.workspace_id:
            return None
        g = approved(db, "character", ch.id, "portrait") or panel_generation(db, ch.id, "front")
        return g if g is not None and g.file_path else None
    item = db.get(MediaItem, member.get("media_id") or "")
    if item is None or item.workspace_id != mv.workspace_id:
        return None
    g = db.get(Generation, item.generation_id or "")
    return g if g is not None and g.file_path else None


def performer_request(db, job: Job, mv: MusicVideo, member: dict, i: int) -> Generation | None:
    """One picture of the performer in outfit i. None while the picture it starts from isn't there yet."""
    outfit = member["outfits"][i]["text"]
    pose = (f"Wearing {outfit}. Full length from head to shoes, standing relaxed, facing the camera, calm friendly face, plain "
            f"light grey background, even light. {svc.look_of(mv)}. One person only. No writing anywhere.")
    base = photo_of(db, mv, member)
    if base is None and i > 0:
        base = svc.finished(db, member["outfits"][0].get("gen"))
        if base is None:
            return None
    if base is None:
        ask = f"{member['name']}, {member['gender']}: {member['look']}. {pose}"
        return _queue(db, job, mv, svc.PERFORMER, member["id"], "image", ask, _picture_params(mv, 832, 1216, **_from_words(db, ask)))
    ask = (mn.ref_preamble([member["name"]]) + "Make a new picture of exactly this person: the same face, hair, skin tone, age "
           f"and build. {pose}")
    return _queue(db, job, mv, svc.PERFORMER, member["id"], "image", ask, _picture_params(
        mv, 832, 1216, reference_ids=[base.id], reference_labels=[member["name"]], model=mc.default_for("edit").id))


def outfit_of(mv: MusicVideo, member: dict, shot: dict) -> dict:
    # the richer clothes come out for the chorus, all through the video, so an outfit always belongs to a part
    chorus = mv.song["parts"][shot["part"]]["kind"] in CHORUS
    outfits = member["outfits"]
    return outfits[1] if chorus and len(outfits) > 1 else outfits[0]


# "they sway as the camera circles them" is about the camera; "she sings to the camera" isn't
_CAMERA = re.compile(r"(?:^|[,;.]\s*|\s+(?=(?:and|while|as)\s))(?:(?:and|while|as)\s+)?(?:the\s+|a\s+)?(?:(?:slow|smooth|gentle|steady)\s+)?"
                     r"camera\b[^.;]*", re.I)


def acted(shot: dict) -> str:
    """What the people do, without what the camera does: a still can't show a pan."""
    return _CAMERA.sub("", shot["action"]).strip(" .,;") or shot["scene"].strip(" .")


def picture_request(db, job: Job, mv: MusicVideo, shot: dict) -> Generation:
    story = mv.story
    w, h = lib.size_for_aspect(svc.settings_of(mv)["aspect"])
    look = svc.look_of(mv)
    old = svc.finished(db, shot.get("change_from"))
    if shot.get("change") and old is not None:
        ask = (f"Change this picture: {shot['change']} Keep everything else the same: the people, their faces and clothes, the "
               f"place, the framing and the look ({look}). No writing.")
        return _queue(db, job, mv, svc.SHOT, shot["id"], "image", ask, _picture_params(
            mv, w, h, reference_ids=[old.id], reference_labels=["the picture"], model=mc.default_for("edit").id))
    place = story["places"][shot["place"]]
    cast = [m for m in story["cast"] if m["id"] in shot["people"]]
    refs = [(m, outfit_of(mv, m, shot)) for m in cast]
    refs = [(m, o) for m, o in refs if svc.finished(db, o.get("gen"))]
    body = f"{shot['scene'].strip(' .')}. {SIZE[shot['size']]} The place: {place['name']}, {place['look'].strip(' .')}. {look}. No writing anywhere in the picture."
    if not refs:
        who = " ".join(f"{m['name']}: {m['look']}, wearing {outfit_of(mv, m, shot)['text']}." for m in cast)
        ask = f"{body} {who}" if cast else f"{body} Nobody in the picture."
        return _queue(db, job, mv, svc.SHOT, shot["id"], "image", ask, _picture_params(mv, w, h, **_from_words(db, ask)))
    names = [m["name"] for m, _ in refs]
    count = "exactly one person" if len(names) == 1 else f"exactly {len(names)} people, each only once"
    sing = ("Singing to the camera: the face turned to the lens, lips parted, the whole mouth clearly visible, no microphone "
            "or hand in front of it. " if shot["kind"] == "sing" else "")
    # without the movement they all stand to attention, the way they do in their reference picture
    moving = "" if shot["kind"] == "sing" else (f"Caught in the middle of this: {acted(shot)}. Weight and hands in motion, not posing, "
                                                "not standing straight at the camera. ")
    ask = (mn.ref_preamble(names) + f"Make a new film frame with {count} in it. Keep each one's face, hair, build and clothes the "
           f"same as in their picture, but not its pose. {sing}{moving}{body}")
    return _queue(db, job, mv, svc.SHOT, shot["id"], "image", ask, _picture_params(
        mv, w, h, reference_ids=[o["gen"] for _, o in refs], reference_labels=names, model=mc.default_for("edit").id))


def clip_frames(shot: dict, tail: int = 0) -> int:
    """The 8n+1 count that covers the shot, a little long so the cut never lands on a frozen frame."""
    need = shot["end"] - shot["start"] + tail + 2
    n = -(-(need - 1) // 8) * 8 + 1
    return max(MIN_FRAMES, min(MAX_FRAMES, n))


# measured on the first two videos: shots that closed in on a face or circled lost up to 80% of their detail by the cut
STEADY = ("The camera holds still, at the same distance from first to last. Faces stay evenly lit and everything stays in "
          "crisp focus.")


def clip_request(db, job: Job, mv: MusicVideo, shot: dict, tail: int = 0) -> Generation:
    st = svc.settings_of(mv)
    names = {m["id"]: m["name"] for m in mv.story["cast"]}
    who = [names[i] for i in shot["people"]]
    frames = clip_frames(shot, tail)
    params = _params(mv, first_frame_id=shot["picture"], aspect_ratio=st["aspect"], fps=FPS, num_frames=frames,
                     duration_s=round((frames - 1) / FPS, 3), smooth_motion=False, negative=CLIP_NEGATIVE,
                     model="ltx23_hq" if st["quality"] == "high" else "ltx23_distilled")
    if st["quality"] == "high":
        params["quality"] = "hq"
    if shot["kind"] == "sing":
        # the driver cuts the voice to this window itself, so the mouth starts on the shot's first frame
        params.update(speech_audio=str(listen.paths(mv)[1]), audio_start_s=round(shot["start"] / FPS, 4), lipsync=True,
                      lipsync_engine="ltx")
        people = " and ".join(who)
        ask = (f"{people} {'sing' if len(who) > 1 else 'sings'} the song with feeling, the mouth{'s' if len(who) > 1 else ''} moving "
               f"with every word, eyes alive, natural breathing. {acted(shot)}. One continuous shot. {STEADY}")
    else:
        quiet = "Nobody speaks, lips closed. " if who else ""
        if who:
            ask = f"{shot['scene'].strip(' .')}. {acted(shot)}. {quiet}One continuous shot, smooth natural movement. {STEADY}"
        else:
            ask = f"{shot['scene'].strip(' .')}. {shot['action'].strip(' .')}. One continuous shot, slow camera, everything in crisp focus."
    return _queue(db, job, mv, svc.SHOT, shot["id"], "video", ask, params)


# ---------------------------------------------------------------- a look at a finished picture

class ShotLook(BaseModel):
    people: int = 0
    has_writing: bool = False
    same_person_twice: bool = False


def looks_right(path: Path, shot: dict, tick=None) -> bool:
    """False for the faults worth another go: somebody missing, somebody extra up front, words, a doubled person. A
    picture nobody could look at stands."""
    s = get_settings()
    msgs = [{"role": "system", "content": "You check film frames before they are used. Answer only with JSON."},
            {"role": "user", "images": [image_b64(path)], "content":
                "people: how many people are clearly in the picture, not counting tiny far-away passers-by. has_writing: true if "
                "words or letters are laid over the picture; ordinary shop signs don't count. same_person_twice: true if one "
                'person appears twice. Answer as {"people": 0, "has_writing": false, "same_person_twice": false}.'}]
    try:
        look = chat_sync("vision", msgs, schema=ShotLook, temperature=0.0, max_tokens=80, timeout=s.vision_timeout_s, tick=tick,
                         keep_alive=s.vision_keep_alive).data
    except (LLMError, OSError) as e:
        log.warning("couldn't look at shot %s: %s", path.name, e)
        return True
    want = len(shot["people"])
    wrong = look.people != want if want else look.people > 2
    return not (wrong or look.has_writing or look.same_person_twice)
