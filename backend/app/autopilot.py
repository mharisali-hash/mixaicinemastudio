"""Quick Create autopilot (contract v4): one prompt to a finished film with nobody in the loop.

Why a resumable state machine and not a parent that waits: a worker runs one job at a time,
so a parent sitting in the worker while its frames and takes wait in the queue behind it
would deadlock a single-GPU box. Instead, every time the autopilot is claimed it advances as
far as it can, doing the LLM and vision work inline (short, and nothing else needs the GPU
for it), enqueues the GPU work as ordinary generate / reel_assemble jobs, then hands itself
back to the queue (worker.JobDeferred) at WAIT_PRIORITY. The children run first; the last
one to finish wakes the parent up (wake_parent). Everything it knows lives in the DB: stage
records in job.result, generations tagged params.autopilot=<job id>. So a crash, a worker
restart or POST /jobs/{id}/retry continues at the first unfinished stage.
"""
import copy
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import aerab, ai_jobs, brand, character_sheet, longtake, models_catalog, storyboard as sb, vision
from app import film_audio as fa
from app import film_language as fl
from app import title_intro as ti
from app import brand_moments as bm
from app import cast as film_cast
from app import estimate as est
from app import reel as rl
from app.config import get_settings
from app.llm import LLMError, chat_sync
from app.llm import film
from app.llm import prompts as P
from app.models import Character, Generation, Job, Location, Project, Scene, Shot, utcnow
from app.services import approve, enqueue_generation, generation_file, media_url, new_seed, next_version

log = logging.getLogger("mixai.autopilot")

JOB_TYPE = "autopilot"
STAGES = (("outline", "Writing"), ("cast", "Cast"), ("storyboard", "Storyboard"), ("render", "Rendering"),
          ("stitch", "Stitching"), ("upscale", "Upscaling"))
# below every other job type (ai_summarize is -10), so children always run before the parent re-checks
WAIT_PRIORITY = -20
POLL_S = 10.0
TAKE_ATTEMPTS = 2  # first take plus one re-roll
STITCH_ATTEMPTS = 2
# what each stage's mini-thumbnail strip shows on the progress page
STAGE_KINDS = {"cast": ("portrait", "establishing"), "storyboard": ("keyframe_start", "keyframe_end"),
               "render": ("take",), "stitch": ("render",)}
STAGE_THUMBS = 12

# rough wall-clock figures for the ETA
IMAGE_S = 25.0
VISION_S = 20.0
LLM_S = 45.0

STYLE_PRESETS = {
    "cinematic": (
        "Cinematic film still, 35mm anamorphic look, motivated low-key lighting, rich contrast, "
        "subtle film grain, shallow depth of field.",
        "a cinematic short film with a clear dramatic arc",
    ),
    "documentary": (
        "Documentary footage look, handheld 35mm, available natural light, true-to-life colour, "
        "candid framing, no stylisation.",
        "an observational documentary: real places, real textures, a quiet narrative through-line",
    ),
    "animated": (
        "Stylised 3D animated feature look, soft global illumination, vibrant saturated palette, "
        "clean simple shapes, expressive characters.",
        "an animated short with expressive characters and a simple, clear story",
    ),
    "commercial": (
        "High-end commercial look, crisp studio-quality lighting, polished detail, bright clean palette, "
        "sharp focus.",
        "a polished commercial spot: a hook, a reveal and a payoff, every shot clean and aspirational",
    ),
}


def _w():
    from app import worker  # the worker imports this module at the bottom

    return worker


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- sizing (contract v4)

def scene_range(duration_s: float) -> tuple[int, int]:
    if duration_s <= 12:
        return 1, 1
    if duration_s <= 60:
        return 1, 3
    return max(2, math.ceil(duration_s / 40)), max(2, math.floor(duration_s / 20))


def target_scenes(duration_s: float) -> int:
    lo, hi = scene_range(duration_s)
    return max(lo, min(hi, round(duration_s / (20 if duration_s <= 60 else 30))))


def fit_durations(wanted: list[float], total: float, many_shots: bool = False) -> list[float]:
    """Scale the outline's scene lengths so they add up to the requested runtime. A scene covered by many
    shots (contract v4a) isn't one take, so the long-take limit doesn't apply to it."""
    cap = math.inf if many_shots else get_settings().longtake_max_s
    raw = [max(1.0, float(w or 0)) for w in wanted]
    scale = total / sum(raw)
    out = [max(2.0, min(cap, round(w * scale * 2) / 2)) for w in raw]
    # the last scene soaks up the rounding so the film lands on the asked length
    out[-1] = max(2.0, min(cap, round((total - sum(out[:-1])) * 2) / 2))
    return out


SHOT_S = 7.5  # a long scene's shots run 5-10 s
MAX_SCENE_SHOTS = 40
SHOT_RANGE = (3.0, 10.0)  # one LTX pass each; chunked long takes drift
# how much GPU work a long film keeps queued at once, so a cancel or another user's job isn't stuck behind it
FRAME_BATCH = 24
TAKE_BATCH = 12


def shots_for(seconds: float) -> int:
    return max(1, min(MAX_SCENE_SHOTS, math.ceil(seconds / SHOT_S)))


def spread(durations: list[float], total: float) -> list[float]:
    """Shot lengths scaled to fill the scene's time, each kept to SHOT_RANGE."""
    lo, hi = SHOT_RANGE
    scale = total / max(1e-6, sum(durations))
    return [round(max(lo, min(hi, d * scale)) * 2) / 2 for d in durations]


def initial_result(upscale: bool) -> dict:
    return {
        "stages": [{"key": k, "label": label, "status": "pending"} for k, label in STAGES],
        "preview_ids": [], "final_render_id": None, "eta_s": None, "waiting_on": [],
        "upscale_requested": upscale,
    }


# ---------------------------------------------------------------- prompts

class QuickOutline(BaseModel):
    title: str = ""
    title_local: str = ""  # contract v4a: the title in the film's language, for the opening card
    logline: str
    look: str = ""  # the drawing style the client asked for, when they named one
    characters: list[P.OutlineCharacter] = []
    scenes: list[P.OutlineScene] = Field(min_length=1)


class QuickCast(BaseModel):
    characters: list[P.OutlineCharacter] = []


NO_DIALOGUE = ("Nobody speaks on screen and there is no voice-over: tell it through action, images and ambient "
               "sound only. Write no character cues and no dialogue lines.")
NO_EXTRAS = ("Only the cast above speaks. Anyone else (passers-by, a crowd, a waiter) stays in the background "
             "and never has a line.")


KEEP_SCRIPT = ("When the client's words already are a script or a shot list, follow it: the same events in the same "
               "order, their lengths in proportion, and every quoted line word for word. A part they marked as "
               "having no speech stays silent, and a character they said only makes sounds never gets words.")


def client_words(text: str) -> str:
    """The brief, cut to what fits the writer's context beside its answer; Urdu and Arabic take more tokens."""
    return text.strip()[:4000 if aerab.has_script(text) else 9000]


def cast_messages(brief: str, plans: list) -> list[dict]:
    story = "\n".join(f"{k}. {pl.logline}" for k, pl in enumerate(plans, 1))
    return [{"role": "system", "content": P.DIRECTOR_SYSTEM}, {"role": "user", "content": (
        f"The film, in the client's own words:\n{client_words(brief)}\n\nIts scenes:\n{story}\n\n"
        "List everyone who acts in this film as characters: name plus a few words on their role. Count people, "
        "animals, robots and creatures; leave out crowds, places and things. Give an empty list only when the "
        "film has nobody in it.")}]


