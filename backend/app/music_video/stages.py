"""The music video's stage machine: song -> story -> performers -> pictures -> shots -> final, straight through.

The loop is Poetry Shorts' (app.poetry.stages), as in Comics: this job writes, queues everything that needs a GPU as
jobs pointing back at it, and steps aside meanwhile. All it knows is on the MusicVideo row, so a retry, a restart or
one changed shot carries on from what is there.
"""
import copy
import logging
import time

from sqlalchemy.orm.attributes import flag_modified

from app import aerab
from app import content_policy as cp
from app.autopilot import WAIT_PRIORITY, StageFailed, Wait
from app.comics.stages import TECHNICAL
from app.llm import LLMError
from app.models import Generation, Job, MusicVideo, new_id, utcnow
from app.music_video import art, cuts, listen, render
from app.music_video import script as sc
from app.music_video import service as svc
from app.poetry.stages import Run as StageRun, _iso, _w, readable
from app.services import generation_file

log = logging.getLogger("mixai.music_video")

# the writer is shared with other applications, and one of them can hold it for a long while
WRITER_WAIT_S = 3600
WRITER_PAUSE_S = 45


def writer_busy(e: LLMError) -> bool:
    """Worth waiting for; a missing model or an answer that made no sense isn't."""
    return not any(w in str(e) for w in ("isn't installed", "No model is set", "didn't return valid", "token budget"))


