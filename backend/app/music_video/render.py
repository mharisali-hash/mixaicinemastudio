"""Putting the video together: every clip cut to its exact frames, dissolves only where the song moves to a new part,
the song itself underneath, the words on screen when they're wanted. 24 fps from end to end; a change of frame rate
here would pull the mouths off the voice."""
import logging
import shutil
import time
from pathlib import Path

from app import audio_analysis as aa
from app import library as lib
from app import montage as mt
from app import overlays
from app import subtitles
from app.models import Generation, MusicVideo
from app.music_video import art, listen
from app.music_video import service as svc
from app.music_video.cuts import FPS
from app.services import generation_file
from app.workdirs import job_workdir

log = logging.getLogger("mixai.music_video")

VENC = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(FPS)]
FADE_OUT_S = 1.2


def fit(w: int, h: int) -> str:
    return f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"


def dissolves(shots: list[dict], i: int) -> bool:
    """Shot i starts a new part of the song, and both shots are long enough to share a few frames."""
    return (0 < i < len(shots) and shots[i]["part"] != shots[i - 1]["part"]
            and min(s["end"] - s["start"] for s in (shots[i], shots[i - 1])) >= 3 * art.DISSOLVE)


def piece(src: Path, still: bool, n: int, size: tuple[int, int], dst: Path, before: tuple[Path, int] | None = None,
          tick=None) -> None:
    """n frames of one shot. `before` is the last shot's clip and how many of its frames were used: the ones after that
    fade out over the start of this shot, so no time is added or lost."""
    w, h = size
    if still:
        # no clip came back: the picture with a slow push in
        inputs = ["-loop", "1", "-framerate", str(FPS), "-i", str(src)]
        main = (f"[0:v]{fit(w * 2, h * 2)},zoompan=z='1+0.08*on/{max(1, n - 1)}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:"
                f"s={w}x{h}:fps={FPS}")
    else:
        inputs = ["-i", str(src)]
        main = f"[0:v]setpts=PTS-STARTPTS,fps={FPS},{fit(w, h)},tpad=stop_mode=clone:stop_duration={n / FPS + 1:.3f}"
    if before is None:
        graph = f"{main},format=yuv420p[out]"
    else:
        path, used = before
        inputs += ["-i", str(path)]
        d = art.DISSOLVE
        graph = (f"{main}[a];[1:v]setpts=PTS-STARTPTS,fps={FPS},trim=start_frame={used}:end_frame={used + d},setpts=PTS-STARTPTS,"
                 f"{fit(w, h)},format=yuva420p,fade=t=out:st=0:d={d / FPS:.4f}:alpha=1[b];"
                 "[a][b]overlay=eof_action=pass,format=yuv420p[out]")
    mt.ff([*inputs, "-filter_complex", graph, "-map", "[out]", "-frames:v", str(n), *VENC, "-crf", "16", "-an", str(dst)], tick)


def neighbour(db, shots: list[dict], i: int) -> Generation | None:
    """The nearest shot's picture, for one that never got its own."""
    for s in sorted(shots, key=lambda s: abs(shots.index(s) - i)):
        g = svc.finished(db, s.get("picture"))
        if g is not None:
            return g
    return None


def cues_of(mv: MusicVideo) -> list[dict]:
    return [{"start": ln["start"], "end": ln["end"], "text": ln["text"]} for ln in (mv.song or {}).get("lines") or []]


