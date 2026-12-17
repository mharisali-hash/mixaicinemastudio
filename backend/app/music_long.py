"""Instrumental music past one model run, and the finishing every music track gets.

Stable Audio 3 Medium makes about 6:20 at most in one go, so a longer track is made as sections that each have
their own part of an arc (opening, development, peak, resolution) and are joined with long crossfades. Each
section is its own generation, so the piece moves on instead of looping one idea for ten minutes.

Every music track is then finished like a release: trailing silence trimmed, a clean fade out, loudness
brought to one level (-14 LUFS by default, quieter for calm and sleep music) and true peaks held at -1 dB.
"""
import json
from dataclasses import replace
import logging
import math
import subprocess
from pathlib import Path

from app.config import get_settings

log = logging.getLogger("mixai.audio")

ONE_RUN_S = 360.0  # under Medium's 380 s ceiling, so each section stays clear of its tail
LONG_MAX_S = 600.0
CROSSFADE_S = 8.0
FADE_S = 4.0
PEAK_DB = -1.0
LOUDNESS = {"standard": -14.0, "calm": -16.0, "sleep": -20.0}

ARC = [
    "opening section: sparse and gentle, introduces the main theme",
    "development: a new melodic idea and a fuller arrangement, the theme varied",
    "peak: the richest, most layered arrangement, the theme at its strongest",
    "resolution: thinning out, the theme returns softly and winds down",
]


def sections(duration: float, prompt: str) -> list[tuple[float, str]]:
    """(seconds, prompt) per run. Each section is longer by the crossfade it loses to its neighbour."""
    if duration <= ONE_RUN_S:
        return [(duration, prompt)]
    n = math.ceil((duration - CROSSFADE_S) / (ONE_RUN_S - CROSSFADE_S))
    each = (duration + CROSSFADE_S * (n - 1)) / n
    # two sections are opening + resolution; three add the development; four the peak too
    arc = [ARC[0], ARC[-1]] if n == 2 else ARC[:n - 1] + [ARC[-1]] if n <= len(ARC) else ARC
    base = prompt.rstrip(". ")
    return [(round(each, 2), f"{base}, {arc[min(i, len(arc) - 1)]}") for i in range(n)]


def _run(args: list[str], timeout: float = 900) -> subprocess.CompletedProcess:
    p = subprocess.run([get_settings().ffmpeg_path(), "-hide_banner", "-nostdin", "-y", *args],
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg: {p.stderr.strip().splitlines()[-1] if p.stderr.strip() else p.returncode}")
    return p


def join(parts: list[Path], out: Path) -> None:
    if len(parts) == 1:
        out.write_bytes(parts[0].read_bytes())
        return
    args: list[str] = []
    for p in parts:
        args += ["-i", str(p)]
    chain, last = [], "0:a"
    for i in range(1, len(parts)):
        tag = f"j{i}"
        chain.append(f"[{last}][{i}:a]acrossfade=d={CROSSFADE_S}:c1=tri:c2=tri[{tag}]")
        last = tag
    _run([*args, "-filter_complex", ";".join(chain), "-map", f"[{last}]", "-c:a", "flac", str(out)])


def _length(path: Path) -> float:
    err = _run(["-i", str(path), "-f", "null", "-"], timeout=300).stderr
    stamp = err.rsplit("time=", 1)[-1].split()[0] if "time=" in err else ""
    try:
        h, m, sec = stamp.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    except ValueError:
        raise RuntimeError(f"couldn't read the length of {path.name}") from None


def finish(path: Path, loudness: str = "standard") -> dict:
    """Trim the silent tail, fade out, then two-pass loudness to the target with peaks at -1 dBTP. In place."""
    target = LOUDNESS.get(loudness, LOUDNESS["standard"])
    trimmed = path.with_suffix(".trim.flac")
    # silenceremove only cuts from the start, hence the reverse round trip for the tail
    _run(["-i", str(path), "-af", "areverse,silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.3,areverse",
          "-c:a", "flac", str(trimmed)])
    try:
        length = _length(trimmed)
        fade = f"afade=t=out:st={max(0.0, length - FADE_S):.2f}:d={FADE_S}"
        probe = _run(["-i", str(trimmed), "-af", f"{fade},loudnorm=I={target}:TP={PEAK_DB}:LRA=11:print_format=json",
                      "-f", "null", "-"], timeout=600).stderr
        stats = json.loads(probe[probe.rfind("{"): probe.rfind("}") + 1])
        if not math.isfinite(float(stats["input_i"])) or float(stats["input_i"]) < -70:
            raise ValueError("silent")
        lra = min(50.0, max(7.0, float(stats["input_lra"]) + 1.0))
        ln = (f"loudnorm=I={target}:TP={PEAK_DB}:LRA={lra:.1f}:measured_I={stats['input_i']}:"
              f"measured_TP={stats['input_tp']}:measured_LRA={stats['input_lra']}:"
              f"measured_thresh={stats['input_thresh']}:offset={stats['target_offset']}:linear=true")
        done = path.with_suffix(".done.flac")
        # loudnorm hands back 192 kHz; 48 kHz is what the models make
        _run(["-i", str(trimmed), "-af", f"{fade},{ln},aresample=48000", "-c:a", "flac", str(done)])
        done.replace(path)
        return {"loudness_lufs": target, "peak_db": PEAK_DB, "length_s": round(length, 2)}
    except (ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        # never lose a track over its finishing: the model's own file stands
        log.warning("music finish skipped for %s: %s", path.name, e)
        return {}
    finally:
        trimmed.unlink(missing_ok=True)


def make(run_one, prompt: str, params: dict, seed: int, out_path: Path, progress_cb):
    """run_one(prompt, params, seed, path, progress) makes one section, as the driver does for a short track."""
    plan = sections(float(params.get("duration_s") or 30), prompt)
    if len(plan) == 1:
        result = run_one(prompt, params, seed, out_path, progress_cb)
    else:
        parts = []
        try:
            for i, (secs, text) in enumerate(plan):
                part = out_path.with_suffix(f".part{i}.flac")

                def tick(f, msg=None, i=i):
                    progress_cb((i + f) / len(plan) * 0.95, f"Section {i + 1} of {len(plan)}" + (f": {msg}" if msg else ""))
                result = run_one(text, {**params, "duration_s": secs}, (seed + i) % 2**31, part, tick)
                parts.append(part)
            progress_cb(0.96, "Joining the sections")
            join(parts, out_path)
        finally:
            for p in parts:
                p.unlink(missing_ok=True)
    progress_cb(0.98, "Finishing: loudness, peaks and ending")
    meta = finish(out_path, params.get("loudness") or "standard")
    return replace(result, path=out_path, meta={**(result.meta or {}), "sections": len(plan), **meta})
