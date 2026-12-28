"""What the video needs to know about the song: its lines and when they're sung, the beats, the parts, and which
voice sings each line.

The `music_video_listen` job (audio lane) does the listening. Unlike Poetry Short's timing job it keeps the separated
vocals, because the mouths in the singing shots are driven by them; the song itself stays the video's sound.
"""
import logging
import re
import shutil
from pathlib import Path

import numpy as np

from app import audio_analysis as aa
from app import remix_analysis as ra
from app.config import get_settings
from app.models import Generation, MusicVideo
from app.poetry import timing as tm
from app.services import generation_file
from app.workdirs import job_workdir

log = logging.getLogger("mixai.music_video")

JOB = "music_video_listen"
MIN_S, MAX_S = 15.0, 360.0
# a stretch with nobody singing for this long is a part of its own
BREAK_S = 6.0
# what a heard line may hold before it's cut in two
LINE_S, LINE_WORDS = 6.5, 11
# after the vocals end, so a singing shot that runs a little long still has sound to follow
TAIL_S = 3.0
# typical middle between a man's and a woman's singing pitch
MIDDLE_HZ = 215.0

HIM = {"him", "he", "his", "man", "male", "men", "boy", "hero", "groom", "husband"}
HER = {"her", "she", "hers", "woman", "female", "women", "girl", "heroine", "bride", "wife"}
BOTH = {"both", "duet", "together", "all", "everyone", "everybody", "group", "chorus", "choir", "them"}
_MARKER = re.compile(r"^\s*[\[(]\s*([^\]):]{1,40}?)\s*\d*\s*(?::\s*([^\])]{1,40}))?\s*[\])]\s*$")
SECTIONS = {"verse", "chorus", "hook", "bridge", "intro", "outro", "pre-chorus", "refrain", "mukhda", "antara", "break",
            "instrumental", "solo"}
CHORUS = {"chorus", "hook", "refrain", "mukhda"}


# ---------------------------------------------------------------- the words

def voice_word(text: str | None) -> str | None:
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    him, her = bool(words & HIM), bool(words & HER)
    if words & BOTH or (him and her):
        return "both"
    return "him" if him else "her" if her else None


def read_lyrics(lyrics: str) -> list[dict]:
    """[{text, section, voice, block}] from lyrics with or without [verse: him] style markers."""
    out, section, voice, block = [], None, None, 0
    gap = True
    for raw in (lyrics or "").splitlines():
        line = " ".join(raw.split())
        if not line:
            gap = True
            continue
        m = _MARKER.match(line)
        if m and (line.startswith("[") or m[1].strip().lower() in SECTIONS or voice_word(m[1])):
            name = m[1].strip().lower().replace(" ", "-")
            section = name if name in SECTIONS else section
            voice = voice_word(m[2]) or voice_word(m[1].replace("chorus", ""))
            block, gap = block + 1, False
            continue
        if gap and out:
            block += 1
        gap = False
        out.append({"text": line, "section": section, "voice": voice, "block": block})
    return out


def heard_lines(segments: list[dict], regions: list[tuple]) -> list[dict]:
    """Lines from the transcript when nobody gave the lyrics: split where they're long, dropped where nobody sings."""
    out = []
    for s in segments:
        words = [w for w in s.get("words") or [] if str(w.get("word") or w.get("w") or "").strip()]
        if not words:
            words = [{"start": s["start"], "end": s["end"], "word": s.get("text") or ""}]
        row: list[dict] = []
        for w in words:
            if row and (float(w["end"]) - float(row[0]["start"]) > LINE_S or len(row) >= LINE_WORDS
                        or float(w["start"]) - float(row[-1]["end"]) > 1.0):
                out.append(row)
                row = []
            row.append(w)
        if row:
            out.append(row)
    lines = []
    for row in out:
        a, b = float(row[0]["start"]), float(row[-1]["end"])
        text = " ".join(str(w.get("word") or w.get("w")).strip() for w in row).strip()
        # Whisper makes up words over music with no voice in it
        sung = sum(max(0.0, min(b, y) - max(a, x)) for x, y in regions)
        if text and b > a and sung >= 0.3 * (b - a):
            lines.append({"text": text, "section": None, "voice": None, "block": 0, "start": a, "end": b})
    return lines


def _plain(text: str) -> str:
    return re.sub(r"[^\w ]", "", tm.aerab.strip(text).lower()).strip()


