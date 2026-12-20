"""Bulk "Who's in the picture": look first, then write a plain edit for that one picture.

An edit model can't follow "remove the man if there is one, otherwise...". So for a batch with a people rule,
each picture's job first asks the vision model who is in it (how many people, man or woman, where they stand,
how big), then this module writes a direct instruction for that picture alone, with no ifs in it:
"Remove the man on the right. Replace the background with plain solid white. Change the woman's outfit to...".

The rule (batch.options["people"]) says who to keep (a woman, a man, or whoever is largest), which one when
there are several (in front / left / right), the background and the new outfit. A picture with nobody to keep,
or with a child in it, fails with the reason, so it's set aside rather than edited wrongly.
"""
import logging
import re

from PIL import Image
from pydantic import BaseModel, Field, field_validator

from app.ads.vision import b64, vision_model
from app.config import get_settings
from app.limits import PROMPT_MAX
from app.llm import LLMError, chat_sync
from app.models import Generation
from app.services import generation_file

log = logging.getLogger("mixai.bulk")

KEEP = ("woman", "man", "largest")
WHICH = ("front", "left", "right")
BACKGROUNDS = {"white": "Replace the background with a plain solid white background",
               "grey": "Replace the background with a plain light grey studio background",
               "keep": ""}
# the people are real photos: new clothes, never fewer of them (no undressing a real person)
UNDRESS = re.compile(r"\b(nude|naked|topless|bottomless|lingerie|underwear|bra|panties|thong|bikini|swimsuit|"
                     r"see[- ]?through|sheer|transparent (?:top|dress|shirt)|undress\w*|strip\w*|bare (?:chest|breasts?))\b",
                     re.I)


def clean(raw) -> dict | None:
    """The batch's people rule, or None when it isn't on. Raises ValueError for words it won't take."""
    if not isinstance(raw, dict) or not raw.get("on"):
        return None
    words = lambda k, n=PROMPT_MAX: " ".join(str(raw.get(k) or "").split())[:n]  # noqa: E731
    rule = {"keep": raw.get("keep") if raw.get("keep") in KEEP else "woman",
            "which": raw.get("which") if raw.get("which") in WHICH else "front",
            "background": raw.get("background") if raw.get("background") in BACKGROUNDS else "white",
            "background_text": words("background_text", 300),
            "outfit": words("outfit", 400), "extra": words("extra", 600)}
    for k in ("outfit", "extra", "background_text"):
        if UNDRESS.search(rule[k]):
            raise ValueError("These are photos of real people: change their clothes, never take them off")
    return rule


class Person(BaseModel):
    gender: str = ""
    child: bool = False
    x: float = Field(0.5, description="centre of the person, 0 left .. 1 right")
    height: float = Field(0.5, description="how tall they stand in the picture, 0..1")

    @field_validator("gender", mode="before")
    @classmethod
    def _g(cls, v):
        v = str(v or "").strip().lower()
        if v.startswith(("wom", "fem", "girl", "lady")):
            return "woman"
        if v.startswith(("man", "male", "boy", "gent")):
            return "man"
        return "unknown"

    @field_validator("x", "height", mode="before")
    @classmethod
    def _unit(cls, v):
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return 0.5


class Seen(BaseModel):
    people: list[Person] = []


def messages(img: Image.Image) -> list[dict]:
    return [{"role": "system", "content": "You describe who is in a photo. Answer only with JSON."},
            {"role": "user", "content":
                "List every person you can see, including people partly visible or in the background. For each: "
                "gender (woman or man), child (true if they look under 18), x (the centre of the person from 0 = "
                "left edge to 1 = right edge) and height (how much of the picture's height they fill, 0 to 1). "
                'JSON: {"people": [{"gender": "woman", "child": false, "x": 0.3, "height": 0.8}]}. '
                'No people: {"people": []}.',
             "images": [b64(img)]}]


def look(path, tick=None) -> list[Person]:
    model = vision_model()
    if model is None:
        raise RuntimeError("No vision model is set up, so the picture can't be checked for people")
    with Image.open(path) as im:
        img = im.convert("RGB")
    try:
        res = chat_sync("vision", messages(img), schema=Seen, temperature=0.0, max_tokens=400,
                        timeout=get_settings().vision_timeout_s, model=model, tick=tick)
    except LLMError as e:
        raise RuntimeError(f"The people check didn't answer: {e}") from None
    return res.data.people


def _where(p: Person, others: list[Person]) -> str:
    if not others:
        return ""
    if p.x < 0.4:
        return " on the left"
    if p.x > 0.6:
        return " on the right"
    return " in the middle"


