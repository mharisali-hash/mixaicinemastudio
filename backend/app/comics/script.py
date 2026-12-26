"""The story: an outline with its cast first, then the pages a few at a time, each following what came before."""
import logging
import re

from pydantic import BaseModel, Field

from app import aerab
from app.llm import chat_sync
from app.models import new_id

log = logging.getLogger("mixai.comics")

BATCH = 3  # pages asked for at once; more and the later ones come out thin
MAX_CAST, MAX_IN_PANEL, MAX_LINES = 4, 3, 3
LINE_CHARS = 180  # what an edited line may hold; the writer is asked for far less
SIDES = {"left": 0.25, "centre": 0.5, "center": 0.5, "middle": 0.5, "right": 0.75}

# what the lettering fonts can draw
LANGUAGES = {"en": "English", "ur": "Urdu", "ur-latn": "Roman Urdu", "ar": "Arabic", "fa": "Persian", "ps": "Pashto",
             "sd": "Sindhi", "pnb": "Punjabi (Shahmukhi)", "tr": "Turkish", "id": "Indonesian", "ms": "Malay",
             "fr": "French", "es": "Spanish", "pt": "Portuguese", "de": "German", "it": "Italian", "nl": "Dutch",
             "sv": "Swedish"}


class CastDraft(BaseModel):
    name: str = ""
    look: str = ""


class ComicOutline(BaseModel):
    title: str = ""
    place: str = ""
    cover: str = ""
    cast: list[CastDraft] = Field(default_factory=list)
    pages: list[str] = Field(default_factory=list)


class LineDraft(BaseModel):
    kind: str = "speech"
    who: str = ""
    text: str = ""


class InPanel(BaseModel):
    name: str = ""
    side: str = "centre"


class PanelDraft(BaseModel):
    scene: str = ""
    shot: str = "medium"
    people: list[InPanel] = Field(default_factory=list)
    lines: list[LineDraft] = Field(default_factory=list)


class PageDraft(BaseModel):
    panels: list[PanelDraft] = Field(default_factory=list)


class ComicPages(BaseModel):
    pages: list[PageDraft] = Field(default_factory=list)


SYSTEM = ("You write and break down comic books: clear stories told in pictures, with short natural dialogue. "
          "The books are for a general audience. Answer only with JSON.")


def _brief(st: dict, language: str) -> str:
    bits = [f"The idea:\n---\n{st.get('idea') or ''}\n---" if st.get("idea") else ""]
    if st.get("script"):
        bits.append("The author's own script. Follow it closely and keep its dialogue word for word:\n---\n"
                    f"{st['script'][:12000]}\n---")
    if st.get("title"):
        bits.append(f"The title is: {st['title']}")
    bits.append(f"All words the reader sees (title, captions, dialogue, sound effects) are in "
                f"{LANGUAGES.get(language, language)}. Everything else is in English.")
    return "\n\n".join(b for b in bits if b)