def outline_messages(project: Project, style: str, dialogue: bool, duration_s: float, brand: str = "",
                     planner: str = "", expanded: str = "", *, scenes: int | None = None,
                     cast: list[Character] | None = None, language: str = "en", title: str = "") -> list[dict]:
    lo, hi = scene_range(duration_s)
    n = target_scenes(duration_s)
    if scenes:
        each = duration_s / scenes
        count = f"exactly {scenes} scene{'s' if scenes != 1 else ''} (about {each:g} seconds each)"
    else:
        count = "exactly 1 scene" if hi == 1 else f"{n} scenes (anywhere from {lo} to {hi} is fine)"
    talk = (f"Characters speak: give each scene real conversation that carries the story, about "
            f"{round(fa.SPOKEN_SHARE * 100)}% of its running time spoken." if dialogue else NO_DIALOGUE)
    shape = ("Each scene is a full sequence in one place, covered by many shots of 5-10 seconds, so give every "
             "scene enough happening to fill its time." if scenes else
             "Each scene is one place and one clear stretch of action, covered by a few shots of 5-10 seconds.")
    who = ("characters (name plus a few words on their role; only who the idea needs, and at least one person in "
           "every scene unless the idea has nobody in it)" if not cast
           else "characters (exactly the cast below, names unchanged, each with their role in this story)")
    titled = ("title (a short film title, at most six words)" if not title
              else f"title (the film is called \"{title}\"; give that)")
    user = (
        f"The idea, in the client's own words:\n{client_words(project.brief)}\n\n"
        + (f"The same idea, expanded (the client's words come first):\n{expanded.strip()[:3000]}\n\n"
           if expanded else "") +
        f"Make it {STYLE_PRESETS[style][1]}. Total running time: {duration_s:g} seconds, so plan {count} whose "
        f"duration_s add up to {duration_s:g}.\n{talk}\n{shape}\n{KEEP_SCRIPT}\n"
        f"Give: {titled}, logline (one sentence), look (one sentence on the drawing or filming style, only if the "
        f"client described one, else empty), {who}, and for each scene: heading (a slug line "
        "like EXT. HARBOUR - NIGHT), logline, purpose, time_of_day (one of: " + ", ".join(P.TIMES) + "), mood "
        "(2-4 words), duration_s and characters (names exactly as in the cast)."
    )
    if cast:
        user += ("\n\nThe cast, already chosen; use these people and invent no other speaking part:\n"
                 + "\n".join(P.character_line(c) for c in cast) + f"\n{NO_EXTRAS}")
    note = P.language_note(language)
    if note:
        name = P.language_name(language)
        user += (f"\n\n{note}\nAlso give title_local: the title in {name}. Everything else in this outline "
                 "(title, logline, headings, purpose) stays in English.")
    if planner:
        user += f"\n\nFormat notes: {planner}"
    if brand:
        user += f"\n\n{P.ADVERT_OUTLINE}\n{brand}"
    return [{"role": "system", "content": P.DIRECTOR_SYSTEM}, {"role": "user", "content": user}]


def draft_messages(project, chars, scenes, idx: int, plan: dict, dialogue: bool, seconds: float,
                   many_shots: bool = False, fixed_cast: bool = False, language: str = "en") -> list[dict]:
    msgs = P.draft_scene_messages(project, chars, scenes, idx, plan={**plan, "duration_s": int(seconds)})
    msgs[1]["content"] += (f"\n\nThe scene runs about {seconds:g} seconds on screen and is covered by "
                           f"{'many shots' if many_shots else 'a few shots'}, so give it enough action and "
                           "dialogue to fill that time.")
    msgs[1]["content"] += "\n" + KEEP_SCRIPT
    if not dialogue:
        msgs[1]["content"] += "\n" + NO_DIALOGUE
    else:
        # the length comes from what is said: a target the writer can count
        msgs[1]["content"] += (f"\nAim for about {fa.spoken_target(seconds, language)} spoken words of dialogue "
                               f"(about {fa.words_per_s(language):g} words a second), in several lines from the cast.")
    if dialogue and fixed_cast:
        msgs[1]["content"] += "\n" + NO_EXTRAS
    return msgs


def portrait_fallback(c: Character) -> str:
    return (f"Head-and-shoulders reference portrait of {c.description or c.name}, slight three-quarter turn, "
            "neutral expression, plain neutral grey background, soft even light, sharp focus on the eyes.")


# ---------------------------------------------------------------- plumbing

class StageFailed(RuntimeError):
    pass


@dataclass
class Wait:
    job_ids: list[str]
    message: str


@dataclass
class Skip:
    detail: str


class _InlineCtx:
    """JobContext stand-in for an ordinary AI handler run inside the autopilot: the child job
    gets its own row (for suggestions and the job list), cancel/heartbeat go through the parent."""

    def __init__(self, ap: "Autopilot", child: Job):
        self.ap, self.db, self.job = ap, ap.db, child
        self.driver_factory = ap.ctx.driver_factory

    def progress(self, fraction: float, message: str = "") -> None:
        if message:
            self.ap.message = message
        self.ap.tick()
        if self.db.scalar(select(Job.status).where(Job.id == self.job.id)) == "cancelled":
            raise _w().JobCancelled()
        self.job.progress = max(0.0, min(1.0, fraction))
        if message:
            self.job.message = message[:500]
        self.job.heartbeat_at = utcnow()
        self.db.commit()