def handle(ctx) -> dict:
    db, job = ctx.db, ctx.job
    gen = db.get(Generation, job.generation_id or "")
    mv = db.get(MusicVideo, (job.payload or {}).get("music_video_id") or "")
    if gen is None or mv is None:
        raise RuntimeError("The video or its Library record no longer exists")
    song = listen.paths(mv)[0]
    if not song.is_file():
        raise RuntimeError("The song is gone; make the video again")
    gen.status = "generating"
    db.commit()
    st, shots = svc.settings_of(mv), mv.shots
    size = mt.SIZES[st["aspect"]]
    total = shots[-1]["end"]
    folder, rel = lib.media_dir(gen.workspace_id)
    folder.mkdir(parents=True, exist_ok=True)
    out_dir = svc.files_dir(mv)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = job_workdir("music_video_render", job.id)
    dst = (folder / f"{gen.id}.mp4").resolve()
    t0 = time.monotonic()
    burned = None
    try:
        rows, last = [], None
        for i, s in enumerate(shots):
            msg = f"Cutting shot {i + 1} of {len(shots)}"
            tick = lambda i=i, msg=msg: ctx.progress(0.02 + 0.63 * i / len(shots), msg)  # noqa: E731
            tick()
            clip, picture = svc.finished(db, s.get("clip")), svc.finished(db, s.get("picture"))
            if clip is None and picture is None:
                picture = neighbour(db, shots, i)
            src = generation_file(clip or picture) if clip or picture else None
            if src is None:
                raise RuntimeError(f"Shot {i + 1} has no picture yet; carry on with the video first")
            n = s["end"] - s["start"]
            c = work / f"s{i:04d}.mp4"
            piece(src, clip is None, n, size, c, last if dissolves(shots, i) else None, tick)
            have = round((aa.stream_info(src).duration or 0) * FPS) if clip is not None else 0
            # only a clip that runs on past its cut has anything to dissolve from
            last = (src, n) if have >= n + art.DISSOLVE else None
            rows.append(f"file '{c.name}'")
        ctx.progress(0.67, "Laying the song underneath")
        (work / "list.txt").write_text("\n".join(rows), encoding="utf-8")
        silent = work / "silent.mp4"
        mt.ff(["-f", "concat", "-safe", "0", "-i", str(work / "list.txt"), "-c", "copy", str(silent)])
        cues = cues_of(mv) if st["captions"] else []
        if cues:
            ctx.progress(0.72, "Writing the words on screen")
            scale, chars = mt.CAPTIONS[st["aspect"]]
            burned = overlays.burn_captions(silent, work / "words.mp4", cues, style="classic", language=mv.language, width=size[0],
                                            height=size[1], timeout=4 * 3600, encode=[*VENC, "-crf", "18"], scale=scale,
                                            chars=chars, fade=0.25)
            silent = work / "words.mp4"
        ctx.progress(0.86, "Finishing")
        length = total / FPS
        # a song used whole ends by itself; one cut from the middle needs to be let go gently
        cut = not (mv.song or {}).get("whole")
        sound = ["aresample=48000", *([f"afade=t=in:d=0.25,afade=t=out:st={length - 1.6:.3f}:d=1.6"] if cut else [])]
        film = work / "film.mp4"
        mt.ff(["-i", str(silent), "-i", str(song), "-map", "0:v", "-map", "1:a", "-vf",
               f"fade=t=in:st=0:d=0.4,fade=t=out:st={max(0.0, length - FADE_OUT_S):.3f}:d={FADE_OUT_S}", "-af",
               ",".join([*sound, f"apad=whole_dur={length:.4f}"]), "-frames:v", str(total), "-t", f"{length:.4f}", *VENC, "-crf", "18",
               "-c:a", "aac", "-b:a", "256k", "-metadata", f"title={mv.title or ''}", "-movflags", "+faststart", str(film)],
              tick=lambda: ctx.progress(0.9, "Finishing"))
        srt = None
        if cues_of(mv):
            srt = f"{gen.id}.srt"
            subtitles.write_srt(out_dir / srt, cues_of(mv), mv.language)
        shutil.move(str(film), dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    db.refresh(gen)
    dur = round(aa.stream_info(dst).duration, 3)
    path = f"{rel}/{dst.name}"
    gen.params = {**(gen.params or {}), "duration_s": dur, "width": size[0], "height": size[1]}
    gen.file_path, gen.media_type, gen.status = path, "video/mp4", "ready"
    out = {"file_path": path, "media_type": "video/mp4", "duration_s": dur, "width": size[0], "height": size[1], "srt": srt,
           "seconds": round(time.monotonic() - t0, 2)}
    if burned:
        out["fonts_missing"] = burned.get("fonts_missing") or []
    return out
