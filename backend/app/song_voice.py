"""Songs sung in a chosen voice (owner, 7 Nov): a boy, a girl, a children's choir, or any Library voice.

The song models only take "male / female vocals" as style words, so the song is made with the nearest stock
vocal first. Then the vocals are split off (the Dub separation model), sung again in the target voice by
Seed-VC (singing voice conversion, its own venv) and laid back over the instrumental.

The child voices are designed voices, never a recording of a real child. A choir is three of them a few
milliseconds apart, spread across the stereo field. An adult group (BlogCreatorPro, 25 Dec) works the same way, with
designed women and men, and can sing behind the song model's own lead.
"""
import hashlib
import json
import logging
import shutil
import tempfile
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import venv_runner, voices
from app.config import get_settings

log = logging.getLogger("mixai.song_voice")

RUNNER = "sing_convert"
VOCALS = ("boy", "girl", "choir", "voice", "lead_group")
LABELS = {"boy": "a boy", "girl": "a girl", "choir": "a children's choir"}
# the group sits a little under the lead, so the lead stays clear (about -3 dB)
GROUP_LEVEL = 0.7
# grown-ups are detuned and further apart, so their sum grows with the root of their number and not with the number:
# shared out like the children, the first live song had a group-only chorus 8 dB under the lead (25 Dec)
ADULT_LEVEL = 0.85

# fixed seeds, so "boy" is the same boy in every song
CHILD = {
    "boy": ("A young boy, about eight years old, with a bright, clear and slightly breathy child's voice", 4127),
    "girl": ("A young girl, about eight years old, with a light, sweet and clear child's voice", 9033),
    "girl2": ("A young girl, about ten years old, with a soft, warm and gentle child's voice", 2261),
    "boy2": ("A young boy, about ten years old, with a warm, round and steady child's voice", 7319),
    "girl3": ("A young girl, about seven years old, with a high, bright and playful child's voice", 5581),
}
# voice, delay (s), stereo balance (-1 left .. 1 right)
CHOIR = (("boy", 0.0, -0.45), ("girl", 0.022, 0.45), ("girl2", 0.037, 0.0))
CHOIR5 = CHOIR + (("boy2", 0.015, -0.8), ("girl3", 0.03, 0.8))

# adults are designed by VoxCPM2 (Apache-2.0) and not the default engine, whose weights are non-commercial
ADULT_ENGINE = "voxcpm"
ADULT = {
    "woman1": ("A woman in her thirties with a warm, rich and soulful alto voice", 3119),
    "woman2": ("A woman in her twenties with a bright, clear and strong soprano voice", 6482),
    "woman3": ("A woman in her fifties with a deep, husky and mature voice", 1874),
    "woman4": ("A woman in her forties with a smooth, round and gentle voice", 8056),
    "woman5": ("A young adult woman with a light, airy and tender voice", 5237),
    "man1": ("A man in his forties with a deep, warm and resonant baritone voice", 2743),
    "man2": ("A man in his twenties with a clear, bright tenor voice", 7615),
    "man3": ("A man in his fifties with a rough, gravelly and soulful voice", 4390),
    "man4": ("A man in his thirties with a smooth, mellow voice", 9128),
    "man5": ("An older man with a very deep, steady bass voice", 1562),
}
ADULTS = {
    "women": ("woman1", "woman2", "woman3", "woman4", "woman5"),
    "men": ("man1", "man2", "man3", "man4", "man5"),
    "mixed": ("woman1", "man1", "woman2", "man2", "woman3"),
}
GROUP_NAMES = {"children": "a children's group", "women": "a group of women", "men": "a group of men",
               "mixed": "a group of women and men"}
# delay (s), stereo balance, detune (cents). They all copy one performance, so without the detune and the wider
# gaps it sounds like one doubled voice instead of several people
PLACES = ((0.012, -0.5, -7), (0.034, 0.5, 6), (0.052, 0.0, 10), (0.023, -0.8, 4), (0.044, 0.8, -11))

# about ten seconds of plain speech: only its timbre matters, so English is fine for every song language
REF_TEXT = ("The morning light came softly through the window, and everyone hurried out into the garden "
            "to see how many new flowers had opened overnight.")


def enabled() -> bool:
    return get_settings().song_voice_engine == "seed-vc"


def _designed(key: str) -> dict:
    description, seed = CHILD[key]
    return {"kind": "design", "name": key, "design": {"description": description, "seed": seed,
                                                      "engine": voices.default_engine()}}


def _choir(size: int = 3) -> list[dict]:
    return [{"voice": _designed(k), "delay": d, "pan": p} for k, d, p in (CHOIR5 if size >= 5 else CHOIR)]


