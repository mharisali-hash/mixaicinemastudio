"""The story of the video and what every shot shows. The cuts and who is in each shot are settled before this
(app.music_video.cuts); the writer only says where, what and how."""
import logging
import re
from pathlib import Path

from pydantic import BaseModel, Field

from app import content_policy as cp
from app.config import get_settings
from app.llm import LLMError, chat_sync, film
from app.models import new_id
from app.vision import image_b64

log = logging.getLogger("mixai.music_video")

BATCH = 8  # shots asked for at once; with more the later ones come out thin
MAX_PLACES = 5
ADULT = 20

SYSTEM = ("You direct music videos for songs from every tradition, Pakistani and Indian film songs above all: strong "
          "simple stories, real feeling, beautiful places. Every video is for a family audience. Answer only with JSON.")

ROMANCE = ("They are a young couple in love, both adults, shown the way classic film songs do it: long looks, shy smiles, "
           "holding hands, walking close, dancing, sharing an umbrella in the rain, running to each other, a warm embrace, "
           "missing each other. Never kissing, never a bed or bedroom, never undressing.")
FRIENDS = ("They are {tie}. Warm and playful, nothing romantic between them: laughing, helping, dancing side by side, "
           "remembering old times.")

_DEVOTIONAL = re.compile(r"\b(na+t|hamd|nasheed|durood|darood|rasool\w*|rasul\w*|nabi|mustafa|madin[ae]h?|kalma|manqabat|"
                         r"noha|marsiya|bhajan|hymn|worship)\b|نعت|حمد|مدین|رسول|مصطف|ﷺ|نوحہ|منقبت", re.I)
_CHILDREN = re.compile(r"\b(nursery|lullaby|kids?'? song|children'?s song|rhyme|abc|bachon)\b|بچوں|لوری", re.I)
_TOO_FAR = re.compile(r"\b(kiss\w*|make love|making love|bed(room|sheet)?s?|lingerie|bikini|swimsuit|underwear|shirtless|naked|"
                      r"nude|undress\w*|topless|sensual\w*|seductive\w*|cleavage)\b", re.I)
# the picture rules read "girl" and "boy" as children, and so might the picture model
_GROWN = ((re.compile(r"\bgirls\b", re.I), "young women"), (re.compile(r"\bgirl\b", re.I), "young woman"),
          (re.compile(r"\bboys\b", re.I), "young men"), (re.compile(r"\bboy\b", re.I), "young man"))


class PlaceDraft(BaseModel):
    name: str = ""
    look: str = ""


class PerformerDraft(BaseModel):
    name: str = ""
    gender: str = ""
    look: str = ""
    outfit: str = ""
    second_outfit: str = ""


class VideoStory(BaseModel):
    title: str = ""
    kind: str = "other"  # love, sad, celebration, friendship, children, devotional, other
    theme: str = ""
    tie: str = ""
    performers: list[PerformerDraft] = Field(default_factory=list)
    places: list[PlaceDraft] = Field(default_factory=list)
    beats: list[str] = Field(default_factory=list)


class ShotDraft(BaseModel):
    shot: int = 0
    place: int = 1
    size: str = "medium"
    scene: str = ""
    action: str = ""


class ShotList(BaseModel):
    shots: list[ShotDraft] = Field(default_factory=list)


class PersonLook(BaseModel):
    people: int = 0
    gender: str = ""
    apparent_age: int = 0
    look: str = ""


def write(messages: list[dict], schema, max_tokens: int, tick=None):
    kw = {"schema": schema, "think": False, "temperature": 0.8, "max_tokens": max_tokens, "tick": tick,
          **film.overrides(film.film_model(), "creative")}

    def call(msgs, **k):
        return chat_sync("creative", msgs, **k)
    try:
        return call(messages, **kw).data
    except LLMError as e:
        return film.retry_json(call, messages, kw, e).data


def see_person(path: Path, tick=None) -> PersonLook | None:
    """Who is in a performer's photo: what they look like, and whether they are grown up."""
    msgs = [{"role": "system", "content": "You describe people for a costume department. Answer only with JSON."},
            {"role": "user", "images": [image_b64(path)], "content":
                "people: how many people are clearly visible. Then for the main one: gender: man or woman; apparent_age in "
                "years, your honest best guess; look: 20 to 30 words on build, skin tone, hair, face and beard. Not the "
                'clothes, no name. Answer as {"people": 1, "gender": "...", "apparent_age": 0, "look": "..."}.'}]
    s = get_settings()
    try:
        return chat_sync("vision", msgs, schema=PersonLook, temperature=0.0, max_tokens=200, timeout=s.vision_timeout_s,
                         tick=tick, keep_alive=s.vision_keep_alive).data
    except (LLMError, OSError) as e:
        log.warning("couldn't look at %s: %s", path.name, e)
        return None