class Autopilot:
    def __init__(self, ctx):
        self.ctx, self.db, self.job = ctx, ctx.db, ctx.job
        self.p = self.job.payload or {}
        self.r = copy.deepcopy(self.job.result or {}) or initial_result(bool(self.p.get("upscale")))
        self.project = self.db.get(Project, self.p.get("project_id"))
        if self.project is None or self.project.workspace_id != self.job.workspace_id:
            raise RuntimeError("The project for this quick video no longer exists")
        self.s = get_settings()
        self.current: str | None = None
        self.idx = 0
        self.frac = 0.0
        self.message = ""
        self.spins = 0

    # ---- state
    def stage(self, key: str) -> dict:
        return next(st for st in self.r["stages"] if st["key"] == key)

    def save(self) -> None:
        self.job.result = copy.deepcopy(self.r)
        flag_modified(self.job, "result")

    def tick(self, frac: float | None = None, message: str | None = None) -> None:
        """Commit state + heartbeat; raises when the job was cancelled or the worker is stopping."""
        if frac is not None:
            self.frac = frac
        if message is not None:
            self.message = message
        label = dict(STAGES).get(self.current or "", "")
        overall = (self.idx + max(0.0, min(1.0, self.frac))) / len(STAGES)
        self.save()
        self.ctx.progress(overall, f"{label}: {self.message}" if label and self.message else self.message or label)

    @property
    def film_model(self) -> str | None:
        # asked once per run: a model pulled mid-film is picked up on the next resume
        if not hasattr(self, "_film_model"):
            self._film_model = film.film_model()
            self.r["film_model"] = self._film_model
        return self._film_model

    def llm(self, message: str, role, messages, **kw):
        kw = {**film.overrides(self.film_model, role), **kw}
        kw.setdefault("think", False)  # planning and writing; thinking only ate the token budget
        self.tick(message=message)
        t0 = time.monotonic()

        def ask(msgs, **k):
            return chat_sync(role, msgs, tick=lambda: self.tick(message=f"{message} {int(time.monotonic() - t0)} s"),
                             **k)

        try:
            res = ask(messages, **kw)
        except LLMError as e:
            res = film.retry_json(ask, messages, kw, e)
        calls = self.r.setdefault("calls", [])
        calls.append({**res.call_info(role), "step": message})
        del calls[:-40]  # a long film makes a lot of calls; the newest are the interesting ones
        return res

    def run_inline(self, type: str, payload: dict, label: str) -> dict:
        W = _w()
        now = utcnow()
        child = Job(workspace_id=self.job.workspace_id, type=type, project_id=self.project.id,
                    payload={**payload, "inline_of": self.job.id, "film_model": self.film_model},
                    status="running", attempts=1,
                    priority=ai_jobs.PRIORITY.get(type, 0), started_at=now, heartbeat_at=now, message="Starting")
        self.db.add(child)
        self.db.flush()
        self.r["inline_job_id"] = child.id
        self.tick(message=label)
        child_id = child.id
        try:
            result = W.HANDLERS[type](_InlineCtx(self, child))
        except (W.JobCancelled, W.WorkerStopping) as e:
            self.db.rollback()
            child = self.db.get(Job, child_id)
            child.status = "cancelled" if isinstance(e, W.JobCancelled) else "failed"
            child.message = "Cancelled" if isinstance(e, W.JobCancelled) else "Worker shut down"
            child.finished_at = utcnow()
            self.db.commit()
            raise
        except Exception as e:
            self.db.rollback()
            child = self.db.get(Job, child_id)
            child.status, child.error, child.message, child.finished_at = "failed", str(e), "Failed", utcnow()
            self.db.commit()
            raise StageFailed(f"{label} failed: {e}") from e
        child.status, child.progress, child.message, child.result, child.finished_at = "done", 1.0, "Done", result, utcnow()
        child.gpu_seconds = 0.0
        self.r.pop("inline_job_id", None)
        self.tick()
        return result

    def link(self, g: Generation) -> Generation:
        """Tag a child generation and point its job back at us, for wake_parent."""
        g.params = {**(g.params or {}), "autopilot": self.job.id}
        child = self.db.get(Job, g.job_id)
        child.payload = {**(child.payload or {}), "parent_job_id": self.job.id}
        return g

    def magic_prompt(self, style: str, brand_context: str) -> str:
        """The enhanced idea for the outline ("" when off or unchanged); worked out once per job."""
        done = self.r.get("magic_prompt")
        if done is None:
            mp = self.p.get("magic_prompt") or {}
            if mp.get("status") != "pending":
                return ""
            from app.prompt_enhance import enhance_sync

            self.tick(message="Improving the prompt")
            out = enhance_sync(self.project.brief, "quick", mode=mp.get("mode") or "auto", style=style,
                               brand_context=brand_context, tick=lambda: self.tick(),
                               llm=film.overrides(self.film_model, "creative"))
            done = {"mode": mp.get("mode"), "status": "done", "changed": out["changed"],
                    "original_prompt": self.project.brief, "enhanced_prompt": out["enhanced"]}
            if out.get("notes"):
                done["notes"] = out["notes"]
            self.r["magic_prompt"] = done
            self.save()
        return done["enhanced_prompt"] if done.get("changed") else ""

    # ---- the loop
    def run(self) -> dict:
        for i, (key, _label) in enumerate(STAGES):
            st = self.stage(key)
            if st["status"] in ("done", "skipped"):
                continue
            self.current, self.idx, self.frac = key, i, 0.0
            if st["status"] != "running":
                st.update(status="running", started_at=st.get("started_at") or _iso(), detail=None)
            self.r["eta_s"] = self.eta()
            self.r["eta_range_s"] = self.eta_range(self.r["eta_s"])
            self.tick(0.0, "")
            fn: Callable[[], object] = getattr(self, f"stage_{key}")
            while True:
                out = fn()
                if isinstance(out, Wait):
                    self.wait(out)  # returns only when the children finished while we polled
                    continue
                break
            st.update(status="skipped" if isinstance(out, Skip) else "done", finished_at=_iso(),
                      detail=out.detail if isinstance(out, Skip) else st.get("detail"))
            self.previews()
            self.tick(1.0, "")
        self.r.update(eta_s=0, eta_range_s=[0, 0], waiting_on=[])
        self.project.status = "done"
        self.previews()
        return copy.deepcopy(self.r)

    def pending(self, ids: list[str]) -> list[str]:
        if not ids:
            return []
        return list(self.db.scalars(select(Job.id).where(Job.id.in_(ids), Job.status.in_(("queued", "running")))).all())

    def other_work_queued(self) -> bool:
        # only work this worker could claim: with lane workers the takes queue for the video GPU, and
        # deferring for them would just bounce us straight back onto the general worker
        lanes = getattr(self.ctx, "lanes", None)
        lane_ok = [Job.lane.in_(lanes)] if lanes else []
        return bool(self.db.scalar(select(func.count()).select_from(Job).where(
            Job.status == "queued", Job.priority > WAIT_PRIORITY, Job.id != self.job.id, *lane_ok)))

    def wait(self, w: Wait) -> None:
        ids = list(dict.fromkeys(w.job_ids))
        self.r["waiting_on"] = ids
        self.r["eta_s"] = self.eta()
        self.r["eta_range_s"] = self.eta_range(self.r["eta_s"])
        self.previews()
        self.tick(message=w.message)
        if not self.pending(ids):
            # a generation stuck in "queued" behind a finished job would loop here forever
            self.spins += 1
            if self.spins > 200:
                raise StageFailed("Stuck waiting for work that already finished; retry the job")
            return
        self.spins = 0
        if not self.other_work_queued():
            # children are running on another worker (or blocked): poll a little rather than spin
            deadline = time.monotonic() + POLL_S
            while time.monotonic() < deadline:
                time.sleep(1.0)
                self.tick()
                if not self.pending(ids):
                    return
                if self.other_work_queued():
                    break
        self.db.commit()
        raise _w().JobDeferred(f"{dict(STAGES)[self.current]}: {w.message}", priority=WAIT_PRIORITY)

    def fail(self, err: Exception) -> str:
        """Record the failed stage (the handler's own changes were rolled back)."""
        self.db.rollback()
        self.db.refresh(self.job)
        r = copy.deepcopy(self.job.result or self.r)
        msg = str(err) or type(err).__name__
        if isinstance(err, LLMError):
            msg = f"The AI couldn't be reached: {msg}"
        for st in r.get("stages", []):
            if st["key"] == self.current:
                st.update(status="failed", detail=msg[:500], finished_at=_iso())
        r["waiting_on"] = []
        self.job.result = r
        flag_modified(self.job, "result")
        self.db.commit()
        label = dict(STAGES).get(self.current or "", "Autopilot")
        return f"{label} failed: {msg}" if not msg.startswith(label) else msg

    # ---- helpers
    @property
    def language(self) -> str:
        return P.film_language(self.project)

    @property
    def many_shots(self) -> bool:
        # scenes were asked for by number or length (contract v4a): long scenes, many shots each
        return bool(self.p.get("scenes"))

    @property
    def fixed_cast(self) -> bool:
        return bool(self.p.get("cast_ids"))

    def planner_notes(self) -> str:
        # the template's planner text, copied into the payload by POST /quick
        return str(self.p.get("planner") or "")

    def scenes(self) -> list[Scene]:
        return ai_jobs.ordered_scenes(self.db, self.project.id)

    def characters(self) -> list[Character]:
        return film_cast.project_cast(self.db, self.project.id)

    def locations(self) -> list[Location]:
        return list(self.db.scalars(select(Location).where(Location.project_id == self.project.id)
                                    .order_by(Location.created_at)).all())

    def previews(self) -> None:
        rows = self.db.scalars(select(Generation.id).where(
            Generation.project_id == self.project.id, Generation.status.in_(("ready", "approved")),
            Generation.kind.in_(("portrait", "establishing", "keyframe_start", "keyframe_end", "take", "render")),
        ).order_by(Generation.updated_at.desc()).limit(8)).all()
        self.r["preview_ids"] = list(rows)
        self.r["stage_media"] = self.stage_media()

    def stage_media(self) -> dict:
        """Mini thumbnails per stage for the progress page (UI polish P3), oldest first so strips fill left to right."""
        rows = self.db.scalars(select(Generation).where(
            Generation.project_id == self.project.id, Generation.status.in_(("ready", "approved")),
            Generation.kind.in_(tuple(k for kinds in STAGE_KINDS.values() for k in kinds)),
        ).order_by(Generation.created_at)).all()
        out: dict = {key: [] for key in STAGE_KINDS}
        for g in rows:
            key = next(k for k, kinds in STAGE_KINDS.items() if g.kind in kinds)
            out[key].append({"id": g.id, "kind": g.kind, "url": media_url(g.file_path),
                             "video": g.kind in ("take", "render")})
        for key in out:
            del out[key][:-STAGE_THUMBS]
        n = len(self.scenes())
        out["outline"] = {"text": f"{n} scene{'s' if n != 1 else ''}" if n else ""}
        return out

    def eta_range(self, eta: int) -> list[int]:
        # the render share comes from measured take timings when there are any, the rest stays rough
        if eta <= 0:
            return [0, 0]
        lo, hi = eta * 0.75, eta * 1.6
        render = next((st for st in self.r["stages"] if st["key"] == "render"), None)
        if render and render["status"] not in ("done", "skipped"):
            shots = sb.project_shots(self.db, self.project.id)
            try:
                m = est.estimate(self.db, self.project.workspace_id, kind="take",
                                 duration_s=min(sum(s.duration_s for s in shots), 1200)) if shots else None
            except Exception as e:  # an estimate must never stop the film
                log.debug("take estimate unavailable: %s", e)
                m = None
            if m and m.get("basis") == "measured":
                rough = sum(longtake.estimate(s.duration_s, quality=self._long_quality(s.duration_s))["est_wall_s"] for s in shots)
                lo += m["low_s"] - rough * 0.75
                hi += m["high_s"] - rough * 1.6
        return [max(0, int(lo)), max(int(lo) + 1, int(hi))]

    def _long_quality(self, seconds: float) -> str | None:
        return (self.project.settings or {}).get("video_quality") if longtake.is_long(seconds) else None

    def eta(self) -> int:
        # TODO: calibrate from this server's finished autopilot jobs instead of fixed figures
        d = float(self.p.get("duration_s") or self.project.target_runtime_s)
        n = len(self.scenes()) or target_scenes(d)
        cast = len(self.characters()) + len(self.locations()) or 2
        shots = sb.project_shots(self.db, self.project.id)
        render = sum(longtake.estimate(s.duration_s, quality=self._long_quality(s.duration_s))["est_wall_s"] for s in shots) if shots else \
            n * longtake.estimate(d / n)["est_wall_s"]
        per = {
            "outline": LLM_S * (n + 2),
            "cast": LLM_S * 2 + cast * (IMAGE_S + VISION_S + LLM_S / 2),
            "storyboard": n * (LLM_S + 2 * (IMAGE_S + VISION_S)),
            "render": render,
            "stitch": 15 + d * 0.5,
            "upscale": d * 8 if self.p.get("upscale") else 0,
        }
        todo = [st["key"] for st in self.r["stages"] if st["status"] not in ("done", "skipped")]
        return int(sum(per[k] for k in todo))

    def _approve(self, g: Generation, check: str, **extra) -> None:
        approve(self.db, g)
        g.params = {**(g.params or {}), "approved_by": "autopilot", "auto_check": check, **extra}

    def _slot(self, target_type: str, target_id: str, kind: str) -> list[Generation]:
        gens = self.db.scalars(select(Generation).where(
            Generation.target_type == target_type, Generation.target_id == target_id, Generation.kind == kind,
        ).order_by(Generation.created_at)).all()
        mine = [g for g in gens if (g.params or {}).get("autopilot") == self.job.id]
        # attempts that were cancelled (job cancel / resume) don't count against the retry budget
        cancelled = set(self.db.scalars(select(Job.id).where(
            Job.id.in_([g.job_id for g in mine if g.job_id]), Job.status == "cancelled")).all())
        return self._this_run([g for g in mine if g.job_id not in cancelled])

    def _this_run(self, gens: list[Generation]) -> list[Generation]:
        """Drops attempts that failed before the last retry; finished ones stay candidates."""
        since = self.r.get("resumed_at")
        if not since:
            return gens
        cut = datetime.fromisoformat(since)
        return [g for g in gens if not (g.status == "failed" and g.created_at <= cut)]

    def _last_error(self, gens: list[Generation]) -> str:
        for g in reversed(gens):
            j = self.db.get(Job, g.job_id) if g.job_id else None
            if j is not None and j.error:
                return j.error
        return "no usable result"

    # ---- auto-approval
    def image_slot(self, target_type: str, target_id: str, kind: str, make: Callable[[], Generation],
                   description: str, reference: Path | None, label: str) -> list[str]:
        """Settle one image: returns the job ids to wait for, [] once something is approved."""
        if sb.approved(self.db, target_type, target_id, kind):
            return []
        gens = self._slot(target_type, target_id, kind)
        pending = [g.job_id for g in gens if g.status in ("queued", "generating")]
        if pending:
            return pending
        ready = [g for g in gens if g.status == "ready"]
        for g in ready:
            # hero logo frames: a failed logo check disqualifies the frame and costs a re-roll
            if (g.params or {}).get("brand_check") and "logo_check" not in g.params:
                self.tick(message=f"Checking the logo in {label}")
                bm.logo_verdict(self.db, g)
        usable = [g for g in ready if bm.logo_ok(g)]
        threshold = self.s.auto_approve_score
        for g in usable:
            if (g.score or {}).get("vision") is not None:
                continue
            down = self.r.get("vision_unavailable")
            path = generation_file(g)
            if not down:
                try:
                    v, info = vision.score_image(path, description, reference,
                                                 tick=lambda: self.tick(message=f"Checking {label}"))
                    g.score = {**(g.score or {}), "vision": v.score, "issues": v.issues, "model": info.get("model")}
                    g.params = {**(g.params or {}), "auto_check": "scored"}
                    self.tick(message=f"Checked {label}: {v.score:g}/10")
                    if v.score >= threshold:
                        break  # good enough; don't spend time scoring the rest
                    continue
                except vision.VisionUnavailable as e:
                    log.warning("vision check unavailable, approving unchecked: %s", e)
                    # remembered for the whole job: a dead model would otherwise cost a timeout per image
                    self.r["vision_unavailable"] = str(e)[:300]
            newest = usable[-1]
            self._approve(newest, "unchecked", auto_check_reason=self.r["vision_unavailable"])
            return []
        scored = [g for g in usable if (g.score or {}).get("vision") is not None]
        best = max(scored, key=lambda g: g.score["vision"], default=None)
        if best is not None and best.score["vision"] >= threshold:
            self._approve(best, "passed")
            return []
        if len(gens) < 1 + max(0, self.s.auto_retries):
            # TODO: fold the vision issues into the prompt for the re-roll (rewrite_prompt_from_note)
            g = self.link(make())
            self.db.flush()
            return [g.job_id]
        if best is not None:
            self._approve(best, "below_threshold")
            return []
        off = [g for g in ready if not bm.logo_ok(g)]
        if off:
            # every try drew the logo badly: keep the closest one and flag it for review
            least_bad = max(off, key=lambda g: g.params["logo_check"].get("score") or 0)
            self._approve(least_bad, "logo_flagged", auto_issues=least_bad.params["logo_check"].get("issues") or [])
            return []
        raise StageFailed(f"Couldn't generate {label} after {len(gens)} tries: {self._last_error(gens)}")

    def reuse_portrait(self, ch: Character) -> Generation | None:
        """A finished but unapproved portrait (or sheet hero) is the character's look already: approve it
        instead of drawing a new face."""
        db = self.db
        rows = db.scalars(select(Generation).where(
            Generation.target_type == "character", Generation.target_id == ch.id, Generation.kind == "portrait",
            Generation.status == "ready", Generation.file_path.is_not(None),
        ).order_by(Generation.created_at.desc(), Generation.version.desc())).all()
        # our own attempts still go through image_slot's vision check
        g = next((g for g in rows if not (g.params or {}).get("autopilot")
                  and (f := generation_file(g)) is not None and f.is_file()), None)
        if g is not None:
            self._approve(g, "reused")
            return g
        hero = character_sheet.hero(db, ch.id)
        path = generation_file(hero) if hero is not None else None
        if path is None or not path.is_file():
            return None
        try:
            pic = character_sheet.open_picture(hero)
        except HTTPException as e:
            log.warning("couldn't reuse %s's sheet hero: %s", ch.name, e.detail)
            return None
        g = character_sheet.store_picture(ch, pic, "portrait", prompt=hero.prompt,
                                          params={"source": "sheet_hero", "from_generation_id": hero.id},
                                          version=next_version(db, "character", ch.id, "portrait"))
        db.add(g)
        db.flush()
        self._approve(g, "reused")
        return g

    def take_slot(self, shot: Shot, label: str) -> list[str]:
        if sb.approved(self.db, "shot", shot.id, "take"):
            return []
        gens = self._slot("shot", shot.id, "take")
        pending = [g.job_id for g in gens if g.status in ("queued", "generating")]
        if pending:
            return pending
        ready = [g for g in gens if g.status == "ready"]
        for g in ready:
            if (g.score or {}).get("check"):
                continue
            self.tick(message=f"Checking {label}")
            expected = float((g.params or {}).get("duration_s") or shot.duration_s)
            try:
                chk = vision.check_take(generation_file(g), expected).as_score()
            except Exception as e:  # a probe hiccup shouldn't sink the film
                chk = {"check": "failed", "issues": [f"couldn't check the video: {e}"]}
            g.score = {**(g.score or {}), **chk}
        passing = next((g for g in ready if g.score.get("check") == "passed"), None)
        if passing is not None:
            self._approve(passing, "passed")
            return []
        if len(gens) < TAKE_ATTEMPTS:
            g = self.link(self._enqueue_shot(shot, "take"))
            self.db.flush()
            return [g.job_id]
        if ready:
            best = min(ready, key=lambda g: len(g.score.get("issues") or []))
            self._approve(best, "flagged", auto_issues=best.score.get("issues") or [])
            return []
        raise StageFailed(f"Couldn't render {label} after {len(gens)} tries: {self._last_error(gens)}")

    def reveal_slot(self, shot: Shot) -> list[str]:
        """The closing logo reveal: a CPU clip from the logo file, approved by the worker hook when it lands."""
        if sb.approved(self.db, "shot", shot.id, "take"):
            return []
        kit = bm.project_kit(self.db, self.project)
        if kit is None:
            raise StageFailed("The brand kit for the closing logo reveal is gone")
        tries = self._this_run([g for g in self.db.scalars(select(Generation).where(
            Generation.target_type == "shot", Generation.target_id == shot.id, Generation.kind == "take"))
            if (g.params or {}).get("source") == "logo_reveal"])
        live = next((g for g in tries if g.status in ("queued", "generating", "ready")), None)
        if live is None and len(tries) >= TAKE_ATTEMPTS:
            raise StageFailed(f"Couldn't render the logo reveal: {self._last_error(tries)}")
        g = live or bm.queue_reveal_take(self.db, shot, kit, autopilot=self.job.id)
        if g.status == "ready":
            self._approve(g, "logo_reveal")
            return []
        job = self.db.get(Job, g.job_id) if g.job_id else None
        if job is not None:
            job.payload = {**(job.payload or {}), "parent_job_id": self.job.id}
        self.db.flush()
        return [g.job_id] if g.job_id else []

    def _enqueue_shot(self, shot: Shot, kind: str) -> Generation:
        try:
            prompt, params = sb.prepare_shot_generation(self.db, shot, kind, "", {})
        except HTTPException as e:
            raise StageFailed(str(e.detail)) from e
        if self.film_model:
            params["film_model"] = self.film_model
        return enqueue_generation(self.db, workspace_id=shot.workspace_id, project_id=shot.project_id,
                                  target_type="shot", target_id=shot.id, kind=kind, prompt=prompt, params=params)

    @property
    def audio_first(self) -> bool:
        # a talking feature: voices first, shots cut to them; an advert keeps the planner (brand moments)
        return bool(self.p.get("dialogue", True)) and bm.project_kit(self.db, self.project) is None

    def voice_first(self, scenes: list[Scene]):
        """Each scene the editor's way (film_audio.voice_scene, then plan_scene): its lines spoken, then its
        shots cut from the measured track. Wait while lines are being spoken; scenes nobody speaks in (or with
        no voice to be had) are left for the shot planner."""
        db, project = self.db, self.project
        v = self.r.setdefault("voices", {"scenes": {}})
        todo = [s for s in scenes if not sb.scene_shots(db, s.id)]
        waits, ready, total = [], [], 0
        for s in todo:
            try:
                out = fa.voice_scene(db, s, tick=lambda: self.tick())
            except HTTPException as e:
                raise StageFailed(f"Couldn't speak the lines of {s.heading or 'a scene'}: {e.detail}") from e
            v["scenes"][s.id] = out["status"]
            if out["status"] in ("silent", "no_voice"):
                continue
            for g in out["generations"]:
                if g.status in ("queued", "generating") and g.job_id:
                    self.link(g)
                    waits.append(g.job_id)
            total += out["lines"]
            ready.append(s)
        if waits:
            self.db.flush()
            return Wait(waits, f"Voices: {total - len(waits)} of {total} lines spoken")
        for s in ready:
            self.tick(message=f"Cutting {s.heading or 'the scene'} to its dialogue")
            try:
                fa.plan_scene(db, s, tick=lambda: self.tick())
            except HTTPException as e:
                raise StageFailed(str(e.detail)) from e
        if ready:
            self.tick(0.2, "Shots cut to the voices")
        return None

    def _reference(self, shot: Shot) -> Path | None:
        for cid in shot.character_ids or []:
            g = sb.approved(self.db, "character", cid, "portrait")
            if g and g.file_path:
                return generation_file(g)
        return None

    # ---------------------------------------------------------------- stages
    def stage_outline(self):
        db, project = self.db, self.project
        o = self.r.setdefault("outline", {})
        style = self.p.get("style") or "cinematic"
        dialogue = bool(self.p.get("dialogue", True))
        total = float(self.p.get("duration_s") or project.target_runtime_s)
        by_id = {s.id: s for s in self.scenes()}
        ids = o.get("scene_ids") or []

        if not ids or any(i not in by_id for i in ids):
            for s in by_id.values():  # stubs from an attempt that died before it published
                db.delete(s)
            db.flush()
            kit = bm.project_kit(db, project)
            expanded = self.magic_prompt(style, brand.prompt_context(kit) if kit else "")
            want = int(self.p.get("scenes") or 0) or None
            cast = self.characters() if self.fixed_cast else None
            msgs = outline_messages(project, style, dialogue, total, brand.prompt_context(kit) if kit else "",
                                    self.planner_notes(), expanded, scenes=want, cast=cast, language=self.language,
                                    title=str(self.p.get("title") or ""))
            out: QuickOutline | None = None
            for _try in range(2):
                try:
                    res = self.llm("Outlining the film", "reasoning", msgs, schema=QuickOutline, temperature=0.6,
                                   max_tokens=8000)
                except LLMError as e:
                    raise StageFailed(f"The AI writer isn't available: {e}") from e
                out = res.data
                if not want or len(out.scenes) >= want:
                    break
                # one more go when it came back short; after that the scenes it gave share the runtime
                msgs = [*msgs[:-1], {**msgs[-1], "content": msgs[-1]["content"] + (
                    f"\n\nYour last outline had {len(out.scenes)} scenes. It must have exactly {want}.")}]
            _lo, hi = scene_range(total)
            plans = out.scenes[:want or hi]
            if not cast and not out.characters:
                out.characters = self.find_cast(plans)
            if out.look.strip():
                # the preset says "clean simple shapes"; a client who asked for voxels gets voxels in every frame
                project.style_bible = P.clean_line(out.look)[:400]
            durations = fit_durations([pl.duration_s for pl in plans], total, many_shots=self.many_shots)
            if self.p.get("title_auto", True) and out.title.strip():
                project.title = P.clean_line(out.title)[:300]
            project.logline = project.logline or out.logline.strip()
            scenes = [ai_jobs._new_scene(project, pl) for pl in plans]
            db.add_all(scenes)
            ai_jobs.renumber(scenes)
            db.flush()
            for sc in scenes:
                db.add(ai_jobs.snapshot(sc))
            roles = [[c.name, c.role] for c in out.characters]
            if self.fixed_cast:
                # the chosen cast is the whole speaking cast: nobody the outline made up gets added
                names = {c.name.casefold() for c in cast}
                roles = [r for r in roles if r[0].casefold() in names]
            else:
                for c in out.characters:
                    ai_jobs.upsert_character(db, project, c.name, "", action="quick", job_id=self.job.id)
            local = P.clean_line(out.title_local)[:300]
            if self.p.get("title_auto", True):
                # "روشni (The Light of Ramadan)": the card needs one clean line in each script
                english, local = fl.clean_titles(project.title, local, self.language, tick=lambda: self.tick())
                project.title = english[:300] or project.title
            else:
                local = fl.clean_titles(project.title, local, self.language, tick=lambda: self.tick())[1]
            if local and aerab.applies(self.language, local):
                local = aerab.finish_lines_sync([local], self.language, tick=lambda: self.tick(),
                                                what="film title")[0]
            o.update(scene_ids=[s.id for s in scenes], durations={s.id: d for s, d in zip(scenes, durations)},
                     plan=[pl.model_dump() for pl in plans], roles=roles, title_local=local)
            self.tick(0.15, f"Planned {len(scenes)} scene{'s' if len(scenes) != 1 else ''}")
            ids = o["scene_ids"]
            by_id = {s.id: s for s in self.scenes()}

        scenes = [by_id[i] for i in ids]
        roles = o.get("roles") or []
        if self.fixed_cast:
            # a chosen cast keeps its own looks; only a member with no description yet gets one written
            bare = {c.name.casefold() for c in self.characters() if not c.description.strip()}
            roles = [r for r in roles if r[0].casefold() in bare]
        if roles and not o.get("looks_done"):
            # before any scene is written, so the drafts, shot lists and frames all describe the same people
            story = "\n".join(f"{pl.get('heading') or ''}: {pl.get('logline') or ''}" for pl in o["plan"])
            try:
                looks = self.llm("Describing the cast", "creative", P.looks_messages(project, roles, story),
                                 schema=P.CastLooks, temperature=0.5, max_tokens=1500).data
            except LLMError as e:
                raise StageFailed(f"The AI writer isn't available: {e}") from e
            known = {r[0].casefold() for r in roles}
            for look in looks.characters:
                if self.fixed_cast and look.name.strip().casefold() not in known:
                    continue
                ai_jobs.upsert_character(db, project, look.name, look.description, action="quick", job_id=self.job.id)
        o["looks_done"] = True

        for k, (sc, plan) in enumerate(zip(scenes, o["plan"])):
            if sc.script_text.strip():
                continue
            script = self.write_scene(scenes, k, plan, float(o["durations"][sc.id]), dialogue)
            ai_jobs.write_scene(db, sc, {"script_text": script}, action="quick", job_id=self.job.id, summarize=False)
            self.tick(0.15 + 0.7 * (k + 1) / len(scenes))
        if dialogue and not o.get("timed"):
            self.retime(scenes, o, dialogue)
            o["timed"] = True
        project.updated_at = utcnow()
        return None

    def find_cast(self, plans: list) -> list[P.OutlineCharacter]:
        """The cast of an outline that came without one. A film with no cast has no dialogue, no voices and no
        reference pictures, so it is asked for by itself before that is believed."""
        try:
            got = self.llm("Finding the cast", "reasoning", cast_messages(self.project.brief, plans),
                           schema=QuickCast, temperature=0.2, max_tokens=1500).data.characters
        except LLMError as e:
            raise StageFailed(f"The AI writer isn't available: {e}") from e
        if got:
            return got[:8]
        names = dict.fromkeys(n.strip() for pl in plans for n in pl.characters if n.strip())
        return [P.OutlineCharacter(name=n) for n in list(names)[:8]]

    def write_scene(self, scenes: list[Scene], k: int, plan: dict, seconds: float, dialogue: bool,
                    note: str = "") -> str:
        """One scene's script: drafted, asked once more when it is too thin to fill its time, its English lines
        translated for a film in another script, then the aerab pass."""
        project, sc = self.project, scenes[k]
        # Urdu with its aerab takes several tokens a word
        tokens = ai_jobs._tokens_for(P.words_for(int(seconds))) * (3 if self.language != "en" else 1)
        msgs = draft_messages(project, self.characters(), scenes, k, plan, dialogue, seconds,
                              many_shots=self.many_shots, fixed_cast=self.fixed_cast, language=self.language)
        if note:
            msgs[-1] = {**msgs[-1], "content": f"{msgs[-1]['content']}\n\n{note}"}
        try:
            res = self.llm(f"Writing scene {k + 1} of {len(scenes)}", "creative", msgs,
                           temperature=0.8, max_tokens=min(16000, tokens))
        except LLMError as e:
            raise StageFailed(f"The AI writer isn't available: {e}") from e
        script = P.clean_script(res.content, sc.heading)
        want = fa.spoken_target(seconds, self.language) if dialogue and self.characters() else 0
        have = fa.spoken_words(script)
        if want and have < want / 2:
            # too thin for its running time (or silent): one more go with the number spelled out
            told = "nobody speaking" if not have else f"only {have} spoken words"
            msgs[-1] = {**msgs[-1], "content": msgs[-1]["content"] + (
                f"\n\nYour last draft had {told}. Write the scene again with about {want} spoken words: several "
                "lines from the cast, each under its character cue.")}
            try:
                again = self.llm(f"Writing scene {k + 1} again, with more dialogue", "creative", msgs,
                                 temperature=0.8, max_tokens=min(16000, tokens))
                redo = P.clean_script(again.content, sc.heading)
                script = redo if fa.spoken_words(redo) > have else script
            except (LLMError, StageFailed) as e:
                log.warning("second draft of a thin scene failed: %s", e)
        script = fl.localise_script(script, self.language, tick=lambda: self.tick())
        return ai_jobs.with_aerab(lambda _f, m: self.tick(message=m), script, 0)

    def retime(self, scenes: list[Scene], o: dict, dialogue: bool) -> None:
        """Content first: each scene runs as long as what's in it. When the film misses its runtime by more than
        10 %, the scenes that are off are written once more against a timing table; then the plan follows the
        scripts (shots are never stretched to make up the time)."""
        lang = self.language
        want = {s.id: float(o["durations"][s.id]) for s in scenes}
        now = {s.id: fa.content_seconds(s.script_text, lang) for s in scenes}
        target = sum(want.values())
        got = sum(now[i] if now[i] is not None else want[i] for i in want)
        if target and abs(got - target) > 0.1 * target:
            table = "\n".join(f"Scene {k + 1}: about {now[s.id] or 0:.0f} s now, needs about {want[s.id]:.0f} s"
                              for k, s in enumerate(scenes))
            for k, (s, plan) in enumerate(zip(scenes, o["plan"])):
                n = now[s.id]
                if n is not None and abs(n - want[s.id]) <= 0.1 * want[s.id]:
                    continue
                more = n is None or n < want[s.id]
                note = (f"Timing check, at about {fa.words_per_s(lang):g} spoken words a second:\n{table}\n"
                        f"Write scene {k + 1} so it runs about {want[s.id]:.0f} seconds: "
                        + ("add spoken lines and action to fill it." if more else "trim lines and action to fit."))
                self.tick(message=f"Retiming scene {k + 1}")
                script = self.write_scene(scenes, k, plan, want[s.id], dialogue, note=note)
                ai_jobs.write_scene(self.db, s, {"script_text": script}, action="quick", job_id=self.job.id,
                                    summarize=False)
                now[s.id] = fa.content_seconds(script, lang)
        for s in scenes:
            if now[s.id] is not None:
                o["durations"][s.id] = max(2.0, float(now[s.id]))
        o["content_seconds"] = {s.id: now[s.id] for s in scenes}

    def stage_cast(self):
        db, project = self.db, self.project
        c = self.r.setdefault("cast", {})
        if not c.get("extracted"):
            if any(s.script_text.strip() for s in self.scenes()):
                chars = self.characters()
                # a chosen cast (contract v4a) is complete: reading the script would add its walk-ons
                if chars and not self.fixed_cast and any(not ch.description.strip() for ch in chars):
                    self.run_inline("ai_extract_characters", {"project_id": project.id}, "Reading the cast")
                self.run_inline("ai_extract_locations", {"project_id": project.id}, "Finding the locations")
            c["extracted"] = True
            self.tick(0.2, "Cast and locations found")
        if self.p.get("title_intro") and "music_id" not in (self.r.get("title_intro") or {}):
            # queued now so the sting is long done by the time the film is stitched
            g = ti.queue_music(db, project, self.p.get("style") or "cinematic", self.job.id)
            self.r["title_intro"] = {"music_id": g.id if g else None}

        prompts = c.setdefault("portrait_prompts", {})
        waits: list[str] = []
        chars, locs = self.characters(), self.locations()
        for ch in chars:
            if not sb.approved(db, "character", ch.id, "portrait"):
                self.reuse_portrait(ch)
            if ch.id not in prompts and not sb.approved(db, "character", ch.id, "portrait"):
                try:
                    out = self.run_inline("ai_portrait_prompt", {"character_id": ch.id},
                                          f"Writing {ch.name}'s portrait prompt")
                    prompts[ch.id] = out.get("prompt") or portrait_fallback(ch)
                except StageFailed as e:
                    log.warning("portrait prompt fell back to the template: %s", e)
                    prompts[ch.id] = portrait_fallback(ch)

            def make(ch=ch):
                return enqueue_generation(db, workspace_id=ch.workspace_id, project_id=project.id,
                                          target_type="character", target_id=ch.id, kind="portrait",
                                          prompt=sb.with_style(project, prompts[ch.id]),
                                          params=models_catalog.apply_image_choice(
                                              {"aspect_ratio": project.aspect_ratio}, project.settings))

            waits += self.image_slot("character", ch.id, "portrait", make, f"{ch.name}: {ch.description}", None,
                                     f"{ch.name}'s portrait")
        for loc in locs:
            def make_loc(loc=loc):
                prompt, params = sb.prepare_location_generation(db, loc, "establishing", "", {})
                return enqueue_generation(db, workspace_id=loc.workspace_id, project_id=project.id,
                                          target_type="location", target_id=loc.id, kind="establishing",
                                          prompt=prompt, params=params)

            waits += self.image_slot("location", loc.id, "establishing", make_loc,
                                     f"Establishing shot of {loc.name}, no people. {loc.description}", None,
                                     f"the {loc.name} establishing frame")
        n = len(chars) + len(locs)
        if waits:
            done = n - len({*waits})
            return Wait(waits, f"{max(0, done)} of {n} portraits and locations approved")
        if self.p.get("character_sheets") and not c.get("sheets"):
            # off by default (10 panels a character is GPU time); queued, never waited on
            for ch in chars:
                try:
                    character_sheet.start(db, ch, "essential")
                except HTTPException as e:
                    log.warning("no sheet for %s: %s", ch.name, e.detail)
            c["sheets"] = True
        return None

    def stage_storyboard(self):
        db, project = self.db, self.project
        scenes = [s for s in self.scenes() if s.script_text.strip()]
        if not scenes:
            raise StageFailed("There's no script to storyboard")
        voiced = self.voice_first(scenes) if self.audio_first else None
        if isinstance(voiced, Wait):
            return voiced
        if any(not sb.scene_shots(db, s.id) for s in scenes):
            durations = (self.r.get("outline") or {}).get("durations") or {}
            payload = {"project_id": project.id, "mode": "scene", "chain": True, "generate_frames": False,
                       "overwrite": False, "scene_ids": [], "dialogue": bool(self.p.get("dialogue", True))}
            secs = {s.id: float(durations[s.id]) for s in scenes if s.id in durations}
            if self.many_shots or any(v > fa.PIECE_S for v in secs.values()):
                # one shot must never carry a long scene: coverage, each shot one pass
                payload.update(mode="shots", scene_seconds=secs,
                               max_shots_by_scene={sid: shots_for(v) for sid, v in secs.items()})
            self.run_inline("ai_storyboard", payload, "Planning the shots")
            cap = self.s.longtake_max_s
            closing = db.get(Shot, bm.closing_record(project).get("shot_id") or "")
            for s in scenes:
                shots = [x for x in sb.scene_shots(db, s.id) if closing is None or x.id != closing.id]
                if not shots:
                    raise StageFailed(f"The storyboard has no shot for {s.heading or 'a scene'}")
                if fa.record(project, s.id).get("shots"):
                    continue  # cut from its dialogue: the voices set the lengths
                if s.id in durations and len(shots) > 1:
                    want = float(durations[s.id])
                    if closing is not None and closing.scene_id == s.id:
                        want = max(2.0, want - closing.duration_s)
                    for shot, d in zip(shots, spread([x.duration_s for x in shots], want)):
                        shot.duration_s = d
                elif s.id in durations and len(shots) == 1:
                    # one shot per scene in quick mode: the shot is the scene's whole planned length;
                    # the closing packshot/reveal comes out of the last scene's time so the film keeps its length
                    want = float(durations[s.id])
                    if closing is not None and closing.scene_id == s.id:
                        want = max(2.0, want - closing.duration_s)
                    shots[0].duration_s = max(1.0, min(SHOT_RANGE[1] if self.many_shots else cap, want))
            self.tick(0.2, "Shots planned")

        shots = sb.project_shots(db, project.id)
        waits: list[str] = []
        for n, shot in enumerate(shots, start=1):
            if len(set(waits)) >= FRAME_BATCH:
                break  # the rest are queued once this batch is through
            if bm.is_reveal(db, shot):
                continue  # the exact logo reveal has no frames
            prev, _ = sb.neighbours(db, shot)
            kinds = ["keyframe_end"] if sb.is_linked(shot, prev) else ["keyframe_start", "keyframe_end"]
            ref = self._reference(shot)
            for kind in kinds:
                desc = shot.start_prompt if kind == "keyframe_start" else shot.end_prompt
                seen = " ".join(x for x in (desc or shot.description, sb.people_anchor(db, shot)) if x)
                waits += self.image_slot("shot", shot.id, kind, lambda shot=shot, kind=kind: self._enqueue_shot(shot, kind),
                                         seen, ref,
                                         f"shot {n}'s {'first' if kind == 'keyframe_start' else 'last'} frame")
        if waits:
            return Wait(waits, f"Frames for {len(shots)} shot{'s' if len(shots) != 1 else ''}")
        # frames were approved in an arbitrary order, which flags neighbours as stale; nothing is
        for s in shots:
            s.stale = False
        return None

    def stage_render(self):
        shots = sb.project_shots(self.db, self.project.id)
        waits: list[str] = []
        for n, shot in enumerate(shots, start=1):
            if len(set(waits)) >= TAKE_BATCH:
                break
            if bm.is_reveal(self.db, shot):
                waits += self.reveal_slot(shot)
            else:
                waits += self.take_slot(shot, f"shot {n} of {len(shots)}")
        if waits:
            done = sum(1 for s in shots if sb.approved(self.db, "shot", s.id, "take"))
            return Wait(waits, f"{done} of {len(shots)} takes approved")
        return None

    def stage_stitch(self):
        db, project = self.db, self.project
        st = self.r.setdefault("stitch", {})
        if st.get("render_id"):
            g = db.get(Generation, st["render_id"])
            job = db.get(Job, g.job_id) if g and g.job_id else None
            if g is not None and g.status in ("ready", "approved"):
                self.r["final_render_id"] = g.id
                return None
            if job is not None and job.status in ("queued", "running"):
                return Wait([job.id], "Stitching the film")
            if st.get("attempts", 0) >= STITCH_ATTEMPTS:
                raise StageFailed(f"Stitching failed: {(job.error if job else None) or 'the render disappeared'}")

        intro = self.intro_card()
        if isinstance(intro, Wait):
            return intro
        reel = rl.get_reel(db, project)
        rl.sync(db, reel)
        plans, _ = rl.plan(db, reel)
        sel = rl.select_scenes(plans, None)
        if not sel.plans:
            raise StageFailed("Nothing to stitch: no shot has an approved take")
        extra = {"title_intro": intro} if intro else {}
        render = Generation(
            workspace_id=project.workspace_id, project_id=project.id, target_type="project", target_id=project.id,
            kind="render", version=next_version(db, "project", project.id, "render"), status="queued",
            prompt=f"{project.title} · {sel.auto_title}", seed=new_seed(),
            params={"quality": "draft", "title": sel.auto_title, "title_auto": True, "scene_ids": sel.scene_ids,
                    "scene_range": sel.label, "full": sel.full, "clips": sum(len(p.clips) for p in sel.plans),
                    "duration_s": rl.film_length(sel.plans) + (intro["seconds"] if intro and sel.full else 0),
                    "autopilot": self.job.id, "created_by": {"flow": "autopilot", "job_id": self.job.id}, **extra},
        )
        db.add(render)
        db.flush()
        job = Job(workspace_id=project.workspace_id, type=rl.ASSEMBLE_JOB, project_id=project.id,
                  generation_id=render.id, message="Waiting for a worker",
                  payload={"project_id": project.id, "quality": "draft", "scene_ids": [], "selection": sel.key,
                           "parent_job_id": self.job.id})
        db.add(job)
        db.flush()
        render.job_id = job.id
        reel.updated_at = utcnow()
        st.update(render_id=render.id, attempts=st.get("attempts", 0) + 1)
        return Wait([job.id], "Stitching the film")

    def intro_card(self):
        """The opening title card (contract v4a), saved on the project for the stitch; waits for its sting."""
        if not self.p.get("title_intro"):
            return None
        rec = self.r.setdefault("title_intro", {})
        g = self.db.get(Generation, rec.get("music_id") or "") if rec.get("music_id") else None
        if g is not None and g.status in ("queued", "generating") and g.job_id:
            return Wait([g.job_id], "Scoring the opening title")
        music = g.id if g is not None and g.status in ("ready", "approved") else None
        c = ti.card(self.project, (self.r.get("outline") or {}).get("title_local") or "", self.language, music)
        self.project.settings = {**(self.project.settings or {}), "title_intro": c}
        rec.update(card=c)
        return c

    def stage_upscale(self):
        want = self.p.get("upscale")
        if not want:
            return Skip("Not requested")
        db = self.db
        st = self.r.setdefault("upscale", {})
        if st.get("job_id"):
            job = db.get(Job, st["job_id"])
            if job is not None and job.status in ("queued", "running"):
                return Wait([job.id], "Upscaling the film")
            if job is not None and job.status == "done":
                if job.generation_id:
                    self.r["final_render_id"] = job.generation_id
                return None
            raise StageFailed(f"Upscaling failed: {(job.error if job else None) or 'the job disappeared'} "
                              f"(the stitched film is still available)")
        source = db.get(Generation, self.r.get("final_render_id") or "")
        if source is None:
            raise StageFailed("There's no stitched film to upscale")
        entry = upscale_entry()
        if entry is None:
            return Skip("Upscaling isn't available on this server yet")
        try:
            job = entry(db, source, want.get("engine"), want.get("target") or "1080p")
        except UpscaleUnavailable as e:
            return Skip(f"Upscale unavailable: {e}")
        job.payload = {**(job.payload or {}), "parent_job_id": self.job.id}
        st["job_id"] = job.id
        return Wait([job.id], "Upscaling the film")