def _adults(kind: str, size: int, base: str) -> list[dict]:
    """The group copies the lead's melody, so whoever has the other kind of voice sings it an octave away."""
    out = []
    for key, (delay, pan, cents) in zip(ADULTS[kind][:5 if size >= 5 else 3], PLACES):
        description, seed = ADULT[key]
        man = key.startswith("man")
        shift = 0 if man == (base == "male") else (-12 if man else 12)
        out.append({"voice": {"kind": "design", "name": key, "design": {"description": description, "seed": seed,
                                                                        "engine": ADULT_ENGINE}},
                    "delay": delay, "pan": pan, "cents": cents, "shift": shift})
    return out


def plan(db: Session, workspace_id: str, vocal: str, voice_id: str | None, lyrics: str,
         lead: str | None = None, group_size: int = 3, group_voices: str = "children") -> dict:
    """Checked at queue time; the result rides in the song's params as `sing_as`."""
    if not enabled():
        raise HTTPException(422, "Singing in another voice isn't set up on this server yet")
    if not lyrics.strip():
        raise HTTPException(422, "Add lyrics: a voice needs words to sing")
    if vocal == "lead_group":
        from app import song_parts

        lead = lead or {"children": "girl", "men": "male"}.get(group_voices, "female")
        if lead in ("female", "male"):
            # the song model's own singer, left as it is
            one = {"base": lead, "name": "a woman" if lead == "female" else "a man", "targets": [None]}
        else:
            one = targets_for(db, workspace_id, lead, voice_id)
        clean, lines = song_parts.parse(lyrics)
        if not lines:
            raise HTTPException(422, "Add lyrics: a voice needs words to sing")
        group = _choir(group_size) if group_voices == "children" else _adults(group_voices, group_size, one["base"])
        return {"vocal": vocal, "base": one["base"], "name": f"{one['name']} with {GROUP_NAMES[group_voices]}",
                "lead": one["targets"][0], "lead_name": one["name"], "targets": group,
                "group_voices": group_voices, "group_size": 5 if group_size >= 5 else 3, "lines": lines, "lyrics": clean}
    return targets_for(db, workspace_id, vocal, voice_id)


def targets_for(db: Session, workspace_id: str, vocal: str, voice_id: str | None) -> dict:
    """Who sings, for one voice or the choir; a remix (app.remix) sings words already there, so no lyrics."""
    if vocal == "voice":
        v = voices.find_voice(db, workspace_id, voice_id)
        if v is None:
            raise HTTPException(422, "Pick the voice to sing in" if not voice_id
                                else "That voice isn't in the library any more")
        base = "male" if (v.gender_hint or "").lower() == "male" else "female"
        return {"vocal": vocal, "base": base, "name": v.name, "voice_id": v.id,
                "targets": [{"voice": voices.voice_spec(db, v), "delay": 0.0, "pan": 0.0}]}
    # children sing nearer a woman's range than a man's, so the stock female vocal is the better start
    if vocal == "choir":
        targets = _choir(3)
    else:
        targets = [{"voice": _designed(vocal), "delay": 0.0, "pan": 0.0}]
    return {"vocal": vocal, "base": "female", "name": LABELS[vocal], "targets": targets}


def _ref_key(spec: dict) -> str:
    return hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]


def reference(spec: dict, driver, progress) -> Path:
    """A clip of the target voice for Seed-VC to copy: a cloned voice's own clip, otherwise ten seconds
    spoken by it once and kept."""
    s = get_settings()
    if spec.get("ref_file"):
        path = s.data_dir / spec["ref_file"]
        if not path.is_file():
            raise RuntimeError(f"The reference clip of “{spec.get('name') or 'that voice'}” is missing")
        return path
    cache = s.data_dir / "song_voices" / f"{_ref_key(spec)}.flac"
    if cache.is_file():
        return cache
    cache.parent.mkdir(parents=True, exist_ok=True)
    engine = (spec.get("design") or {}).get("engine") or voices.default_engine()
    params = {"kind": "speech", "engine": engine, "model": engine, "language": "en", "text": REF_TEXT,
              "text_spoken": REF_TEXT, "voice": spec, "duration_s": None}
    seed = (spec.get("design") or {}).get("seed")
    part = cache.with_name(f".{cache.stem}.part.flac")
    try:
        driver.generate_audio(REF_TEXT, params, seed, part, progress)
        part.replace(cache)
    finally:
        part.unlink(missing_ok=True)
    return cache