# ---------------------------------------------------------------- what kind of song

def song_mood(text: str) -> str | None:
    return "devotional" if _DEVOTIONAL.search(text or "") else "children" if _CHILDREN.search(text or "") else None


def grown(text: str) -> str:
    for rx, to in _GROWN:
        text = rx.sub(to, text)
    return text


# the joining is ours: a shot that fades by itself leaves a hole in the middle of the song
_FADE = re.compile(r"[,;]?\s*(?:(?:and|while|as)\s+)?(?:(?:the|a)\s+)?(?:(?:camera|screen|picture|shot|scene|image)\s+)?"
                   r"(?:(?:slowly|gently|softly)\s+)*(?:fad\w+\s+(?:to\s+(?:black|white)|out)|cuts?\s+to|dissolv\w+\s+(?:to|into))\b[^.;,]*", re.I)
_SINGS = ((re.compile(r"\bsings\b", re.I), "sways"), (re.compile(r"\bsinging\b", re.I), "swaying"), (re.compile(r"\bsing\b", re.I), "sway"))


def playable(text: str, kind: str) -> str:
    """Only the singing shots follow the voice; a mouth moving in any other is plainly out of time."""
    text = _FADE.sub("", text).strip(" ,;")
    if kind != "sing":
        for rx, to in _SINGS:
            text = rx.sub(to, text)
    return text


def clean(text: str, most: int = 600) -> str:
    return " ".join((text or "").split())[:most]


def modest(text: str) -> bool:
    return not _TOO_FAR.search(text) and not cp.sexual_words(text) and not cp.revered_words(text)


# ---------------------------------------------------------------- the story

def _lyric_sheet(song: dict) -> str:
    rows, lines = [], song["lines"]
    for i, p in enumerate(song["parts"]):
        inside = [ln for ln in lines if p["start"] <= (ln["start"] + ln["end"]) / 2 < p["end"]]
        rows.append(f"Part {i + 1}, {p['kind']}, {p['start']:.0f}-{p['end']:.0f} s, energy {p.get('level', 'mid')}"
                    + ("" if inside else ": music only"))
        rows += [f"  ({ln['voice']}) {ln['text']}" for ln in inside]
    return "\n".join(rows)[:7000]


def story_messages(st: dict, song: dict, cast: list[dict], romance: bool, mood: str | None, looks: str) -> list[dict]:
    voices = {ln["voice"] for ln in song["lines"]}
    parts = [f"The song, {song['duration_s']:.0f} seconds. (him), (her) or (both) says whose voice sings a line:\n{_lyric_sheet(song)}"]
    if st.get("idea"):
        parts.append(f"What the client wants to see. Follow it closely:\n---\n{st['idea'][:4000]}\n---")
    if cast:
        parts.append("The performers are cast already. Use exactly these, in this order, with these names, and no others:\n"
                     + "\n".join(f"- {m['name']}, {m['gender'] or 'person'}: {m.get('look') or 'as in their photo'}" for m in cast))
    elif mood == "devotional":
        parts.append("Nobody is seen in this video: performers is an empty list. It is told with places, light, sky, water, "
                     "doors and empty courtyards.")
    else:
        want = "one man and one woman" if romance and len(voices & {"him", "her", "both"}) != 1 or "both" in voices \
            else "one or two people who fit the song; two when it is about love or friendship"
        parts.append(f"Invent the performers: {want}. All are adults between 22 and 32.")
    if mood == "devotional":
        parts.append("This is a devotional song. Never show or describe a Prophet or any revered figure, and no romance.")
    elif mood == "children":
        parts.append("This is a children's song: bright, funny, gentle. No romance.")
    elif romance:
        parts.append(f"When the song is about love and there are two performers: {ROMANCE}")
    else:
        parts.append("No romance of any kind in this video. Tell it as a story of friendship, family or a dream.")
    parts.append(f"""The look: {looks}.
Plan the video:
- title: the song's name if the words give one, else a short one.
- kind: love, sad, celebration, friendship, children, devotional or other.
- theme: one sentence: what it is about and how it ends.
- tie: what the performers are to each other, in a few words.
- performers: name; gender: man or woman; look: 25 to 35 words an artist can draw the same way every time (age, build,
  skin, hair, face), without clothes; outfit: exact clothes and colours for the verses; second_outfit: richer clothes in
  colours that suit it for the choruses. All clothes are modest and fit the culture of the song.
- places: 2 to {MAX_PLACES} different places that suit the words, each with a short name and a look of 15 to 25 words: what is
  there, the light, the weather, the colours.
- beats: exactly {len(song['parts'])} entries, one for each part of the song: what happens in the story there. It must follow
  the words, build from the first part to the last, and give the two of them something to do with each other.""")
    parts.append('Answer as {"title": "...", "kind": "...", "theme": "...", "tie": "...", "performers": [{"name": "...", "gender": '
                 '"...", "look": "...", "outfit": "...", "second_outfit": "..."}], "places": [{"name": "...", "look": "..."}], '
                 '"beats": ["..."]}.')
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


