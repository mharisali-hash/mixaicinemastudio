"""Where the cuts go. Code decides this, not the writer: on the beat, never inside a line somebody is seen singing,
faster in a chorus than in a verse. Everything is counted in frames from the start of the song, so nothing drifts."""
from app.music_video.listen import CHORUS

FPS = 24
MIN_S, MAX_S = 1.6, 9.0
# the length a shot aims for, by how loud its part is
AIM = {"low": 6.0, "mid": 5.0, "high": 4.0}
AIM_CHORUS = 3.4
# how much of the singing is seen sung
SING_SHARE = 0.4
SNAP_S = 0.7


def frames(seconds: float) -> int:
    return round(seconds * FPS)


def _part_of(parts: list[dict], t: float) -> int:
    return next((i for i, p in enumerate(parts) if t < p["end"] - 1e-6), len(parts) - 1)


def _aim(part: dict) -> float:
    return AIM_CHORUS if part["kind"] in CHORUS else AIM.get(part.get("level") or "mid", 5.0)


def phrases(lines: list[dict], parts: list[dict]) -> list[dict]:
    """Lines as they can be filmed: very short ones joined to the next of the same voice."""
    out: list[dict] = []
    for i, ln in enumerate(lines):
        part = _part_of(parts, (ln["start"] + ln["end"]) / 2)
        last = out[-1] if out else None
        if (last and last["part"] == part and last["voice"] == ln["voice"] and ln["end"] - last["start"] <= 6.0
                and ln["start"] - last["end"] < 0.6 and min(last["end"] - last["start"], ln["end"] - ln["start"]) < 2.0):
            last["end"] = ln["end"]
            last["lines"].append(i)
        else:
            out.append({"start": ln["start"], "end": ln["end"], "voice": ln["voice"], "part": part, "lines": [i]})
    return out


def pick_sung(phr: list[dict], parts: list[dict], voices: set[str]) -> list[dict]:
    """The phrases somebody is seen singing: every chorus opens with one, then spread out until the share is met.
    `voices` are the ones with a performer to sing them."""
    can = [p for p in phr if p["voice"] in voices and p["end"] - p["start"] >= 0.8]
    total = sum(p["end"] - p["start"] for p in phr)
    if not can or not total:
        return []
    picked: list[int] = []
    for i, part in enumerate(parts):
        first = next((k for k, p in enumerate(can) if p["part"] == i), None)
        if first is not None and part["kind"] in CHORUS:
            picked.append(first)

    def got() -> float:
        return sum(min(MAX_S, can[k]["end"] - can[k]["start"]) for k in picked)

    while got() < SING_SHARE * total:
        free = [k for k in range(len(can)) if k not in picked]
        if not free:
            break
        # the one furthest from any other; the first line of the song wins a tie
        far = {k: min((abs(k - j) for j in picked), default=99) for k in free}
        best = max(free, key=lambda k: (far[k], -k))
        if far[best] < 2 and got() > 0.3 * total:
            break  # near enough, and one more would put two singing shots side by side
        picked.append(best)
    return [can[k] for k in sorted(picked)]


def _snap(t: float, marks: list[float], lo: float, hi: float) -> float:
    near = [b for b in marks if lo <= b <= hi and abs(b - t) <= SNAP_S]
    return min(near, key=lambda b: abs(b - t)) if near else min(max(t, lo), hi)


def _fill(a: float, b: float, part: dict, marks: list[float]) -> list[float]:
    """Cuts inside a stretch with no singing close-up in it."""
    length = b - a
    n = max(1, round(length / _aim(part)))
    while length / n > MAX_S:
        n += 1
    while n > 1 and length / n < MIN_S:
        n -= 1
    out, at = [], a
    for k in range(1, n):
        left = n - k
        lo, hi = max(at + MIN_S, b - left * MAX_S), min(at + MAX_S, b - left * MIN_S)
        t = _snap(a + length * k / n, marks, lo, hi) if lo <= hi else a + length * k / n
        out.append(t)
        at = t
    return out


