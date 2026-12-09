"""Start + end image videos: keep the start picture's person through the whole clip.

LTX gets the start picture as frame 1 and the end picture as a guide on the last frame, but the prompt only
says what happens ("she walks to the window and sits down"). With nothing in the words tying the middle of
the clip to the person in the pictures, it often just dissolves from one picture into the other. So before the
render the vision model looks at both pictures, and the prompt becomes one continuous shot: who this is (face,
hair, clothes), how the clip opens, the person's own actions word for word, and how it ends.

Never fatal: no vision model, or a bad answer, and the clip renders on the prompt as it was.
"""
import logging

from PIL import Image
from pydantic import BaseModel, field_validator

from app.ads.vision import b64, vision_model
from app.config import get_settings
from app.llm import LLMError, chat_sync
from app.models import Generation
from app.services import generation_file

log = logging.getLogger("mixai.video")


def _line(v) -> str:
    return " ".join(str(v or "").split()).strip().rstrip(".")[:400]


class Journey(BaseModel):
    subject: str = ""
    start: str = ""
    end: str = ""
    alone: bool = False

    _t = field_validator("subject", "start", "end", mode="before")(lambda cls, v: _line(v))


def messages(first: Image.Image, last: Image.Image, action: str) -> list[dict]:
    text = (
        "Picture 1 is the first frame of a video and picture 2 is its last frame. Between them, this happens:\n"
        f"{action.strip()[:1500]}\n\n"
        "Write three short English phrases for a video model:\n"
        "subject: the main person in picture 1 so they can't be mistaken for anyone else: apparent gender and "
        "age, face, hair, skin tone, build, and every item of clothing with its colour. No names.\n"
        "start: where they are and what they are doing in picture 1, and the setting.\n"
        "end: their pose, position and the framing in picture 2, as the same person finishing the action.\n"
        "alone: true when this person is the only one in both pictures.\n"
        'Reply as JSON {"subject": "...", "start": "...", "end": "...", "alone": true}.'
    )
    return [{"role": "system", "content": "You describe film frames for a video model. Answer only with JSON."},
            {"role": "user", "content": text, "images": [b64(first), b64(last)]}]


def compose(prompt: str, j: Journey) -> str:
    """One continuous shot: the person, the opening, the user's words untouched, the ending."""
    lead = f"One continuous shot of the same person throughout: {j.subject}. It opens on {j.start}."
    tail = f"The same person, unchanged, ends the shot like this: {j.end}."
    if j.alone:
        # without it LTX sometimes walks a helper in to do part of the action (a cup put down for her, 9 Dec)
        tail += " They are alone: no one else enters or appears at any point."
    return f"{lead} {prompt.strip()} {tail}"


def _picture(db, gen_id: str | None) -> Image.Image | None:
    g = db.get(Generation, gen_id) if gen_id else None
    path = generation_file(g) if g is not None else None
    if path is None or not path.exists():
        return None
    with Image.open(path) as im:
        return im.convert("RGB")


def run_in_job(ctx, gen) -> None:
    params = dict(gen.params or {})
    state = params.get("journey") or {}
    if state.get("status") != "pending":
        return
    ctx.progress(0.01, "Looking at the start and end pictures")
    done = {"status": "skipped"}
    try:
        first, last = _picture(ctx.db, params.get("first_frame_id")), _picture(ctx.db, params.get("last_frame_id"))
        model = vision_model() if first is not None and last is not None else None
        if model is None:
            done["why"] = "no pictures or no vision model"
        else:
            action = params.get("enhanced_prompt") or params.get("user_prompt") or gen.prompt or ""
            res = chat_sync("vision", messages(first, last, action), schema=Journey, temperature=0.2,
                            max_tokens=500, timeout=get_settings().vision_timeout_s, model=model,
                            tick=lambda: ctx.progress(0.01, "Looking at the start and end pictures"))
            j: Journey = res.data
            if j.subject and j.end:
                gen.prompt = compose(gen.prompt or "", j)
                done = {"status": "done", **j.model_dump()}
            else:
                done["why"] = "empty answer"
    except (LLMError, OSError) as e:
        log.warning("generation %s: couldn't read the start and end pictures (%s)", gen.id, e)
        done["why"] = str(e)[:200]
    gen.params = {**params, "journey": done}
    ctx.db.commit()