def write_story(st: dict, song: dict, cast: list[dict], romance: bool, mood: str | None, looks: str, tick=None) -> dict:
    d = write(story_messages(st, song, cast, romance, mood, looks), VideoStory, 2600, tick)
    kind = d.kind.strip().lower()
    mood = mood or (kind if kind in ("devotional", "children") else None)
    romance = romance and mood is None
    people = []
    drafts = [p for p in d.performers if p.name.strip() or p.look.strip()]
    if cast:
        for i, m in enumerate(cast):
            p = next((p for p in drafts if p.name.strip().casefold() == m["name"].casefold()), drafts[i] if i < len(drafts) else PerformerDraft())
            people.append({**m, "outfits": _outfits(p)})
    elif mood != "devotional":
        for p in drafts[:2] or [PerformerDraft(name="Aly", gender="man", look="a man of 26, slim, short dark hair, light beard")]:
            gender = "woman" if p.gender.strip().lower().startswith(("w", "f")) else "man"
            people.append({"id": new_id()[:8], "name": clean(p.name, 40) or ("Sara" if gender == "woman" else "Aly"),
                           "gender": gender, "look": grown(clean(p.look, 400)), "voice": "auto", "outfits": _outfits(p)})
    places = [{"name": clean(p.name, 60) or f"Place {i}", "look": clean(p.look, 300)}
              for i, p in enumerate(d.places[:MAX_PLACES], 1) if p.look.strip() or p.name.strip()]
    beats = [clean(b, 400) for b in d.beats][:len(song["parts"])]
    return {"title": clean(d.title, 120), "kind": kind, "mood": mood, "romance": romance and len(people) == 2,
            "theme": clean(d.theme, 400), "tie": clean(d.tie, 120) or "close friends", "cast": people,
            "places": places or [{"name": "Open air", "look": "a wide open place at golden hour, soft wind, long light"}],
            "beats": beats + [beats[-1] if beats else ""] * (len(song["parts"]) - len(beats))}


def _outfits(p: PerformerDraft) -> list[dict]:
    first = clean(p.outfit, 250) or "simple elegant everyday clothes in calm colours"
    second = clean(p.second_outfit, 250)
    safe = [t if modest(t) else "elegant modest clothes in rich colours" for t in (first, second) if t]
    return [{"text": t, "gen": None, "tries": 0} for t in dict.fromkeys(safe)]


def settle_voices(cast: list[dict], lines: list[dict]) -> None:
    """Whose lines each performer sings, where the person making the video left it to us."""
    heard = {ln["voice"] for ln in lines}
    left = [m for m in cast if m["voice"] == "auto"]
    for m in left:
        mine = "her" if m["gender"] == "woman" else "him"
        if len(cast) == 1:
            m["voice"] = "both"
        else:
            m["voice"] = mine
    # one voice in the song and nobody of that kind on screen: somebody still has to sing it
    if left and heard and not any(v in ("both", *heard) for v in (m["voice"] for m in cast)):
        left[0]["voice"] = "both"


# ---------------------------------------------------------------- the shots

KIND = {"sing": "sings to the camera", "together": "together", "story": "alone", "place": "nobody in it"}