# ---------------------------------------------------------------- upscale adapter

def upscale_entry():
    """Adapter over app.upscale (built separately): returns queue(db, source_render, engine, target) -> Job,
    raising Skip-worthy errors as UpscaleUnavailable, or None when the module isn't there."""
    try:
        from app import upscale
    except ImportError:
        return None
    fn = getattr(upscale, "queue_upscale", None)
    if fn is None:
        return None
    err = getattr(upscale, "UpscaleError", RuntimeError)

    def queue(db, source, engine, target):
        try:
            return fn(db, source, engine, target, flow="autopilot")
        except err as e:
            raise UpscaleUnavailable(str(e)) from e

    return queue


class UpscaleUnavailable(RuntimeError):
    pass


# ---------------------------------------------------------------- worker entry points

def handle_autopilot(ctx) -> dict:
    W = _w()
    ap = Autopilot(ctx)
    try:
        return ap.run()
    except (W.JobDeferred, W.WorkerStopping):
        raise
    except W.JobCancelled:
        ap.db.rollback()
        ap.db.refresh(ap.job)
        r = copy.deepcopy(ap.job.result or {})
        for st in r.get("stages", []):
            if st["key"] == ap.current and st["status"] == "running":
                st.update(status="pending", detail="Cancelled")
        r["waiting_on"] = []
        ap.job.result = r
        flag_modified(ap.job, "result")
        ap.db.commit()
        raise
    except Exception as e:
        log.exception("autopilot %s failed in %s", ap.job.id, ap.current)
        raise RuntimeError(ap.fail(e)) from e