def convert(src: Path, ref: Path, out: Path, progress, lane: str | None = None, run=None, shift: int = 0) -> Path:
    s = get_settings()
    job = {"source": str(src), "target": str(ref), "out": str(out), "repo": s.song_voice_repo,
           "steps": s.song_voice_steps, "shift": shift}
    # a 4-minute song at 30 steps can pass the runners' usual 15 minutes
    (run or venv_runner.run)(RUNNER, s.song_voice_venv, job, lane=lane, need_gb=s.song_voice_vram_gb,
                             progress=progress, timeout=max(s.audio_runner_timeout_s, 3600.0))
    if not out.is_file():
        raise RuntimeError("The voice change wrote nothing")
    return out


def _workdir(path: Path) -> Path:
    """A fresh folder for this run alone. A shared one let a second run of the same job (re-queued by another
    worker) wipe the first run's tracks mid-song (7 Nov)."""
    return Path(tempfile.mkdtemp(prefix=f".{path.stem}.sing-", dir=path.parent))


def mix_graph(targets: list[dict]) -> str:
    # input 0 is the instrumental; every sung part is placed, panned and quietened so a choir isn't louder.
    # A target with its own "level" (the lead over a group) keeps it
    singers = [t for t in targets if "level" not in t]
    shared = 1.0 if len(singers) <= 1 else round(1.6 / len(singers), 3)
    parts, labels = [], ["[0:a]"]
    for n, t in enumerate(targets, start=1):
        level = t.get("level", shared)
        ms = int(round(float(t.get("delay") or 0) * 1000))
        chain = "aresample=48000,aformat=channel_layouts=stereo"
        if t.get("cents"):
            rate = round(48000 * 2 ** (t["cents"] / 1200))
            chain += f",asetrate={rate},aresample=48000,atempo={48000 / rate:.6f}"
        if ms:
            chain += f",adelay={ms}|{ms}"
        if t.get("pan"):
            chain += f",stereotools=balance_out={float(t['pan']):.2f}"
        parts.append(f"[{n}:a]{chain},volume={level}[v{n}]")
        labels.append(f"[v{n}]")
    parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,"
                 "loudnorm=I=-14:TP=-1:LRA=11,aresample=48000[out]")
    return ";".join(parts)


def remix(instrumental: Path, sung: list[tuple[Path, dict]], dst: Path) -> None:
    from app.dub import engines

    args = ["-i", str(instrumental)]
    for path, _ in sung:
        args += ["-i", str(path)]
    args += ["-filter_complex", mix_graph([t for _, t in sung]), "-map", "[out]", "-c:a", "flac", str(dst)]
    engines._ffmpeg(args)


def _sing(driver, src: Path, t: dict, out: Path, name: str, tick, lane) -> Path:
    ref = reference(t["voice"], driver, lambda f, m: tick(0.0, f"Preparing the voice of {name}"))
    fn = getattr(driver, "convert_singing", None)
    if fn is not None:
        fn(src, ref, out, tick)
    else:
        convert(src, ref, out, tick, lane=lane, shift=t.get("shift") or 0)
    return out


def _time_lines(ctx, driver, vocals: Path, lines: list[dict], language: str | None) -> list[dict]:
    """Each lyric line's start and end on the vocals, the way Poetry Short times its verses."""
    from app import audio_analysis as aa
    from app.poetry import timing as tm

    duration = aa.stream_info(vocals).duration
    regions = tm.voiced_regions(aa._decode_mono(vocals, tm.RATE))
    words: list[dict] = []
    try:
        words = tm._words(driver.transcribe(vocals, language,
                                            lambda f, m: ctx.progress(0.84, "Listening for who sings what")))
    except Exception as e:  # noqa: BLE001 - the phrases alone still place the lines
        log.warning("whisper failed while splitting the parts: %s", e)
    got = tm.fit([ln["sung"] for ln in lines], regions, duration, words)["lines"]
    return [{**ln, **t} for ln, t in zip(lines, got)]