class Run(StageRun):
    service = svc

    def __init__(self, ctx):
        self.ctx, self.db, self.job = ctx, ctx.db, ctx.job
        self.ps = self.mv = self.db.get(MusicVideo, (self.job.payload or {}).get("music_video_id") or "")
        if self.mv is None or self.mv.workspace_id != self.job.workspace_id:
            raise StageFailed("This music video no longer exists")
        self.r = copy.deepcopy(self.job.result or {})
        self.current = None
        self.message = ""
        self.spins = 0
        if self.r.get("resumed_at") and self.r["resumed_at"] != self.r.get("resumed"):
            self.r["resumed"] = self.r["resumed_at"]
            self.r.pop("writer_since", None)
            svc.fresh_tries(self.db, self.mv)

    @property
    def st(self) -> dict:
        return svc.settings_of(self.mv)

    def keys(self) -> tuple[str, ...]:
        return svc.STAGE_KEYS

    def why(self, g: Generation | None) -> str:
        job = self.db.get(Job, g.job_id or "") if g is not None else None
        err = (job.error if job else None) or ""
        if not err:
            return "nothing came back"
        if TECHNICAL.search(err):
            log.warning("music video %s: %s", self.mv.id, err)
            return "something went wrong while making it"
        return err[:300]

    def waiting(self, ids: list[str], message: str) -> Wait:
        self.r["children"] = ids  # a cancel stops all of them
        return Wait(ids, message)

    # ---------------------------------------------------------------- song
    def stage_song(self, _reviewed):
        mv, st = self.mv, self.st
        rec = self.rec()
        child = self.db.get(Job, rec.get("listen_job") or "")
        if child is not None and child.status in ("queued", "running"):
            return self.waiting([child.id], "Listening to the song")
        if child is not None and child.status == "done":
            res = child.result or {}
            mv.song = {k: res.get(k) for k in ("lines", "beats", "parts", "bpm", "duration_s", "from_s", "full_s", "sung",
                                               "separated", "whole", "wave")}
            flag_modified(mv, "song")
            if mv.language == "auto":
                mv.language = (res.get("language") or "en")[:12]
            return None
        if child is not None:
            rec.pop("listen_job")
            self.put(rec)
            self.db.commit()
            raise StageFailed(f"The song couldn't be read: {child.error or 'the listening stopped'}")
        job = Job(workspace_id=mv.workspace_id, type=listen.JOB, message="Waiting for a worker",
                  payload={"music_video_id": mv.id, "song_generation_id": st["song_generation_id"], "lyrics": st["lyrics"],
                           "language": None if mv.language in ("auto", "ur-latn") else mv.language,
                           "want_s": svc.LENGTHS[st["length"]], "parent_job_id": self.job.id})
        self.db.add(job)
        self.db.flush()
        rec["listen_job"] = job.id
        self.put(rec)
        return self.waiting([job.id], "Listening to the song")

    # ---------------------------------------------------------------- story
    def stage_story(self, _reviewed):
        try:
            self.write()
        except LLMError as e:
            if not writer_busy(e):
                raise
            self.wait_for_writer(e)
        self.r.pop("writer_since", None)

    def wait_for_writer(self, e: LLMError) -> None:
        log.warning("music video %s waits for the writer: %s", self.mv.id, e)
        since = self.r.setdefault("writer_since", time.time())
        if time.time() - since > WRITER_WAIT_S:
            self.r.pop("writer_since", None)
            raise StageFailed("The writer has been busy with other work for an hour. Try again later.")
        self.r["waiting_on"] = []
        deadline = time.monotonic() + WRITER_PAUSE_S
        while time.monotonic() < deadline and not self.other_work_queued():
            self.tick(0.05, "Waiting for the writer, it is busy with other work")
            time.sleep(1.0)
        self.save()
        self.db.commit()
        raise _w().JobDeferred("Story: Waiting for the writer, it is busy with other work", priority=WAIT_PRIORITY)

    def write(self) -> None:
        mv, st, song = self.mv, self.st, self.mv.song
        if not (mv.story or {}).get("places"):
            self.tick(0.02, "Planning the story")
            sheet = " ".join(ln["text"] for ln in song["lines"])
            if why := cp.quick_refusal(sheet, admin=False):
                raise StageFailed(why)
            cast, adults = self.cast_given()
            mood = sc.song_mood(" ".join([st["idea"], mv.title, sheet]))
            story = sc.write_story(st, song, cast, adults and mood is None, mood, svc.LOOKS[st["look"]][0], tick=self.tick)
            # after the story, so the checker is only asked while the writer is there to answer
            self.allowed(" ".join([mv.title, st["idea"], story["theme"], *story["beats"], *(p["look"] for p in story["places"]),
                                   *(m["look"] for m in story["cast"])]))
            sc.settle_voices(story["cast"], song["lines"])
            mv.title = (mv.title or story["title"] or "Music video")[:200]
            self.words_marked()
            svc.save_story(mv, story)
            svc.save_shots(mv, self.cut(story))
            self.db.commit()
        shots = copy.deepcopy(mv.shots)
        while (first := next((i for i, s in enumerate(shots) if not s.get("scene")), None)) is not None:
            self.tick(0.2 + 0.8 * first / len(shots), f"Writing shot {first + 1} of {len(shots)}")
            batch = shots[first:first + sc.BATCH]
            sc.write_shots(st, song, mv.story, batch, first, shots[max(0, first - 2):first], tick=self.tick)
            self.allowed(" ".join(f"{s['scene']} {s['action']}" for s in batch))
            svc.save_shots(mv, shots)
            self.db.commit()

    def allowed(self, text: str) -> None:
        # these are for everyone, so adult mode and admin rights don't loosen the words here
        if why := cp.prompt_refusal(text, admin=False, tick=self.tick):
            raise StageFailed(why)

    def cast_given(self) -> tuple[list[dict], bool]:
        """The performers chosen in the form with what their pictures show, and whether every one is clearly grown up.
        Romance needs that; a guess that's near or missing counts as no."""
        out, adults = [], True
        for i, p in enumerate(self.st["performers"], 1):
            m = {"id": new_id()[:8], "name": p["name"], "gender": "", "look": "", "voice": p["sings"],
                 "media_id": p.get("media_id"), "character_id": p.get("character_id"), "outfits": []}
            g = art.photo_of(self.db, self.mv, m)
            path = generation_file(g) if g is not None else None
            if path is None or not path.is_file():
                raise StageFailed(f"{p['name']}'s picture is gone; choose another")
            self.tick(0.05 * i, f"Looking at {p['name']}")
            seen = sc.see_person(path, tick=self.tick)
            if seen is None:
                adults = False
            else:
                if seen.people == 0 and not seen.look.strip():
                    raise StageFailed(f"We couldn't see a person in {p['name']}'s picture; choose another")
                adults = adults and seen.apparent_age >= sc.ADULT
                m["gender"] = "woman" if seen.gender.strip().lower().startswith(("w", "f")) else "man" if seen.gender.strip() else ""
                m["look"] = sc.clean(seen.look, 400)
            if m["voice"] in ("him", "her") and not m["gender"]:
                m["gender"] = "woman" if m["voice"] == "her" else "man"
            out.append(m)
        return out, adults

    def words_marked(self) -> None:
        """Aerab on Urdu and Arabic lines, as everywhere in the app; they're drawn on the video and go in the subtitles."""
        mv = self.mv
        lines = copy.deepcopy(mv.song["lines"])
        done = aerab.finish_lines_sync([ln["text"] for ln in lines], mv.language, tick=self.tick, what="song words")
        for ln, text in zip(lines, done):
            ln["text"] = text
        mv.song = {**mv.song, "lines": lines}
        flag_modified(mv, "song")

    def cut(self, story: dict) -> list[dict]:
        cast = story["cast"]
        seen = {m["voice"] for m in cast} - {"none"}
        voices = {"him", "her", "both"} if "both" in seen else seen | ({"both"} if seen else set())
        shots = cuts.plan(self.mv.song, voices)
        cuts.cast_shots(shots, self.mv.song["parts"], cast)
        return [{**s, "id": new_id()[:8], "picture": None, "picture_tries": 0, "clip": None, "clip_tries": 0, "error": None}
                for s in shots]

    # ---------------------------------------------------------------- performers
    def stage_performers(self, _reviewed):
        db, mv = self.db, self.mv
        story = copy.deepcopy(mv.story)
        needed = {(p, art.outfit_of(mv, next(m for m in story["cast"] if m["id"] == p), s)["text"])
                  for s in mv.shots for p in s["people"]}
        waits, later = [], False
        for m in story["cast"]:
            for i, o in enumerate(m["outfits"]):
                # the first outfit is what an invented performer's second one is drawn from
                if (m["id"], o["text"]) not in needed and not (i == 0 and any(p == m["id"] for p, _ in needed)):
                    continue
                g = db.get(Generation, o.get("gen") or "")
                if g is not None and g.status in svc.LIVE:
                    waits.append(g.job_id)
                    continue
                if g is not None and g.status in svc.FINISHED and readable(g):
                    continue
                if o.get("tries", 0) >= svc.ATTEMPTS:
                    why = self.why(g)
                    o["tries"] = 0
                    svc.save_story(mv, story)
                    db.commit()
                    raise StageFailed(f"{m['name']} couldn't be drawn: {why}")
                new = art.performer_request(db, self.job, mv, m, i)
                if new is None:
                    later = True
                    continue
                o.update(gen=new.id, tries=o.get("tries", 0) + 1)
                waits.append(new.job_id)
        svc.save_story(mv, story)
        if later and not waits:
            raise StageFailed("The performers couldn't be drawn; try again")
        return self.waiting(waits, "Dressing the performers") if waits else None

    # ---------------------------------------------------------------- pictures
    def stage_pictures(self, _reviewed):
        db, mv = self.db, self.mv
        shots = copy.deepcopy(mv.shots)
        names = {m["id"]: m["name"] for m in mv.story["cast"]}
        waits, ready = [], 0
        # looking at one while others are still being drawn puts two models on the same card, and both crawl
        drawing = any(g.status in svc.LIVE for g in (db.get(Generation, s.get("picture") or "") for s in shots) if g is not None)
        for i, s in enumerate(shots):
            g = db.get(Generation, s.get("picture") or "")
            if g is not None and g.status in svc.LIVE:
                waits.append(g.job_id)
                continue
            if g is not None and g.status in svc.FINISHED and readable(g):
                if drawing or s.get("seen") == g.id:
                    ready += 1
                    continue
                self.tick(ready / len(shots), f"Checking picture {i + 1} of {len(shots)}")
                if s.get("change") or s["picture_tries"] >= svc.ATTEMPTS or art.looks_right(generation_file(g), s, tick=self.tick):
                    s["seen"] = g.id
                    ready += 1
                    continue
            elif s["picture_tries"] >= svc.ATTEMPTS:
                s["error"] = f"The picture couldn't be made: {self.why(g)}"
                continue
            elif g is not None and not s.get("change"):
                # it failed or was refused as described, so the second go asks for something simpler
                s["scene"], s["action"] = sc.plain_shot(s, names, i)
            new = art.picture_request(db, self.job, mv, s)
            s.update(picture=new.id, picture_tries=s["picture_tries"] + 1, clip=None, clip_tries=0, error=None, seen=None)
            waits.append(new.job_id)
        svc.save_shots(mv, shots)
        if waits:
            return self.waiting(waits, f"{ready} of {len(shots)} pictures ready")
        self.enough(shots, "picture", "The pictures couldn't be made")
        return None

    def enough(self, shots: list[dict], key: str, sorry: str) -> None:
        """A shot or two missing is covered by its neighbours; a video with half of them missing isn't one."""
        bad = [s for s in shots if s.get("error") and svc.finished(self.db, s.get(key)) is None]
        if 2 * len(bad) <= len(shots) and len(bad) < len(shots):
            return
        why = bad[0]["error"].split(": ", 1)[-1]
        for s in bad:
            s.update({f"{key}_tries": 0, "error": None})
        svc.save_shots(self.mv, shots)
        self.db.commit()
        raise StageFailed(f"{sorry}: {why}")

    # ---------------------------------------------------------------- shots
    def stage_shots(self, _reviewed):
        db, mv = self.db, self.mv
        shots = copy.deepcopy(mv.shots)
        waits, ready = [], 0
        for i, s in enumerate(shots):
            if svc.finished(db, s.get("picture")) is None:
                continue
            g = db.get(Generation, s.get("clip") or "")
            if g is not None and g.status in svc.LIVE:
                waits.append(g.job_id)
                continue
            if svc.finished(db, s.get("clip")) is not None:
                ready += 1
                continue
            if s["clip_tries"] >= svc.ATTEMPTS:
                s["error"] = f"This shot couldn't be made, so its picture is used: {self.why(g)}"
                continue
            new = art.clip_request(db, self.job, mv, s, art.DISSOLVE if render.dissolves(shots, i + 1) else 0)
            s.update(clip=new.id, clip_tries=s["clip_tries"] + 1, error=None)
            waits.append(new.job_id)
        svc.save_shots(mv, shots)
        if waits:
            return self.waiting(waits, f"{ready} of {len(shots)} shots ready")
        self.enough(shots, "clip", "The shots couldn't be made")
        return None

    # ---------------------------------------------------------------- final
    def stage_final(self, _reviewed):
        db, mv = self.db, self.mv
        rec = self.rec()
        run = rec.get("run") or {}
        child = db.get(Job, run.get("render_job") or "")
        if child is not None and child.status in ("queued", "running"):
            return self.waiting([child.id], "Putting the video together")
        if child is not None and child.status == "done":
            res = child.result or {}
            mv.outputs = {"media_id": run["media_id"], "generation_id": child.generation_id, "built_at": utcnow().isoformat() + "Z",
                          **{k: res.get(k) for k in ("duration_s", "width", "height", "srt")}}
            shots = copy.deepcopy(mv.shots)
            for s in shots:
                for k in ("changed", "change", "change_from", "was"):
                    s.pop(k, None)
            svc.save_shots(mv, shots)
            missing = sum(1 for s in shots if s.get("error"))
            rec.pop("run")
            if missing:
                rec["detail"] = f"{missing} shot{'s' if missing > 1 else ''} couldn't be made; choose one to make it again"
            self.put(rec)
            return None
        if child is not None:
            rec.pop("run")
            self.put(rec)
            db.commit()
            raise StageFailed("The video couldn't be put together; try again")
        item, g = svc.library_version(db, mv)
        child = Job(workspace_id=mv.workspace_id, type=svc.RENDER_JOB, generation_id=g.id, message="Waiting for a worker",
                    payload={"music_video_id": mv.id, "media_id": item.id, "parent_job_id": self.job.id})
        db.add(child)
        db.flush()
        g.job_id = child.id
        rec["run"] = {"render_job": child.id, "media_id": item.id}
        self.put(rec)
        return self.waiting([child.id], "Putting the video together")