def outline_messages(st: dict, language: str, cast: list[dict], n_pages: int) -> list[dict]:
    known = "\n".join(f"- {c['name']}: {c['look']}" for c in cast)
    parts = [_brief(st, language)]
    if known:
        parts.append("These characters are already drawn. Use them as the main characters with exactly these names, "
                     f"and list them first in the cast:\n{known}")
    parts.append(f"""Plan the book:
- title: short and catchy.
- cast: 1 to {MAX_CAST} characters who matter. name: a short name. look: 25 to 40 words that an artist can draw the same
  way every time: age, build, skin, hair, face, exact clothes and their colours, one thing that sets them apart.
  Robots, animals and creatures are described just as exactly.
- place: the main setting in one sentence.
- cover: one striking picture for the cover, in one sentence.
- pages: exactly {n_pages} entries, one or two sentences each: what happens on that page. The first sets the scene
  and the problem, the middle builds, the last one resolves it with a satisfying ending or a joke.""")
    parts.append('Answer as {"title": "...", "place": "...", "cover": "...", "cast": [{"name": "...", "look": "..."}], '
                 '"pages": ["..."]}.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


def pages_messages(st: dict, language: str, story: dict, first: int, count: int, last_words: str) -> list[dict]:
    cast = "\n".join(f"- {c['name']}: {c['look']}" for c in story["cast"])
    plan = "\n".join(f"Page {i}: {p}" for i, p in enumerate(story["plan"], 1))
    total = len(story["plan"])
    parts = [_brief(st, language), f"The book is called {story['title']}. The place: {story['place']}",
             f"The cast:\n{cast}", f"The whole plan:\n{plan}"]
    if last_words:
        parts.append(f"The page before ended with: {last_words}")
    parts.append(f"""Now break down pages {first} to {first + count - 1} of {total}, exactly {count} page(s), 3 to 6 panels each.
Vary the number of panels. For each panel:
- scene: 20 to 45 words in English, what the picture shows: who does what, their expression, the place, the light. Only
  things that can be seen. Never mention speech bubbles, captions or written words.
- shot: wide, medium, close or detail. Start a new place with a wide shot, and vary them.
- people: the cast members visible in it (at most {MAX_IN_PANEL}), by name, each with side: left, centre or right. Two
  people talking stand on different sides; the one who speaks first stands {"right" if is_rtl(language) else "left"}.
- lines: 0 to {MAX_LINES}, in reading order. kind: speech, thought, shout, caption (the narrator: a time, a place, a jump)
  or sfx (one loud word). who: the cast name, empty for caption and sfx. text: at most 16 words, and usually under 10.
  Some panels need no words. Don't describe in a caption what the picture already shows.""")
    parts.append('Answer as {"pages": [{"panels": [{"scene": "...", "shot": "...", "people": [{"name": "...", '
                 '"side": "left"}], "lines": [{"kind": "speech", "who": "...", "text": "..."}]}]}]}.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


def is_rtl(language: str) -> bool:
    return language in aerab.ARABIC_SCRIPT_LANGS


def _tidy(text: str, limit: int) -> str:
    text = " ".join((text or "").split()).strip(" \"“”«»")
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:-، ") + "…"


def write_outline(st: dict, language: str, cast: list[dict], n_pages: int, tick=None) -> dict:
    """{title, place, cover, cast, plan}; the given characters come first and keep their own ids and looks."""
    data = chat_sync("creative", outline_messages(st, language, cast, n_pages), schema=ComicOutline, think=False,
                     temperature=0.8, max_tokens=1200 + 90 * n_pages, tick=tick).data
    out = list(cast)
    names = {c["name"].casefold() for c in cast}
    for c in data.cast:
        name = _tidy(c.name, 40)
        if name and name.casefold() not in names and len(out) < MAX_CAST:
            names.add(name.casefold())
            out.append({"id": new_id()[:8], "name": name, "look": _tidy(c.look, 400) or name, "character_id": None})
    plan = [_tidy(p, 400) for p in data.pages if p.strip()][:n_pages]
    if not plan:
        raise ValueError("The writer didn't come up with a story; try again or say a little more in the idea")
    while len(plan) < n_pages:
        plan.append("The story carries on from the page before.")
    return {"title": _tidy(st.get("title") or data.title, 120), "place": _tidy(data.place, 400),
            "cover": _tidy(data.cover, 400), "cast": out, "plan": plan}


def _cast_id(name: str, cast: list[dict]) -> str | None:
    key = re.sub(r"\W+", " ", name or "").strip().casefold()
    if not key:
        return None
    for c in cast:
        if c["name"].casefold() == key:
            return c["id"]
    # "Old Rahim" for Rahim, "Zara (thinking)" for Zara
    words = set(key.split())
    return next((c["id"] for c in cast if words & set(c["name"].casefold().split())), None)


def new_line(kind: str, who: str | None, text: str) -> dict:
    from app.comics.lettering import KINDS

    kind = kind.strip().lower()
    kind = kind if kind in KINDS else "speech"
    return {"id": new_id()[:8], "kind": kind, "who": None if kind in ("caption", "sfx") else who, "text": text,
            "x": None, "y": None}


def new_panel(d: PanelDraft, cast: list[dict]) -> dict:
    people, sides = [], {}
    for p in d.people:
        cid = _cast_id(p.name, cast)
        if cid and cid not in people and len(people) < MAX_IN_PANEL:
            people.append(cid)
            sides[cid] = SIDES.get(p.side.strip().lower(), 0.5)
    lines = [new_line(ln.kind, _cast_id(ln.who, cast), _tidy(ln.text, 140)) for ln in d.lines if ln.text.strip()]
    return {"id": new_id()[:8], "scene": _tidy(d.scene, 600), "shot": d.shot.strip().lower()[:12] or "medium",
            "cast": people, "sides": sides, "lines": lines[:MAX_LINES], "gen": None, "tries": 0, "error": None,
            "heads": None}


def last_words(page: dict | None) -> str:
    if not page:
        return ""
    p = page["panels"][-1]
    return " ".join([p["scene"], *(ln["text"] for ln in p["lines"])])[:500]


def write_pages(st: dict, language: str, story: dict, first: int, count: int, before: dict | None, tick=None) -> list[list[dict]]:
    """The panels of `count` pages from page `first` (1-based) on."""
    from app.comics.layouts import MAX_PANELS

    got: list[list[dict]] = []
    for _ in range(2):
        data = chat_sync("creative", pages_messages(st, language, story, first, count, last_words(before)),
                         schema=ComicPages, think=False, temperature=0.7, max_tokens=700 + 1500 * count, tick=tick).data
        got = [[new_panel(d, story["cast"]) for d in pg.panels[:MAX_PANELS] if d.scene.strip()] for pg in data.pages[:count]]
        if len(got) == count and all(got):
            break
        log.warning("comic pages %d-%d came back as %s", first, first + count - 1, [len(p) for p in got])
    if len(got) < count or not all(got):
        raise ValueError(f"The writer left out part of pages {first} to {first + count - 1}; try again")
    if is_rtl(language):
        lines = [ln for pg in got for p in pg for ln in p["lines"]]
        for ln, text in zip(lines, aerab.finish_lines_sync([ln["text"] for ln in lines], language, tick, "comic")):
            ln["text"] = text
    return got
