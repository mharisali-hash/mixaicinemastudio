"""A prompt with lists in it, used as written.

People write one prompt for a whole set: who it is, the framing, then a list of scenes and a list of poses and
a line saying "pick one of these". An image model can't pick; it paints every word, so every picture came out
with the same (first) background. Here the fixed text stays word for word, each list gives one item per picture,
and the picking rules and list labels, which are only there for a reader, are left out.

The prompt is read as sections. A section starts at a label ("IDENTITY LOCK (highest priority): ...",
"FRAMING: ...", "Poses:"), with or without a bullet in front. A label naming scenes, settings, poses and the
like, or a line saying "from the list below", starts a list: the lines under it (bulleted, numbered or plain)
are its choices, or "a; b; c" after the label. Lines under any other label are fixed words, bullets or not.
Bulleted lines with no label above them are a list too, and so is {a|b|c} in the text. The pairing turns each
round, so 10 scenes x 10 poses gives 100 different pictures.
"""
import re

MARK = re.compile(r"^\s*(?:[-*•·]|\d{1,3}[.)])\s+(.*\S)\s*$")
WILD = re.compile(r"\{([^{}|]+(?:\|[^{}|]+)+)\}")
# a heading that says a list follows: "Scenes:", "POSES (pick one):"
LIST_HEAD = re.compile(r"\b(scenes?|settings?|locations?|backgrounds?|places?|poses?|outfits?|clothes|"
                       r"expressions?|moods?|angles?|shots?|lighting|times? of day|options?|variations?|list)\b", re.I)
# a capitals label in front of the words, "IDENTITY LOCK (highest priority):", or alone on its line
LABEL = re.compile(r"^\s*[A-Z][A-Z0-9&/_-]+(?: [A-Z0-9&/_-]+)*(?:\s*\([^)]{0,40}\))?\s*(?:[:\-–]\s*|$)")
# a line that says the choices follow
LIST_RULE = re.compile(r"\b(from the lists?|(?:listed|list) (?:below|above)|one of the following|the following)\b", re.I)
# sentences that tell a reader how to use the lists; an image model would only try to draw them
RULE = re.compile(r"\b(select|choose|pick|use only|only that|do not (?:combine|blend|mix|reference|repeat)|"
                  r"from the lists?|(?:listed|list) (?:below|above)|exactly one|only one|one per image|"
                  r"per image|for each image|highest priority|fixed across)\b", re.I)


def _block(content: str) -> bool:
    """A section label: capitals ("FRAMING: ...", "IDENTITY LOCK") or a short line ending in a colon."""
    return bool(LABEL.match(content)) or (content.endswith(":") and len(content) <= 80)


def _starts_list(content: str) -> bool:
    m = LABEL.match(content)
    name = content[:m.end()] if m else content.split(":", 1)[0] if ":" in content else content
    return bool(LIST_HEAD.search(name) or LIST_RULE.search(content))


def _inline(content: str) -> list[str]:
    """ "POSES: standing; sitting; walking" -> the three choices."""
    tail = content.rsplit(":", 1)[-1] if ":" in content else ""
    parts = [p.strip() for p in re.split(r";|\s\|\s", tail) if p.strip()]
    return parts if len(parts) >= 2 else []


def _clean(text: str) -> str:
    text = LABEL.sub("", text, count=1)
    keep = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s and not RULE.search(s)]
    return " ".join(keep).strip()


def parse(text: str) -> tuple[list, int] | None:
    """[pieces], slots: a piece is fixed words (str) or a list of choices. None when there are no lists."""
    pieces: list = []
    section = None          # "list", "fixed", or None before any label
    items: list[str] = []
    marked = gap = False

    def close():
        nonlocal items
        if len(items) >= 2:
            pieces.append(items)
        else:
            pieces.extend(items)  # a list of one is just words
        items = []

    for line in (text or "").splitlines():
        if not line.strip():
            gap = True
            if section == "fixed":
                section = None
            continue
        m = MARK.match(line)
        content = " ".join((m.group(1) if m else line).split())
        if _block(content):
            if section == "list":
                close()
            if _starts_list(content):
                section, marked, gap = "list", False, False
                if inline := _inline(content):
                    items = inline
                    content = content[:len(content) - len(content.rsplit(":", 1)[-1]) - 1]
                # a list's own name ("Scenes:") is a label too, whatever its case
                if not LABEL.match(content) and ":" in content:
                    content = content.split(":", 1)[1]
                pieces.append(content)
            else:
                section = "fixed"
                pieces.append(content)
            continue
        if section == "list":
            # after a blank line, a plain line ends a bulleted list, and any line ends a plain one
            if gap and items and (marked and not m or not marked):
                close()
                section = None
            else:
                marked = marked or bool(m)
                items.append(content)
                gap = False
                continue
        if section == "fixed":
            pieces.append(content)
        elif m:
            # bullets with no label above them: a list of their own
            section, marked, gap = "list", True, False
            items.append(content)
        else:
            pieces.append(content)
        gap = False
    if section == "list":
        close()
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