def handle(ctx) -> dict:
    W = _w()
    run = Run(ctx)
    try:
        return run.run()
    except (W.JobDeferred, W.WorkerStopping):
        raise
    except W.JobCancelled:
        run.db.rollback()
        mv = run.db.get(MusicVideo, run.mv.id)
        if mv is not None and run.current:
            svc.put_stage(mv, run.current, {"status": "pending", "detail": "Cancelled"})
        run.db.commit()
        raise
    except Exception as e:
        log.exception("music video %s failed in %s", run.mv.id, run.current)
        run.db.rollback()
        msg = str(e) or type(e).__name__
        if isinstance(e, LLMError):
            msg = "The story couldn't be written this time. Try again in a minute."
        elif not isinstance(e, StageFailed) and TECHNICAL.search(msg):
            msg = "Something went wrong on our side. Try again; what is finished is kept."
        mv = run.db.get(MusicVideo, run.mv.id)
        if mv is not None and run.current:
            rec = svc.stage(mv, run.current)
            rec.update(status="failed", detail=msg[:500], finished_at=_iso())
            svc.put_stage(mv, run.current, rec)
        job = run.db.get(Job, run.job.id)
        job.result = {**(job.result or {}), "waiting_on": [], "children": []}
        flag_modified(job, "result")
        run.db.commit()
        raise RuntimeError(msg) from e