def shots_messages(st: dict, song: dict, story: dict, shots: list[dict], first: int, before: list[dict]) -> list[dict]:
    names = {m["id"]: m["name"] for m in story["cast"]}
    n_places = len(story["places"])
    rows = []
    for i, s in enumerate(shots, first + 1):
        words = " / ".join(song["lines"][k]["text"] for k in s["lines"]) or "(music only)"
        who = " and ".join(names[p] for p in s["people"])
        part = song["parts"][s["part"]]
        rows.append(f"Shot {i}: {(s['end'] - s['start']) / 24:.1f} s, part {s['part'] + 1} {part['kind']}, "
                    f"{who + ' ' if who else ''}{KIND[s['kind']]}. Words: {words}")
    tie = ROMANCE if story["romance"] else FRIENDS.format(tie=story["tie"])
    parts = [f"The video: {story['title']}. {story['theme']}",
             "Performers:\n" + ("\n".join(f"- {m['name']}, {m['gender']}: {m.get('look') or ''}" for m in story["cast"]) or "nobody"),
             *([tie] if len(story["cast"]) == 2 else []),
             "Places:\n" + "\n".join(f"{i}. {p['name']}: {p['look']}" for i, p in enumerate(story["places"], 1)),
             "The story, part by part:\n" + "\n".join(f"Part {i}: {b}" for i, b in enumerate(story["beats"], 1))]
    if st.get("idea"):
        parts.append(f"The client asked for:\n---\n{st['idea'][:2500]}\n---")
    if before:
        parts.append("The shots just before these:\n" + "\n".join(f"- {s['scene']}" for s in before))
    parts.append("Now write these shots. Their length and who is in them are fixed:\n" + "\n".join(rows))
    parts.append(f"""For each shot:
- shot: its number.
- place: the number of the place, 1 to {n_places}. Stay in one place for a few shots, and move on when the part changes.
- size: wide, medium or close. Vary them; two in a row are never the same size and the same place.
- scene: 20 to 40 words in English: the first moment of the shot as a photograph. Where they stand, what they do, where they
  look, their expression, the light. Show what the words of that moment mean, as a picture and not literally word for word.
  Only the people named for the shot, by name. No written words, no phones with text.
- action: 10 to 25 words: what moves during the shot, one simple thing that can happen in its few seconds, and one slow
  camera move. Never a fade, a cut or a change of place.
Nobody sings in a shot that doesn't say so: they act, look, move or dance.
A shot where somebody sings: they face the camera with the whole face clear and close, and nothing covers the mouth.
A shot of two together: say what they do WITH each other, touching or looking at one another.""")
    parts.append('Answer as {"shots": [{"shot": 1, "place": 1, "size": "...", "scene": "...", "action": "..."}]}, exactly '
                 f"{len(shots)} entries.")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


TOGETHER = (("{a} and {b} walk side by side, close, smiling at each other", "they walk slowly towards us as the camera drifts back"),
            ("{a} and {b} face each other and laugh, hands joined", "they turn gently in a slow circle, the camera moves around them"),
            ("{a} looks back and holds out a hand to {b}", "{b} takes the hand and they walk on together, the camera follows"))
ALONE = (("{a} stands still and looks into the distance, thoughtful", "a breeze moves the hair and clothes, the camera slowly comes closer"),
         ("{a} walks slowly through the place, touching what is near", "slow steps, the camera moves alongside"))


def plain_shot(shot: dict, names: dict[str, str], n: int) -> tuple[str, str]:
    """What a shot shows when the writer left it out or went too far."""
    who = [names[i] for i in shot["people"]]
    if shot["kind"] == "sing":
        return (f"{' and '.join(who)} {'sing' if len(who) > 1 else 'sings'} with feeling, facing the camera",
                "small natural movements with the music, the camera slowly comes closer")
    if len(who) == 2:
        scene, action = TOGETHER[n % len(TOGETHER)]
        return scene.format(a=who[0], b=who[1]), action.format(a=who[0], b=who[1])
    if who:
        scene, action = ALONE[n % len(ALONE)]
        return scene.format(a=who[0]), action
    return "The empty place, quiet and beautiful", "light and air move gently, the camera glides forward"


def write_shots(st: dict, song: dict, story: dict, shots: list[dict], first: int, before: list[dict], tick=None) -> None:
    """Fills in scene, action, size and place for this batch."""
    got = write(shots_messages(st, song, story, shots, first, before), ShotList, 260 * len(shots) + 300, tick).shots
    by_n = {d.shot: d for d in got}
    if len(by_n) < len(got):
        # numbered from one again, or not at all: take them in order
        by_n = {first + i: d for i, d in enumerate(got, 1)}
    elif got and not set(by_n) & set(range(first + 1, first + 1 + len(shots))):
        by_n = {first + i: d for i, d in enumerate(got, 1)}
    names = {m["id"]: m["name"] for m in story["cast"]}
    for i, s in enumerate(shots):
        d = by_n.get(first + i + 1) or ShotDraft()
        scene, action = playable(clean(d.scene), s["kind"]), playable(clean(d.action, 300), s["kind"])
        if story["mood"] != "children":
            scene, action = grown(scene), grown(action)
        if not scene or not modest(f"{scene} {action}"):
            scene, action = plain_shot(s, names, first + i)
        size = d.size.strip().lower()
        s.update(scene=scene, action=action or plain_shot(s, names, first + i)[1],
                 size=size if size in ("wide", "medium", "close") else "medium",
                 place=min(max(d.place, 1), len(story["places"])) - 1)
        if s["kind"] == "sing" and s["size"] == "wide":
            s["size"] = "medium"  # a small mouth can't be seen to sing