def _choose(rule: dict, people: list[Person]) -> Person:
    pool = people if rule["keep"] == "largest" else [p for p in people if p.gender == rule["keep"]]
    if not pool:
        raise RuntimeError(f"No {rule['keep']} in this picture to keep")
    if rule["which"] == "left":
        return min(pool, key=lambda p: p.x)
    if rule["which"] == "right":
        return max(pool, key=lambda p: p.x)
    return max(pool, key=lambda p: p.height)


def _named(people: list[Person]) -> str:
    """ "the man on the right", "the two women on the left", "the other people" """
    if len(people) == 1:
        p = people[0]
        return f"the {p.gender if p.gender != 'unknown' else 'person'}"
    genders = {p.gender for p in people}
    word = {"woman": "women", "man": "men"}.get(genders.pop(), "people") if len(genders) == 1 else "people"
    count = {2: "two", 3: "three", 4: "four"}.get(len(people), "other")
    return f"the {count} {word}" if count != "other" else f"the other {word}"


def build(rule: dict, people: list[Person], fix: bool = False) -> tuple[str, dict]:
    """The plain instruction for one picture, and what was seen (for the record). fix: the picture is an edit
    that failed its check, so only the removal is written, and the rest is kept as it is."""
    if not people:
        raise RuntimeError("No person found in this picture")
    if any(p.child for p in people):
        raise RuntimeError("A child is in this picture, so it's set aside")
    keep = _choose(rule, people)
    gone = [p for p in people if p is not keep]
    noun = keep.gender if keep.gender != "unknown" else "person"
    her = {"woman": "her", "man": "his"}.get(keep.gender, "their")
    steps = []
    if fix:
        if gone:
            named = [_named([p]) + _where(p, [keep]) for p in gone] if len(gone) <= 2 else [_named(gone)]
            steps.append("Remove " + " and ".join(named))
        else:
            # the look found nobody extra, but the check did: say it plainly
            steps.append(f"Keep only the one {noun} and remove everyone else")
        steps.append("Keep everything else in the picture exactly the same")
        text = ". ".join(s[0].upper() + s[1:] for s in steps) + "."
        return text, {"people": [p.model_dump() for p in people], "kept": people.index(keep)}
    if gone:
        # name each removed person by where they stand when that's clear, the group otherwise
        if len(gone) <= 2:
            for p in gone:
                steps.append(f"Remove the {p.gender if p.gender != 'unknown' else 'person'}{_where(p, [keep])}")
        else:
            steps.append(f"Remove {_named(gone)}, keeping only the {noun}{_where(keep, gone)}")
    if rule["background"] == "keep":
        if rule.get("background_text"):
            steps.append(f"Replace the background with {rule['background_text']}")
    else:
        steps.append(rule.get("background_text") and f"Replace the background with {rule['background_text']}"
                     or BACKGROUNDS[rule["background"]])
    who = f"the {noun}" if not gone else f"the remaining {noun}"
    if rule.get("outfit"):
        steps.append(f"Change {who}'s outfit to {rule['outfit']}")
    if rule.get("extra"):
        steps.append(rule["extra"].rstrip("."))
    steps.append(f"Keep {her} face, hair, body shape and pose exactly the same")
    text = ". ".join(s[0].upper() + s[1:] for s in steps if s) + "."
    seen = {"people": [p.model_dump() for p in people], "kept": people.index(keep)}
    return text, seen


def run_in_job(ctx, gen: Generation) -> None:
    """Before the edit: look at the source picture and write this picture's instruction. Committed, so a
    retry doesn't look again."""
    params = dict(gen.params or {})
    rule = params.get("bulk_people") or {}
    if rule.get("status") != "pending":
        return
    src_id = (params.get("reference_ids") or [None])[0]
    src = ctx.db.get(Generation, src_id) if src_id else None
    path = generation_file(src) if src is not None else None
    if path is None or not path.is_file():
        raise RuntimeError("The uploaded picture is missing")
    ctx.progress(0.01, "Checking who is in the picture")
    people = look(path, tick=lambda: ctx.progress(0.01, "Checking who is in the picture"))
    try:
        text, seen = build(rule, people, fix=bool(rule.get("fix")))
    except RuntimeError:
        gen.params = {**params, "bulk_people": {**rule, "status": "failed", "seen": [p.model_dump() for p in people]}}
        ctx.db.commit()
        raise
    gen.prompt = text
    params.update(instruction=text, user_prompt=text,
                  bulk_people={**rule, "status": "done", **seen, "prompt": text})
    gen.params = params
    ctx.db.commit()
