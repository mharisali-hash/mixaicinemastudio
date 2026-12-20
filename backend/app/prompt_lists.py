"""A prompt with lists in it, used as written.

People write one prompt for a whole set: who it is, the framing, then a list of scenes and a list of poses and
a line saying "pick one of these". An image model can't pick; it paints every word, so every picture came out
with the same (first) background. Here the fixed text stays word for word, each list gives one item per picture,
and the picking rules and list labels, which are only there for a reader, are left out.

Lists are lines starting with -, *, • or 1. / 1) ; or plain lines under a heading such as "Scenes:" or
"Poses:"; or {a|b|c} in the text. The pairing turns each round, so 10 scenes x 10 poses gives 100 different
pictures.
"""
import re

MARK = re.compile(r"^\s*(?:[-*•·]|\d{1,3}[.)])\s+(.*\S)\s*$")
WILD = re.compile(r"\{([^{}|]+(?:\|[^{}|]+)+)\}")
# a heading that says a list follows: "Scenes:", "POSES (pick one):"
LIST_HEAD = re.compile(r"\b(scenes?|settings?|locations?|backgrounds?|places?|poses?|outfits?|clothes|"
                       r"expressions?|moods?|angles?|shots?|lighting|times? of day|options?|variations?|list)\b", re.I)
# a capitals label in front of the words, "IDENTITY LOCK (highest priority):", or alone on its line
LABEL = re.compile(r"^\s*[A-Z][A-Z0-9&/_-]+(?: [A-Z0-9&/_-]+)*(?:\s*\([^)]{0,40}\))?\s*(?:[:\-–]\s*|$)")
# sentences that tell a reader how to use the lists; an image model would only try to draw them
RULE = re.compile(r"\b(select|choose|pick|use only|only that|do not (?:combine|blend|mix|reference|repeat)|"
                  r"from the lists?|(?:listed|list) (?:below|above)|exactly one|only one|one per image|"
                  r"per image|for each image|highest priority|fixed across)\b", re.I)


def _heading(line: str) -> bool:
    s = line.strip()
    return s.endswith(":") and len(s) <= 80


def _clean(text: str) -> str:
    text = LABEL.sub("", text, count=1)
    keep = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s and not RULE.search(s)]
    return " ".join(keep).strip()


def parse(text: str) -> tuple[list, int] | None:
    """[pieces], slots: a piece is fixed words (str) or a list of choices. None when there are no lists."""
    lines = (text or "").splitlines()
    pieces: list = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        head = _heading(line) and not MARK.match(line)
        items: list[str] = []
        j = i + 1 if head else i
        # marked items, blank lines allowed between them
        while j < len(lines) and (MARK.match(lines[j]) or (not lines[j].strip() and items)):
            if m := MARK.match(lines[j]):
                items.append(m.group(1))
            j += 1
        if not items and head and LIST_HEAD.search(line):
            # plain lines under a "Scenes:" heading, up to a blank line or the next heading
            while j < len(lines) and lines[j].strip() and not _heading(lines[j]):
                items.append(lines[j].strip())
                j += 1
        if len(items) >= 2:
            pieces.append([" ".join(x.split()) for x in items])
            i = j
            continue
        if len(items) == 1:
            # a lone bullet is just text
            pieces.append(items[0])
            i = j
            continue
        pieces.append(line.strip())
        i += 1
    # {a|b} inside the fixed words counts as a list too, swapped in where it stands
    slots = sum(isinstance(p, list) for p in pieces) + sum(len(WILD.findall(p)) for p in pieces if isinstance(p, str))
    return (pieces, slots) if slots else None


def _join(parts: list[str]) -> str:
    out = ""
    for p in parts:
        p = p.strip().rstrip(",;")
        if not p:
            continue
        if out and out[-1] not in ".!?,:":
            out += "."
        if out:
            p = p[0].upper() + p[1:]
        out += (" " if out else "") + p
    return out


def _first_size(pieces: list) -> int:
    for p in pieces:
        if isinstance(p, list):
            return len(p)
        if m := WILD.search(p):
            return len(m.group(1).split("|"))
    return 1


def pick_one(parsed: tuple[list, int], i: int) -> str:
    """The prompt for picture i (0 based)."""
    pieces, _ = parsed
    first = _first_size(pieces)
    k = 0

    def choose(options: list[str]) -> str:
        nonlocal k
        # the first list runs in order; each later one moves on by k more every round, so a scene meets a
        # different pose each time round
        at = i % first if k == 0 else (i % first + (i // first) * k) % len(options)
        k += 1
        return options[at]

    words = []
    for p in pieces:
        if isinstance(p, list):
            words.append(choose(p))
        elif cleaned := _clean(p):
            words.append(WILD.sub(lambda m: choose([x.strip() for x in m.group(1).split("|")]), cleaned))
    return _join(words)


def pick(parsed: tuple[list, int], n: int) -> list[str]:
    return [pick_one(parsed, i) for i in range(n)]


def expand(text: str, n: int) -> list[str] | None:
    """n prompts, one per picture, or None when the text has no lists (then it's used as it is)."""
    parsed = parse(text)
    return pick(parsed, n) if parsed else None