def find_choruses(lines: list[dict]) -> None:
    """Lines nobody labelled: the ones that come back are the chorus."""
    if any(ln["section"] for ln in lines):
        for ln in lines:
            ln["section"] = ln["section"] or "verse"
        return
    count: dict[str, int] = {}
    for ln in lines:
        count[_plain(ln["text"])] = count.get(_plain(ln["text"]), 0) + 1
    for ln in lines:
        ln["section"] = "chorus" if count[_plain(ln["text"])] > 1 and len(_plain(ln["text"])) > 3 else "verse"
    # one line that isn't repeated between two that are belongs with them
    for a, b, c in zip(lines, lines[1:], lines[2:]):
        if a["section"] == c["section"] == "chorus":
            b["section"] = "chorus"


# ---------------------------------------------------------------- the beat

def beats(x: np.ndarray, bpm: float | None = None) -> list[float]:
    """Beat times by dynamic programming over the onsets (Ellis 2007): each beat wants an onset under it and a
    steady distance to the one before. Empty when there's no pulse to follow."""
    env = ra.onset_envelope(x)
    bpm = bpm or ra.tempo(x)
    if not bpm or env.size < 8 or not env.any():
        return []
    fps = ra.RATE / ra.HOP
    period = fps * 60.0 / bpm
    env = np.convolve(env / (env.std() + 1e-9), np.hanning(5) / 2.0, mode="same")
    lags = np.arange(int(round(period / 2)), int(round(period * 2)) + 1)
    cost = -100.0 * np.log(lags / period) ** 2
    score, back = env.copy(), np.full(env.size, -1)
    for i in range(int(lags[0]), env.size):
        ok = lags <= i
        total = score[i - lags[ok]] + cost[ok]
        k = int(np.argmax(total))
        if total[k] > 0:
            score[i] = env[i] + total[k]
            back[i] = i - lags[ok][k]
    i = int(env.size - period + np.argmax(score[-int(period):])) if env.size > period else int(np.argmax(score))
    out = []
    while i >= 0:
        out.append(i)
        i = int(back[i])
    # a frame's flux is felt at the frame's middle
    half = ra.FRAME / 2 / ra.RATE
    return [round(i / fps + half, 3) for i in reversed(out)]


# ---------------------------------------------------------------- the parts

def levels(x: np.ndarray, rate: int, spans: list[tuple[float, float]]) -> list[str]:
    """How loud each span is next to the whole song: low, mid or high."""
    def rms(a: float, b: float) -> float:
        s = x[int(a * rate):max(int(a * rate) + 1, int(b * rate))]
        return float(np.sqrt(np.mean(s.astype(np.float64) ** 2))) if s.size else 0.0

    vals = [rms(a, b) for a, b in spans]
    whole = rms(0, x.size / rate) or 1.0
    return ["low" if v < 0.75 * whole else "high" if v > 1.1 * whole else "mid" for v in vals]


def parts(lines: list[dict], duration: float) -> list[dict]:
    """[{kind, start, end}] covering the whole song: intro, verse, chorus, break, outro..."""
    out: list[dict] = []

    def add(kind: str, a: float, b: float) -> None:
        if b - a > 0.05:
            out.append({"kind": kind, "start": round(a, 3), "end": round(b, 3)})

    if not lines:
        # no singing: even stretches, so the story still has chapters
        n = max(1, round(duration / 20))
        for i in range(n):
            add("music", duration * i / n, duration * (i + 1) / n)
        return out
    at = 0.0
    if lines[0]["start"] >= 2.5:
        add("intro", 0.0, lines[0]["start"])
        at = lines[0]["start"]
    kind = lines[0]["section"]
    for prev, ln in zip(lines, lines[1:]):
        rest = ln["start"] - prev["end"]
        if rest >= BREAK_S:
            add(kind, at, prev["end"])
            add("break", prev["end"], ln["start"])
            at, kind = ln["start"], ln["section"]
        elif ln["section"] != kind or (ln["block"] != prev["block"] and ln["start"] - at > 12):
            add(kind, at, ln["start"])
            at, kind = ln["start"], ln["section"]
    end = lines[-1]["end"]
    if duration - end >= 4.0:
        add(kind, at, end)
        add("outro", end, duration)
    else:
        add(kind, at, duration)
    return out


# ---------------------------------------------------------------- who sings