def _apply_parts(ctx, gen, path: Path, driver, sing: dict, work: Path, vocals: Path, inst: Path) -> str:
    """Lead + group: the vocals cut into a lead track and a group track, each sung in its own voice, then mixed
    with the group a little under the lead. A lead of None keeps the singer the song came with. When the parts
    can't be told apart, children sing the whole song as a choir and any other song stays as the model sang it."""
    from app import audio_analysis as aa
    from app import song_parts

    lane = getattr(driver, "lane", None)
    lead_name = sing.get("lead_name") or "the lead"
    kind = sing.get("group_voices") or "children"
    singers = "the children" if kind == "children" else GROUP_NAMES[kind]
    try:
        lines = _time_lines(ctx, driver, vocals, sing.get("lines") or [], (gen.params or {}).get("language"))
        mono = aa._decode_mono(vocals, song_parts.RATE)
        got = song_parts.split(mono, lines, aa.stream_info(vocals).duration, work / "lead.wav", work / "group.wav")
    except Exception as e:  # noqa: BLE001 - a song beats no song
        log.warning("couldn't split %s into lead and group: %s", gen.id, e)
        got = None
    if got is None and kind != "children":
        gen.params = {**(gen.params or {}), "sung_parts": {"fallback": "as sung"}}
        return f"{lead_name} (the group's parts couldn't be told apart)"
    sung = []
    if got and sing.get("lead") is None:
        # everything but the group's own lines, so the ad-libs between the lyrics stay in
        sung.append((song_parts.own_lead(vocals, got, work / "lead_own.wav"), {"level": 1.0}))
    elif got and got["lead_s"] > 0.5:
        ctx.progress(0.86, f"Singing the lead as {lead_name}")
        out = _sing(driver, work / "lead.wav", sing["lead"], work / "lead_sung.wav", lead_name,
                    lambda f, m: ctx.progress(0.86 + 0.04 * f, f"Singing the lead as {lead_name}"), lane)
        sung.append((out, {**sing["lead"], "level": 1.0}))
    group_src = work / "group.wav" if got and got["group_s"] > 0.5 else (vocals if not got else None)
    if group_src is not None:
        targets = sing.get("targets") or _choir(3)
        level = round((GROUP_LEVEL if sung else 1.6) / len(targets), 3)
        if kind != "children":
            level = round(ADULT_LEVEL / len(targets) ** 0.5, 3)
        for n, t in enumerate(targets):
            at = 0.9 + 0.07 * n / len(targets)
            out = _sing(driver, group_src, t, work / f"group_{n}.wav", singers,
                        lambda f, m, at=at: ctx.progress(at, "Singing the group as the children" if kind == "children"
                                                         else f"Adding {singers}"), lane)
            sung.append((out, {**t, "level": level}))
    if not sung:
        raise RuntimeError("Nothing was sung to change; check the lyrics")
    ctx.progress(0.98, "Mixing the song")
    mixed = work / "mixed.flac"
    remix(inst, sung, mixed)
    mixed.replace(path)
    gen.params = {**(gen.params or {}), "sung_parts": {"lead_s": got["lead_s"], "group_s": got["group_s"]}
                  if got else {"fallback": "choir"}}
    return sing.get("name") if got else "a children's choir (the parts couldn't be told apart)"


def apply(ctx, gen, path: Path, driver) -> None:
    """Worker step after the song model: the same file, now sung in the chosen voice."""
    p = gen.params or {}
    sing = p.get("sing_as") or {}
    targets = sing.get("targets") or []
    if not targets:
        return
    if sing.get("vocal") == "lead_group":
        s = get_settings()
        work = _workdir(path)
        try:
            ctx.progress(0.8, "Separating the vocals")
            res = driver.separate(path, work / "split", s.dub_separation_model,
                                  lambda f, m: ctx.progress(0.8 + 0.03 * f, "Separating the vocals"))
            name = _apply_parts(ctx, gen, path, driver, sing, work, Path(res["vocals"]), Path(res["instrumental"]))
        finally:
            shutil.rmtree(work, ignore_errors=True)
        gen.params = {**(gen.params or {}), "sung_as": name}
        return
    s = get_settings()
    work = _workdir(path)
    name = sing.get("name") or "the chosen voice"
    lane = getattr(driver, "lane", None)
    try:
        ctx.progress(0.8, "Separating the vocals")
        res = driver.separate(path, work / "split", s.dub_separation_model,
                              lambda f, m: ctx.progress(0.8 + 0.05 * f, "Separating the vocals"))
        vocals, inst = Path(res["vocals"]), Path(res["instrumental"])
        sung = []
        share = 0.12 / len(targets)
        for n, t in enumerate(targets):
            at = 0.85 + share * n
            ref = reference(t["voice"], driver, lambda f, m: ctx.progress(at, f"Preparing the voice of {name}"))
            out = work / f"sung_{n}.wav"
            convert_fn = getattr(driver, "convert_singing", None)
            tick = lambda f, m, at=at: ctx.progress(at + share * f, f"Singing it as {name}")  # noqa: E731
            if convert_fn is not None:
                convert_fn(vocals, ref, out, tick)
            else:
                convert(vocals, ref, out, tick, lane=lane)
            sung.append((out, t))
        ctx.progress(0.98, "Mixing the song")
        mixed = work / "mixed.flac"
        remix(inst, sung, mixed)
        mixed.replace(path)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    gen.params = {**p, "sung_as": name}
