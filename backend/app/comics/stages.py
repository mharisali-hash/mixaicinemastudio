"""The comic's stage machine: story -> cast -> panels -> pages, straight through to the finished book.

The same pattern as a Poetry Short (app.poetry.stages), whose loop it borrows: the `comic_book` job writes the
story itself, queues every picture as a job pointing back at it, and steps aside while they are drawn. All it
knows is on the Comic row, so a retry or a restart carries on where it stopped.
"""
import copy
import logging
import re

from sqlalchemy.orm.attributes import flag_modified

from app import content_policy as cp
from app.autopilot import StageFailed, Wait
from app.comics import art
from app.comics import look as lk
from app.comics import script as sc
from app.comics import service as svc
from app.llm import LLMError
from app.models import Comic, Generation, Job
from app.poetry.stages import Run as StageRun, _iso, _w, readable
from app.services import generation_file

log = logging.getLogger("mixai.comics")
TECHNICAL = re.compile(r"[\\/_{}\[\]<>]|Error\b|Errno|http|out of memory", re.I)


class Run(StageRun):
    service = svc

    def __init__(self, ctx):
        self.ctx, self.db, self.job = ctx, ctx.db, ctx.job
        self.ps = self.c = self.db.get(Comic, (self.job.payload or {}).get("comic_id") or "")
        if self.c is None or self.c.workspace_id != self.job.workspace_id:
            raise StageFailed("This comic no longer exists")
        self.r = copy.deepcopy(self.job.result or {})
        self.current = None
        self.message = ""
        self.spins = 0
        if self.r.get("resumed_at") and self.r["resumed_at"] != self.r.get("resumed"):
            self.r["resumed"] = self.r["resumed_at"]
            svc.fresh_tries(self.db, self.c)

    @property
    def st(self) -> dict:
        return svc.settings_of(self.c)

    def keys(self) -> tuple[str, ...]:
        return svc.STAGE_KEYS

    def children(self, ids: list[str]) -> None:
        # a cancel stops all of the book's pictures, not only the page being waited on (autopilot.cancel_children)
        self.r["children"] = ids

    def allowed(self, text: str) -> None:
        # comics are for everyone, so adult mode and admin rights don't loosen the words here
        why = cp.prompt_refusal(text, admin=False, tick=self.tick)
        if why:
            raise StageFailed(why)

    # ---------------------------------------------------------------- story
    def stage_story(self, _reviewed):
        c, st = self.c, self.st
        cover = bool(st["cover"]) and st["pages"] > 1
        n = st["pages"] - (1 if cover else 0)
        story = copy.deepcopy(c.story or {})
        if not story.get("plan"):
            self.tick(0.02, "Planning the story")
            self.allowed(f"{st['title']} {st['idea']} {st['script']}")
            story = sc.write_outline(st, c.language, art.saved_cast(self.db, c), n, tick=self.tick)
            if sc.is_rtl(c.language) and not st["title"]:
                from app import aerab

                story["title"] = aerab.finish_sync(story["title"], c.language, tick=self.tick, what="title").text
            self.allowed(" ".join([story["title"], story["place"], story["cover"], *story["plan"],
                                   *(m["look"] for m in story["cast"])]))
            c.title = story["title"][:200] or "Comic"
            svc.save_story(c, story)
            self.db.commit()
        pages = copy.deepcopy(c.pages or [])
        if cover and not pages:
            lead = [m["id"] for m in story["cast"]][:sc.MAX_IN_PANEL]
            panel = sc.new_panel(sc.PanelDraft(scene=story["cover"] or story["plan"][0], shot="wide"), story["cast"])
            panel["cast"] = lead
            pages.append(svc.new_page(0, [panel], "cover"))
        have = len([p for p in pages if p["kind"] == "page"])
        while have < n:
            count = min(sc.BATCH, n - have)
            self.tick(0.1 + 0.9 * have / n, f"Writing page {have + 1} of {n}")
            before = pages[-1] if have else None
            got = sc.write_pages(st, c.language, story, have + 1, count, before, tick=self.tick)
            self.allowed(" ".join(x for pg in got for q in pg for x in (q["scene"], *(ln["text"] for ln in q["lines"]))))
            for panels in got:
                have += 1
                pages.append(svc.new_page(have, panels))
            svc.save_pages(c, pages)
            self.db.commit()
        svc.save_pages(c, pages)

    # ---------------------------------------------------------------- characters
    def stage_cast(self, _reviewed):
        story = copy.deepcopy(self.c.story)
        used = {i for p in self.c.pages for q in p["panels"] for i in q["cast"]}
        waits = []
        for m in story["cast"]:
            if m["id"] not in used:
                continue
            g = self.db.get(Generation, m.get("gen") or "")
            if g is not None and g.status in svc.LIVE:
                waits.append(g.job_id)
                continue
            if g is not None and g.status in svc.FINISHED and readable(g):
                continue
            if m.get("tries", 0) >= svc.ATTEMPTS:
                m["tries"] = 0  # so "Try again" gets a fresh go
                why = self.why(g)
                svc.save_story(self.c, story)
                self.db.commit()
                raise StageFailed(f"{m['name']} couldn't be drawn: {why}")
            g = art.cast_request(self.db, self.job, self.c, m)
            m.update(gen=g.id, tries=m.get("tries", 0) + 1)
            waits.append(g.job_id)
        svc.save_story(self.c, story)
        self.children(waits)
        return Wait(waits, "Drawing the characters") if waits else None

    def why(self, g: Generation | None) -> str:
        job = self.db.get(Job, g.job_id or "") if g is not None else None
        err = (job.error if job else None) or ""
        if not err:
            return "no picture came back"
        # a refusal is worth reading; a path or a traceback line isn't, and shouldn't leave the server
        if TECHNICAL.search(err):
            log.warning("comic %s: %s", self.c.id, err)
            return "something went wrong while drawing it"
        return err[:300]

    # ---------------------------------------------------------------- panels
    def stage_panels(self, _reviewed):
        db, c = self.db, self.c
        pages = copy.deepcopy(c.pages)
        total = sum(len(p["panels"]) for p in pages)
        ready, waits, by_page = 0, [], []
        # empty scenes first, straight after the characters: they use the same model, and in page order each one made
        # the GPU swap models twice, 2-6 minutes each time (26 Dec, a third of a 47-panel book's pictures)
        for p in pages:
            for q in p["panels"]:
                if not q.get("gen") and not q.get("tries") and art.is_empty_scene(c, q):
                    q.update(gen=art.panel_request(db, self.job, c, p, q).id, tries=1, heads=None, error=None)
        for p in pages:
            mine = []
            for q in p["panels"]:
                g = db.get(Generation, q.get("gen") or "")
                if g is not None and g.status in svc.LIVE:
                    mine.append(g.job_id)
                    continue
                if g is not None and g.status in svc.FINISHED and readable(g):
                    if q.get("heads") is None and not self.looked(q, g):
                        g = None  # words drawn into the art: one more go
                    else:
                        ready += 1
                        continue
                if q.get("tries", 0) >= svc.ATTEMPTS:
                    q["error"] = self.why(g)
                    continue
                new = art.panel_request(db, self.job, c, p, q)
                q.update(gen=new.id, tries=q.get("tries", 0) + 1, heads=None, error=None)
                mine.append(new.job_id)
            waits += mine
            by_page.append(mine)
            if not mine and not p.get("drawn"):
                # finished pages show up while the rest are still being drawn
                svc.draw_page(db, c, p)
            svc.save_pages(c, pages)
            db.commit()
        self.children(waits)
        if waits:
            # wake for the next page that completes, not for the whole book
            return Wait(next(m for m in by_page if m), f"{ready} of {total} panels drawn")
        if not ready:
            why = next((q["error"] for p in pages for q in p["panels"] if q.get("error")), "no picture came back")
            for p in pages:
                for q in p["panels"]:
                    q["tries"] = 0
            svc.save_pages(c, pages)
            db.commit()
            raise StageFailed(f"The panels couldn't be drawn: {why}")
        return None

    def looked(self, q: dict, g: Generation) -> bool:
        """Finds the heads. False when the art came with writing in it and there is still a try left."""
        cast = [m for m in self.c.story["cast"] if m["id"] in q["cast"]]
        if not q["lines"] and not cast:
            q["heads"] = []
            return True
        look = lk.ask(generation_file(g), cast, tick=self.tick)
        if look is not None and look.has_writing and q.get("tries", 0) < svc.ATTEMPTS and not q.get("change"):
            return False
        q["heads"] = lk.heads_of(look, cast, q.get("sides") or {})
        return True

    # ---------------------------------------------------------------- pages
    def add_words(self) -> None:
        """Speech for the quiet pages of a finished book, over the art it has. Saved only once every page has its
        words, so a stop on the way leaves the book as it was."""
        c, story = self.c, copy.deepcopy(self.c.story)
        pages = copy.deepcopy(c.pages)
        before, new = None, []
        for i, p in enumerate(pages):
            if p["kind"] != "page":
                continue
            if sc.quiet(p["panels"]):
                self.tick(0.7 * i / len(pages), f"Writing speech for page {p['n']}")
                got = sc.add_dialogue(self.st, c.language, story, p["panels"], p["n"], before, tick=self.tick)
                if got:
                    p["drawn"] = False
                    new += got
            before = p
        if not new:
            raise StageFailed("The writer didn't come up with any speech; try again")
        self.allowed(" ".join(ln["text"] for ln in new))
        sc.finish_marks(new, c.language, self.tick)
        story.pop("add_words", None)
        story["talk_checked"] = True
        svc.save_story(c, story)
        svc.save_pages(c, pages)
        self.db.commit()

    def needs_words(self) -> bool:
        return (sc.wants_talk(self.st) and not (self.c.story or {}).get("talk_checked")
                and any(p["kind"] == "page" and sc.quiet(p["panels"]) for p in self.c.pages))

    def stage_pages(self, _reviewed):
        if (self.c.story or {}).get("add_words"):
            self.add_words()
        elif self.needs_words():
            # a writer that skipped the dialogue, or a story from before pages were checked for it (26 Dec): the book
            # gets one more go by itself, and is finished either way
            try:
                self.add_words()
            except (LLMError, StageFailed) as e:
                log.warning("comic %s keeps its quiet pages: %s", self.c.id, e)
                self.db.rollback()
        pages = copy.deepcopy(self.c.pages)
        for i, p in enumerate(pages):
            for q in p["panels"]:
                q.pop("change", None)
                q.pop("change_from", None)
            if not p.get("drawn"):
                self.tick(i / len(pages), f"Lettering page {i + 1} of {len(pages)}")
                svc.draw_page(self.db, self.c, p)
        svc.save_pages(self.c, pages)
        self.db.commit()
        self.tick(0.9, "Making the PDF")
        svc.pdf_file(self.db, self.c, "read")
        missing = sum(1 for p in pages for q in p["panels"] if q.get("error"))
        if missing:
            rec = self.rec()
            rec["detail"] = f"{missing} panel{'s' if missing > 1 else ''} couldn't be drawn; open the page to draw again"
            self.put(rec)


def handle(ctx) -> dict:
    W = _w()
    run = Run(ctx)
    try:
        return run.run()
    except (W.JobDeferred, W.WorkerStopping):
        raise
    except W.JobCancelled:
        run.db.rollback()
        c = run.db.get(Comic, run.c.id)
        if c is not None and run.current:
            svc.put_stage(c, run.current, {"status": "pending", "detail": "Cancelled"})
        run.db.commit()
        raise
    except Exception as e:
        log.exception("comic %s failed in %s", run.c.id, run.current)
        run.db.rollback()
        msg = str(e) or type(e).__name__
        if isinstance(e, LLMError):
            msg = ("The story writer is busy with other work. Try again in a while." if "didn't answer" in msg
                   else "The story writer couldn't be reached. Try again in a minute.")
        c = run.db.get(Comic, run.c.id)
        if c is not None and run.current:
            rec = svc.stage(c, run.current)
            rec.update(status="failed", detail=msg[:500], finished_at=_iso())
            svc.put_stage(c, run.current, rec)
        job = run.db.get(Job, run.job.id)
        job.result = {**(job.result or {}), "waiting_on": [], "children": []}
        flag_modified(job, "result")
        run.db.commit()
        raise RuntimeError(msg) from e