def pitch(x: np.ndarray, rate: int) -> float | None:
    """The middle pitch (Hz) of a stretch of one voice, by autocorrelation; None when nothing is clearly pitched."""
    n, hop = int(0.064 * rate), int(0.032 * rate)
    if x.size < n:
        return None
    lo, hi = int(rate / 650), int(rate / 75)
    frames = np.stack([x[i:i + n] for i in range(0, x.size - n + 1, hop)][:400]).astype(np.float64)
    loud = np.sqrt((frames ** 2).mean(axis=1))
    frames = frames[loud > max(0.35 * loud.max(), 1e-4)]
    if not len(frames):
        return None
    frames = (frames - frames.mean(axis=1, keepdims=True)) * np.hanning(n)
    spec = np.fft.rfft(frames, 2 * n, axis=1)
    ac = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, :hi + 1]
    win = np.fft.irfft(np.abs(np.fft.rfft(np.hanning(n), 2 * n)) ** 2)[:hi + 1]
    ac = ac / (ac[:, :1] + 1e-12) / (win / win[0] + 1e-6)
    got = []
    for row in ac:
        r = row[lo:hi + 1]
        top = r.max()
        if top < 0.5:
            continue
        # the first strong peak, not the tallest: the tallest is often an octave down
        k = next(i for i in range(r.size) if r[i] >= 0.88 * top and (i == 0 or r[i] >= r[i - 1])
                 and (i == r.size - 1 or r[i] >= r[i + 1]))
        got.append(rate / (lo + k))
    return float(np.median(got)) if len(got) >= 3 else None


def voices(pitches: list[float | None], marked: list[str | None]) -> list[str]:
    """him, her or both for every line. What the lyrics say wins; then two clearly separate pitches are two people;
    otherwise the whole song is one voice."""
    known = [np.log2(p) for p, m in zip(pitches, marked) if p and not m]
    split = None
    if len(known) >= 4:
        v = np.sort(np.array(known))
        best = 0.0
        for i in range(1, v.size):
            low, high = v[:i], v[i:]
            if min(low.size, high.size) < max(2, 0.15 * v.size):
                continue
            gap = high.mean() - low.mean()
            # about five semitones apart, and further apart than either wanders
            if gap >= 0.42 and gap > 2.2 * max(low.std(), high.std()) and gap * low.size * high.size > best:
                best, split = gap * low.size * high.size, (low.mean() + high.mean()) / 2
    one = None
    if split is None and known:
        one = "him" if 2 ** float(np.median(known)) < MIDDLE_HZ else "her"
    out, last = [], one or "her"
    for p, m in zip(pitches, marked):
        if m:
            out.append(m)
            continue
        if split is not None and p:
            last = "him" if np.log2(p) < split else "her"
        out.append(one or last)
    return out


# ---------------------------------------------------------------- the best part of the song

def window(duration: float, want: float | None, loud_at: float, lines: list[dict], marks: list[float]) -> tuple[float, float]:
    """(start, end) of what the video uses. A short one starts on a chorus when there's one, on a beat, just before a
    line begins."""
    if not want or duration <= want + 5:
        return 0.0, duration
    firsts = [ln["start"] for i, ln in enumerate(lines)
              if ln["section"] in CHORUS and (i == 0 or lines[i - 1]["section"] not in CHORUS)]
    room = [s for s in firsts if s + want * 0.6 <= duration]
    start = min(room, key=lambda s: abs(s - loud_at)) if room else \
        min((ln["start"] for ln in lines), key=lambda s: abs(s - loud_at), default=loud_at)
    start = max(0.0, min(start - 0.6, duration - want))
    before = [b for b in marks if start - 1.0 <= b <= start + 0.4]
    start = max(0.0, before[-1] if before else start)
    end = min(duration, start + want)
    # let the last line finish rather than cut it in the middle
    late = next((ln for ln in lines if ln["start"] < end < ln["end"]), None)
    if late:
        end = min(duration, late["end"] + 0.3) if late["end"] - end < 5 else max(start + MIN_S, late["start"] - 0.05)
    return round(start, 3), round(end, 3)


# ---------------------------------------------------------------- the job

def _w():
    from app import worker

    return worker


def paths(mv: MusicVideo) -> tuple[Path, Path]:
    from app.music_video import service as svc

    folder = svc.files_dir(mv)
    return folder / "song.wav", folder / "vocals.wav"


