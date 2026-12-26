"""What the picture models are asked for: one reference per character, then every panel drawn from those."""
from app import library as lib
from app import mentions as mn
from app import models_catalog as mc
from app import rights
from app.comics import layouts as lo
from app.comics import service as svc
from app.comics.script import MAX_IN_PANEL
from app.content_policy import SAFE_NEGATIVE
from app.models import Character, Comic, Generation, Job
from app.services import enqueue_generation

# a long book waits behind people's single pictures, and ahead of the admin's bulk runs
PRIORITY = -10
NEGATIVE = ("text, letters, words, speech bubble, speech balloon, caption box, sound effect lettering, watermark, "
            "signature, logo, panel border, multiple panels, page layout, extra people, deformed hands, blurry, "
            + SAFE_NEGATIVE)
NO_WORDS = ("A single full-frame illustration with no writing of any kind, no speech bubbles and no panel borders.")
SHOTS = {"wide": "Wide shot showing the whole place, people small to medium in the frame.",
         "medium": "Medium shot, people from the waist up.",
         "close": "Close-up on the face and expression, head and shoulders.",
         "detail": "Close detail shot of the object or action."}
PLACE = {0.25: "on the left", 0.5: "in the centre", 0.75: "on the right"}


def style_of(c: Comic) -> str:
    return svc.STYLES[svc.settings_of(c)["style"]][1]


def _params(c: Comic, w: int, h: int, **more) -> dict:
    return {"width": w, "height": h, "negative": NEGATIVE, "comic": c.id,
            "created_by": {"user_id": c.created_by, "flow": "comics"}, **more}


def _queue(db, job: Job, c: Comic, target: str, target_id: str, prompt: str, params: dict) -> Generation:
    prompt = " ".join(prompt.split())
    g = enqueue_generation(db, workspace_id=c.workspace_id, project_id=None, target_type=target, target_id=target_id,
                           kind="image", prompt=prompt, params={**params, "user_prompt": prompt})
    child = db.get(Job, g.job_id)
    child.priority = PRIORITY
    child.payload = {**(child.payload or {}), "parent_job_id": job.id}
    return g


def _drawn_from_words(db, prompt: str) -> dict:
    m, chosen = rights.choose(db, mc.default_for("image").id, "image", prompt)
    return {"model": m.id, **chosen}


def character_picture(db, c: Comic, character_id: str) -> Generation | None:
    from app.character_sheet import panel_generation
    from app.storyboard import approved

    ch = db.get(Character, character_id)
    if ch is None or ch.workspace_id != c.workspace_id:
        return None
    g = approved(db, "character", ch.id, "portrait") or panel_generation(db, ch.id, "front")
    return g if g is not None and g.file_path else None


def cast_request(db, job: Job, c: Comic, member: dict) -> Generation:
    """One picture of the character in the book's style, head to toe, for every panel to copy."""
    ask = (f"Full-length character design of {member['name']}: {member['look']} Standing, relaxed pose, facing the "
           f"viewer, the whole figure from head to shoes in the frame, plain light background. {style_of(c)}. {NO_WORDS}")
    ref = character_picture(db, c, member["character_id"]) if member.get("character_id") else None
    if ref is not None:
        params = _params(c, 832, 1216, reference_ids=[ref.id], reference_labels=[member["name"]],
                         model=mc.default_for("edit").id)
        prompt = (mn.ref_preamble([member["name"]]) + "Redraw this person as a comic character: keep the face, hair, "
                  f"skin tone and clothes recognisably the same. {ask}")
    else:
        params, prompt = _params(c, 832, 1216, **_drawn_from_words(db, ask)), ask
    return _queue(db, job, c, svc.CAST, member["id"], prompt, params)


def _drawn_cast(c: Comic, panel: dict) -> list[dict]:
    cast = [m for m in (c.story or {}).get("cast") or [] if m["id"] in panel["cast"]][:MAX_IN_PANEL]
    return [m for m in cast if m.get("gen")]


def is_empty_scene(c: Comic, panel: dict) -> bool:
    """Drawn from words by the picture model; every other panel goes to the edit model."""
    return not panel.get("change") and not _drawn_cast(c, panel)


def panel_request(db, job: Job, c: Comic, page: dict, panel: dict) -> Generation:
    story = c.story or {}
    box = svc.panel_box(c, page, panel)
    w, h = lo.art_size(box, svc.settings_of(c)["size"])
    old = db.get(Generation, panel.get("change_from") or "")
    if old is not None and panel.get("change"):
        params = _params(c, w, h, reference_ids=[old.id], reference_labels=["the panel"],
                         model=mc.default_for("edit").id)
        prompt = (f"Change this comic panel: {panel['change']} Keep everything else the same: the characters, their "
                  f"faces and clothes, the place, the framing and the drawing style ({style_of(c)}). {NO_WORDS}")
        return _queue(db, job, c, svc.PANEL, panel["id"], prompt, params)
    cast = [m for m in story.get("cast") or [] if m["id"] in panel["cast"]][:MAX_IN_PANEL]
    who = _drawn_cast(c, panel)
    sides = panel.get("sides") or {}
    stand = " ".join(f"{m['name']} is {PLACE.get(sides.get(m['id']), 'in the scene')}." for m in cast) if len(cast) > 1 else ""
    looks = " ".join(f"{m['name']}: {m['look']}" for m in cast)
    # room for the balloons, asked for only where there will be any
    room = ("Leave calm, uncluttered space in the upper part of the picture, above the heads."
            if panel["lines"] or page["kind"] == "cover" else "")
    shot = "Dramatic comic book cover composition." if page["kind"] == "cover" else SHOTS.get(panel["shot"], SHOTS["medium"])
    body = f"{panel['scene']} {stand} {shot} The place: {story.get('place') or ''} {room}"
    if who:
        names = [m["name"] for m in who]
        params = _params(c, w, h, reference_ids=[m["gen"] for m in who], reference_labels=names,
                         model=mc.default_for("edit").id)
        prompt = (mn.ref_preamble(names) + "Draw a new comic panel with exactly these characters: keep each one's face, "
                  f"hair, clothes and colours the same as in their picture, in a new pose for the scene. "
                  f"Each of them appears only once in the picture. {body} "
                  f"{looks} {style_of(c)}. {NO_WORDS}")
    else:
        prompt = f"{body} {looks} {style_of(c)}. {NO_WORDS}"
        params = _params(c, w, h, **_drawn_from_words(db, prompt))
    return _queue(db, job, c, svc.PANEL, panel["id"], prompt, params)


def saved_cast(db, c: Comic) -> list[dict]:
    """The Character Studio people picked for the book, as cast members."""
    from app.models import new_id

    out = []
    for cid in svc.settings_of(c)["character_ids"]:
        ch = db.get(Character, cid)
        if ch is not None and ch.workspace_id == c.workspace_id:
            look = " ".join((ch.description or ch.name).split())[:400]
            out.append({"id": new_id()[:8], "name": lib.short_title(ch.name, 3)[:40], "look": look, "character_id": ch.id})
    return out