def wake_parent(db: Session, job: Job) -> None:
    """Worker hook: when a child finishes, put a waiting autopilot back at normal priority
    once nothing it waits on is still queued or running."""
    pid = (job.payload or {}).get("parent_job_id")
    if not pid:
        return
    parent = db.get(Job, pid)
    if parent is None or parent.status != "queued" or parent.priority != WAIT_PRIORITY:
        return
    ids = (parent.result or {}).get("waiting_on") or []
    busy = db.scalar(select(func.count()).select_from(Job).where(
        Job.id.in_(ids), Job.status.in_(("queued", "running")))) if ids else 0
    if not busy:
        parent.priority = 0


def cancel_children(db: Session, job: Job) -> None:
    """API cancel of an autopilot: its queued children go too, running ones are flagged for the worker."""
    r = job.result or {}
    ids = list(r.get("waiting_on") or []) + list(r.get("children") or [])
    if r.get("inline_job_id"):
        ids.append(r["inline_job_id"])
    if not ids:
        return
    now = utcnow()
    for child in db.scalars(select(Job).where(Job.id.in_(ids), Job.status.in_(("queued", "running")))).all():
        was_running = child.status == "running"
        child.status = "cancelled"
        child.message = "Cancelling…" if was_running else "Cancelled"
        if not was_running:
            child.finished_at = now
            g = db.get(Generation, child.generation_id) if child.generation_id else None
            if g is not None and g.status in ("queued", "generating"):
                g.status = "failed"


def on_retry(job: Job) -> None:
    job.priority = 0
    if job.result:
        # tries that failed before now (a full GPU, a dead server) don't spend the resumed job's budget
        job.result = {**job.result, "waiting_on": [], "resumed_at": utcnow().isoformat()}
        if isinstance(job.result.get("stitch"), dict):
            job.result["stitch"] = {**job.result["stitch"], "attempts": 0}