def handle(ctx) -> dict:
    from app.dub import engines

    db, job = ctx.db, ctx.job
    p = job.payload or {}
    mv = db.get(MusicVideo, p.get("music_video_id") or "")
    if mv is None:
        raise RuntimeError("This music video no longer exists")
    g = db.get(Generation, p.get("song_generation_id") or "")
    src = generation_file(g) if g is not None else None
    if src is None or not src.is_file():
        raise RuntimeError("The song is gone; choose it again")
    W = _w()
    work = job_workdir("music_video", job.id)
    try:
        ctx.progress(0.02, "Reading the song")
        wav = work / "song.wav"
        engines._ffmpeg(["-i", str(src), "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(wav)])
        duration = aa.stream_info(wav).duration
        driver = ctx.driver_factory()
        vocals, separated = wav, False
        try:
            res = driver.separate(wav, work / "stems", get_settings().dub_separation_model,
                                  lambda f, m: ctx.progress(0.05 + 0.45 * f, "Finding the voice"))
            if res.get("vocals") and Path(res["vocals"]).is_file():
                vocals, separated = Path(res["vocals"]), True
        except (W.JobCancelled, W.WorkerStopping):
            raise
        except Exception as e:
            log.warning("vocal split failed for %s, using the mix: %s", job.id, e)
        voice = aa._decode_mono(vocals, tm.RATE)
        regions = tm.voiced_regions(voice)
        given = read_lyrics(p.get("lyrics") or "")
        heard: dict = {}
        if regions:
            try:
                heard = driver.transcribe(vocals, p.get("language"),
                                          lambda f, m: ctx.progress(0.52 + 0.3 * f, "Listening to the words"))
            except (W.JobCancelled, W.WorkerStopping):
                raise
            except Exception as e:
                log.warning("couldn't hear the words of %s: %s", job.id, e)
        ctx.progress(0.85, "Finding the beat")
        if given and regions:
            fit = tm.fit([ln["text"] for ln in given], regions, duration, tm._words(heard))
            lines = [{**ln, **t} for ln, t in zip(given, fit["lines"])]
        else:
            lines = heard_lines(heard.get("segments") or [], regions)
        find_choruses(lines)
        mix = aa._decode_mono(wav, ra.RATE)
        bpm = ra.tempo(mix)
        marks = beats(mix, bpm)
        spoken = voices([pitch(voice[int(ln["start"] * tm.RATE):int(ln["end"] * tm.RATE)], tm.RATE) for ln in lines],
                        [ln["voice"] for ln in lines])
        for ln, who in zip(lines, spoken):
            ln["voice"] = who
        want = float(p.get("want_s") or 0) or None
        a, b = window(duration, want, ra.loudest_window(mix, want) if want else 0.0, lines, marks)
        out = cut_to(lines, marks, a, b)
        sections = parts(out["lines"], b - a)
        loud = levels(mix[int(a * ra.RATE):int(b * ra.RATE)], ra.RATE, [(q["start"], q["end"]) for q in sections])
        for q, lv in zip(sections, loud):
            q["level"] = lv
        ctx.progress(0.95, "Keeping the part the video uses")
        song_to, voice_to = paths(mv)
        song_to.parent.mkdir(parents=True, exist_ok=True)
        cut = ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}"]
        for source, dst, extra in ((wav, song_to, []), (vocals, voice_to, ["-ac", "1", "-af", f"apad=pad_dur={TAIL_S}"])):
            tmp = work / f"out-{dst.name}"
            engines._ffmpeg([*cut, "-i", str(source), "-ar", "48000", *extra, "-c:a", "pcm_s16le", str(tmp)])
            shutil.move(str(tmp), dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {**out, "parts": sections, "bpm": bpm, "duration_s": round(b - a, 3), "from_s": a, "full_s": round(duration, 3),
            "separated": separated, "sung": bool(lines), "language": heard.get("language"),
            "whole": b - a >= duration - 0.05, "wave": wave(mix[int(a * ra.RATE):int(b * ra.RATE)])}


def cut_to(lines: list[dict], marks: list[float], a: float, b: float) -> dict:
    keep = []
    for ln in lines:
        s, e = max(ln["start"], a), min(ln["end"], b)
        if e - s >= 0.6 * (ln["end"] - ln["start"]) and e - s > 0.2:
            keep.append({"text": ln["text"], "section": ln["section"], "voice": ln["voice"], "block": ln["block"],
                         "start": round(s - a, 3), "end": round(e - a, 3)})
    return {"lines": keep, "beats": [round(t - a, 3) for t in marks if a <= t <= b]}


def wave(x: np.ndarray, n: int = 240) -> list[float]:
    """The loudness outline behind the shot strip."""
    if not x.size:
        return []
    peaks = np.array([np.sqrt(np.mean(c.astype(np.float64) ** 2)) if c.size else 0.0 for c in np.array_split(x, n)])
    return [round(float(v), 3) for v in peaks / (peaks.max() or 1.0)]