def plan(song: dict, voices: set[str]) -> list[dict]:
    """[{start, end (frames), part, lines, sing: phrase voice or None}] from the first frame to the last."""
    duration, marks, parts, lines = song["duration_s"], song["beats"], song["parts"], song["lines"]
    # a cut right on the last frame would leave an empty shot
    marks = [b for b in marks if 0.2 < b < duration - 0.2]
    sung = pick_sung(phrases(lines, parts), parts, voices)
    blocks: list[list] = []  # [start, end, phrase]
    for i, p in enumerate(sung):
        floor = blocks[-1][1] if blocks else 0.0
        a = max([b for b in marks if p["start"] - SNAP_S <= b <= p["start"] - 0.04], default=p["start"] - 0.15)
        a = max(floor, a, 0.0)
        ceil = sung[i + 1]["start"] - 0.1 if i + 1 < len(sung) else duration
        b = min([m for m in marks if p["end"] <= m <= p["end"] + SNAP_S], default=p["end"] + 0.2)
        b = min(max(b, a + MIN_S), a + MAX_S, max(ceil, a + 0.5), duration)
        blocks.append([a, b, p])
    # what's left between them, split where the song's parts change; slivers go to the singing shot beside them
    shots: list[dict] = []
    edges = [p["start"] for p in parts[1:]]

    def rest(a: float, b: float) -> None:
        cuts, at = [], a
        for e in edges:
            t = _snap(e, marks, e - 0.4, e + 0.4)
            if t - at >= MIN_S and b - t >= MIN_S:
                cuts.append(t)
                at = t
        bounds = [a, *cuts, b]
        for x, y in zip(bounds, bounds[1:]):
            inner = _fill(x, y, parts[_part_of(parts, (x + y) / 2)], marks)
            pts = [x, *inner, y]
            shots.extend({"start": s, "end": e, "sing": None} for s, e in zip(pts, pts[1:]))

    at = 0.0
    for a, b, p in blocks:
        gap = a - at
        if 0 < gap < MIN_S:
            if shots and shots[-1]["end"] - shots[-1]["start"] + gap <= MAX_S and shots[-1]["sing"]:
                shots[-1]["end"] = a
            else:
                a = at
                b = min(b, a + MAX_S + MIN_S)
        elif gap > 0:
            rest(at, a)
        shots.append({"start": a, "end": b, "sing": p["voice"], "of": p["lines"]})
        at = b
    if duration - at >= MIN_S or not shots:
        rest(at, duration)
    elif duration - shots[-1]["start"] > MAX_S + MIN_S:
        rest(at, duration)
    else:
        shots[-1]["end"] = duration
    return _finish(shots, parts, lines, frames(duration))


def _finish(shots: list[dict], parts: list[dict], lines: list[dict], total: int) -> list[dict]:
    out, at = [], 0
    for i, s in enumerate(shots):
        end = total if i == len(shots) - 1 else frames(s["end"])
        a, b = at / FPS, end / FPS
        heard = [k for k, ln in enumerate(lines) if min(b, ln["end"]) - max(a, ln["start"]) > 0.35 * min(b - a, ln["end"] - ln["start"])]
        out.append({"start": at, "end": end, "part": _part_of(parts, (a + b) / 2), "sing": s["sing"],
                    "lines": s.get("of") or heard})
        at = end
    return out


def cast_shots(shots: list[dict], parts: list[dict], cast: list[dict], people_ok: bool = True) -> None:
    """Who is in every shot, decided here so the two of them really do share the screen: most shots without singing
    show them together, and every verse still has a breath of the place alone."""
    ids = [m["id"] for m in cast]
    turn = quiet = 0
    for i, s in enumerate(shots):
        singers = [m["id"] for m in cast if s["sing"] and m["voice"] in (s["sing"], "both")
                   or s["sing"] == "both" and m["voice"] in ("him", "her", "both")]
        if s["sing"] and singers:
            s.update(kind="sing", people=singers[:2])
            continue
        s["sing"] = None
        calm = parts[s["part"]]["kind"] in ("intro", "break", "music")
        if not ids or not people_ok:
            s.update(kind="place", people=[])
        elif i == 0 and len(shots) > 3:
            s.update(kind="place", people=[])
        elif len(ids) == 1:
            quiet += 1
            alone = quiet % (3 if calm else 5) == 0 and i < len(shots) - 1
            s.update(kind="place" if alone else "story", people=[] if alone else ids)
        else:
            turn += 1
            if turn % 3 == 0 and i < len(shots) - 1:
                quiet += 1
                if calm and quiet % 2 == 0:
                    s.update(kind="place", people=[])
                else:
                    s.update(kind="story", people=[ids[quiet % 2]])
            else:
                s.update(kind="together", people=ids[:2])
