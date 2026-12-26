"""A look at a finished panel: whose head is where, so balloons stay off faces and tails find their speaker."""
import logging
from pathlib import Path

from pydantic import BaseModel, Field

from app.config import get_settings
from app.llm import LLMError, chat_sync
from app.vision import image_b64

log = logging.getLogger("mixai.comics")


class HeadBox(BaseModel):
    name: str = ""
    left: float = 0
    top: float = 0
    right: float = 0
    bottom: float = 0


class PanelLook(BaseModel):
    heads: list[HeadBox] = Field(default_factory=list)
    has_writing: bool = False


def ask(path: Path, cast: list[dict], tick=None) -> PanelLook | None:
    who = "; ".join(f"{m['name']}: {m['look'][:160]}" for m in cast) or "nobody in particular"
    msgs = [{"role": "system", "content": "You mark up comic panels for the letterer. Answer only with JSON."},
            {"role": "user", "images": [image_b64(path)], "content":
                f"The characters who may be in this panel: {who}.\nheads: one entry for every head or face in the "
                "picture, the character's name (empty if it's somebody else), and the head's box with left, top, right "
                "and bottom from 0 to 1000, where 0,0 is the picture's top left corner and 1000,1000 its bottom right.\n"
                "has_writing: true if the picture has speech bubbles, captions or large lettering drawn over it; ordinary "
                'shop signs don\'t count.\nAnswer as {"heads": [{"name": "...", "left": 0, "top": 0, "right": 0, '
                '"bottom": 0}], "has_writing": false}.'}]
    s = get_settings()
    try:
        return chat_sync("vision", msgs, schema=PanelLook, temperature=0.0, max_tokens=500, timeout=s.vision_timeout_s,
                         tick=tick, keep_alive=s.vision_keep_alive).data
    except (LLMError, OSError) as e:
        log.warning("couldn't look at panel %s: %s", path.name, e)
        return None


def heads_of(look: PanelLook | None, cast: list[dict], sides: dict) -> list[dict]:
    """The usable boxes. A name nobody has, or one used twice, is settled by who stands on which side."""
    out = []
    for b in (look.heads if look else [])[:8]:
        x, y, w, h = b.left / 1000, b.top / 1000, (b.right - b.left) / 1000, (b.bottom - b.top) / 1000
        if x < -0.01 or y < -0.01 or x + w > 1.01 or y + h > 1.01 or not (0.015 < w < 0.75) or not (0.015 < h < 0.8):
            continue
        name = b.name.strip().casefold()
        who = next((m["id"] for m in cast if name and m["name"].casefold() == name), None)
        if who and any(q["who"] == who for q in out):
            who = None
        out.append({"who": who, "x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)})
    left = [m["id"] for m in cast if not any(q["who"] == m["id"] for q in out)]
    free = [q for q in out if q["who"] is None]
    if left and len(left) == len(free):
        left.sort(key=lambda i: sides.get(i, 0.5))
        for who, q in zip(left, sorted(free, key=lambda q: q["x"])):
            q["who"] = who
    return out
