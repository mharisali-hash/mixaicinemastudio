"""Bulk batches: the hidden workspace, uploads, queueing one picture, pause / cancel / retry, deleting.

Everything a batch makes lives in one workspace nobody is a member of. The Library, the job tray and the
event stream are all per workspace, so thousands of dataset pictures never show up in anyone's studio, the
admin's included, and no listing needed a new filter.
"""
import csv
import io
import logging
import shutil
import uuid
from pathlib import Path, PurePosixPath

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import content_policy as cp
from app import library as lib
from app import models_catalog as mc
from app import prompt_enhance, prompt_lists, uploads
from app.bulk import people as bulk_people
from app.config import get_settings
from app.limits import PROMPT_MAX
from app.models import BulkBatch, BulkItem, Generation, Job, MediaItem, Workspace, new_id, utcnow
from app.services import enqueue_generation

log = logging.getLogger("mixai.bulk")

ACTIONS = ("cutout", "edit", "remove")
RUN_JOB = "bulk_run"
EXPORT_JOB = "bulk_export"
# below everything else in the queue, the autopilot's own waits (-20) included: any request made while a
# batch runs, from the app, MCP or the REST API, the admin's own too, is claimed before the next picture
BULK_PRIORITY = -30
# the orchestrator waits below its own children, so a worker that serves every lane runs them first
BULK_WAIT = -40
SAMPLE_PRIORITY = 0  # the admin is sitting there waiting for the three previews
NO_WORDS = "Say what to remove first, e.g. men, the dog, the text"
LIVE = ("queued", "running")
_WS_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "https://jafat.ai/bulk-datasets"))


def workspace(db: Session) -> str:
    if db.get(Workspace, _WS_ID) is None:
        db.add(Workspace(id=_WS_ID, name="Bulk datasets", owner_user_id=None))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()  # another upload made it first
    return _WS_ID


def get_batch(db: Session, batch_id: str) -> BulkBatch:
    b = db.get(BulkBatch, batch_id)
    if b is None:
        raise HTTPException(404, "Batch not found")
    return b


def counts(db: Session, batch_id: str) -> dict[str, int]:
    rows = db.execute(select(BulkItem.status, func.count()).where(BulkItem.batch_id == batch_id)
                      .group_by(BulkItem.status)).all()
    out = {s: 0 for s in ("uploaded", "queued", "running", "done", "review", "failed", "cancelled")}
    out.update({s: n for s, n in rows})
    out["total"] = sum(n for _, n in rows)
    return out


# ---------------------------------------------------------------- options

def clean_options(action: str, raw: dict, *, admin_text_check=True) -> dict:
    opts: dict = {}
    if action == "edit":
        # line breaks stay: an instruction "as it is" may hold lists to take one item from per picture
        text = "\n".join(" ".join(ln.split()) for ln in str(raw.get("instruction") or "").splitlines()
                          if ln.strip())[:PROMPT_MAX]
        opts["instruction"] = text
        opts["magic_prompt"] = raw.get("magic_prompt") if raw.get("magic_prompt") in ("off", "auto", "on") else "off"
        opts["negative"] = " ".join(str(raw.get("negative") or "").split())[:PROMPT_MAX]
        aspect = raw.get("aspect") or ""
        try:
            if people := bulk_people.clean(raw.get("people")):
                opts["people"] = people
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        if aspect and aspect not in lib.ASPECTS:
            raise HTTPException(422, f"Unknown shape '{aspect}'")
        opts["aspect"] = aspect
        if raw.get("model"):
            mc.get(raw["model"], "edit")  # 422 for an unknown or switched-off model
            opts["model"] = raw["model"]
        if raw.get("seed") is not None:
            opts["seed"] = int(raw["seed"]) % 2**31
        if text and admin_text_check:
            screen(text)
        for k in ("outfit", "extra", "background_text"):
            if admin_text_check and (opts.get("people") or {}).get(k):
                screen(opts["people"][k])
    elif action == "remove":
        # the words may come later, as an instruction may: start() asks for them
        opts["words"] = " ".join(str(raw.get("words") or "").split())[:PROMPT_MAX]
        if opts["words"] and admin_text_check:
            screen(f"Remove {opts['words']}")
    else:
        opts["feather"] = round(max(0.0, min(20.0, float(raw.get("feather", 0.6) or 0))), 2)
    if action in ("edit", "remove"):
        from app.bulk.check import clean as clean_check

        if rule := clean_check(raw.get("check")):
            opts["check"] = rule
    opts["keywords"] = " ".join(str(raw.get("keywords") or "").split())[:PROMPT_MAX]
    return opts


def screen(text: str) -> None:
    """Admins may build datasets the sexual-words rule would stop, never pictures of revered figures. The
    worker checks every prompt again; this only catches a bad instruction before thousands of jobs queue."""
    if why := cp.child_refusal(text):
        raise HTTPException(422, why)
    if cp.revered_words(text) and cp.prompt_refusal(text, admin=True):
        raise HTTPException(422, cp.RELIGIOUS_MSG)


def instruction_for(batch: BulkBatch, item: BulkItem, db: Session | None = None) -> str:
    if item.instruction:
        return item.instruction.strip()
    opts = batch.options or {}
    text = (opts.get("instruction") or "").strip()
    parsed = prompt_lists.parse(text) if db is not None and opts.get("magic_prompt", "off") == "off" else None
    if parsed is None:
        return " ".join(text.split())
    # this picture's place in the batch picks its scene / pose, so the batch walks through the lists
    # (seq counts from 1)
    return prompt_lists.pick_one(parsed, max(0, (item.seq or 1) - 1))


def keywords_for(batch: BulkBatch, item: BulkItem) -> str:
    return (item.keywords if item.keywords is not None else (batch.options or {}).get("keywords") or "").strip()


# ---------------------------------------------------------------- uploads

def _images_only(media_type: str) -> int:
    return uploads.limit_for(media_type) if media_type.startswith("image/") else 0


def _too_big(media_type: str | None) -> HTTPException:
    if media_type and not media_type.startswith("image/"):
        return HTTPException(415, "Bulk takes pictures only")
    return uploads._too_big(media_type)


IMAGES = uploads.Profile(uploads.sniff, _images_only, _too_big,
                         "PNG, JPEG or WebP pictures up to 40 MB, or RAW, HEIC or TIFF photos up to 250 MB",
                         uploads.PHOTO_MAX)


def clean_name(raw: str) -> str:
    """A folder upload's relative path, kept so the export can mirror the admin's folders; never '..'."""
    parts = [p for p in PurePosixPath((raw or "").replace("\\", "/")).parts if p not in ("", ".", "..", "/")]
    return "/".join(parts)[-500:] or "picture"


def check_disk(extra_bytes: int = 0) -> None:
    s = get_settings()
    free = shutil.disk_usage(s.data_dir if s.data_dir.exists() else s.data_dir.parent).free
    if free - extra_bytes < s.bulk_disk_reserve_gb * 1024**3:
        raise HTTPException(507, f"The server has {free / 1024**3:.0f} GB free; bulk uploads stop at "
                                 f"{s.bulk_disk_reserve_gb} GB so the studio keeps working. Export and delete "
                                 "an old batch, or free some space.")


def arrived(db: Session, batch_id: str, files: list[tuple[str, int]]) -> list[str]:
    """Which of these (name, size) pairs are already in the batch: a reselected folder resumes from here."""
    names = {clean_name(n) for n, _ in files}
    have = set(db.execute(select(BulkItem.filename, BulkItem.size)
                          .where(BulkItem.batch_id == batch_id, BulkItem.filename.in_(names))).all())
    return [n for n, size in files if (clean_name(n), size) in have]


def find_item(db: Session, batch_id: str, name: str, size: int) -> BulkItem | None:
    return db.scalars(select(BulkItem).where(BulkItem.batch_id == batch_id, BulkItem.filename == name,
                                             BulkItem.size == size)).first()


def add_upload(db: Session, batch: BulkBatch, user_id: str, got: uploads.Received, name: str) -> tuple[BulkItem, bool]:
    """(item, was it already there). Runs in a threadpool: the importer probes, converts and makes thumbs."""
    from app.catalogue import importer

    have = find_item(db, batch.id, name, got.size)
    if have is not None:
        got.path.unlink(missing_ok=True)
        return have, True
    folder, rel = lib.media_dir(batch.workspace_id)
    got.filename = PurePosixPath(name).name
    media, _ = importer.store(db, batch.workspace_id, user_id, got, folder, rel)
    seq = (db.scalar(select(func.max(BulkItem.seq)).where(BulkItem.batch_id == batch.id)) or 0) + 1
    item = BulkItem(batch_id=batch.id, seq=seq, filename=name, size=got.size, sha256=got.sha256,
                    media_id=media.id, source_gen_id=media.generation_id, status="uploaded")
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        # the same file sent twice at once (a retried request): keep the first
        db.rollback()
        lib.delete_item(db, db.get(MediaItem, media.id))
        db.commit()
        return find_item(db, batch.id, name, got.size), True
    return item, False


def apply_prompts(db: Session, batch: BulkBatch, data: bytes) -> dict:
    """A CSV (filename, instruction, keywords) for per-picture prompts. Names match the uploaded path, or just
    the file name when that is unique in the batch."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "Save the CSV as UTF-8") from None
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise HTTPException(422, "The CSV has no rows (the first line should be: filename,instruction,keywords)")
    cols = {c.strip().lower(): c for c in rows[0].keys() if c}
    fcol = cols.get("filename") or cols.get("file") or cols.get("name")
    icol = cols.get("instruction") or cols.get("prompt") or cols.get("caption")
    kcol = cols.get("keywords") or cols.get("tags")
    if not fcol or not (icol or kcol):
        raise HTTPException(422, "The CSV needs a filename column and an instruction or keywords column")
    items = db.scalars(select(BulkItem).where(BulkItem.batch_id == batch.id)).all()
    by_path = {i.filename.lower(): i for i in items}
    by_base: dict[str, list[BulkItem]] = {}
    for i in items:
        by_base.setdefault(PurePosixPath(i.filename).name.lower(), []).append(i)
    matched, unmatched, checked = 0, [], set()
    for row in rows:
        key = clean_name(row.get(fcol) or "").lower()
        item = by_path.get(key)
        if item is None and len(by_base.get(PurePosixPath(key).name, [])) == 1:
            item = by_base[PurePosixPath(key).name][0]
        if item is None:
            unmatched.append(row.get(fcol) or "")
            continue
        if icol:
            instr = " ".join((row.get(icol) or "").split())[:PROMPT_MAX] or None
            if instr and instr not in checked:
                screen(instr)
                checked.add(instr)
            item.instruction = instr
        if kcol:
            item.keywords = " ".join((row.get(kcol) or "").split())[:PROMPT_MAX] or None
        matched += 1
    db.commit()
    return {"rows": len(rows), "matched": matched, "unmatched": unmatched[:50], "unmatched_count": len(unmatched)}


# ---------------------------------------------------------------- queueing one picture

def _edit_job(db: Session, batch: BulkBatch, item: BulkItem, source: Generation, fix: dict | None = None) -> Job:
    """fix: {"text": ..., "of": failed generation} edits a result that failed its check instead of the upload."""
    opts = batch.options or {}
    text = fix["text"] if fix else instruction_for(batch, item, db)
    people = opts.get("people")
    if fix:
        people = {**people, "fix": True} if people and fix["text"] == PEOPLE_FIX else None
    if people and (fix or not item.instruction):
        # the job looks at the picture first and writes the real instruction (app.bulk.people)
        text = PEOPLE_FIX
    if not text:
        raise ValueError("No instruction for this picture")
    model, chosen = mc.choose(opts.get("model") or None, "edit", text, refs=1)
    if opts.get("aspect") and not fix:
        w, h = lib.size_for_aspect(opts["aspect"])
    else:
        sw, sh = lib._image_dims(source)
        w, h = lib.size_for_ratio(sw, sh) if sw and sh else lib.size_for_aspect("1:1")
    params = {"width": w, "height": h, "aspect": opts.get("aspect") or None, "instruction": text,
              "edit_of": [{"media_id": item.media_id, "generation_id": source.id}], "reference_ids": [source.id],
              "model": model.id, "created_by": {"user_id": batch.user_id, "flow": "bulk"},
              "magic_prompt": prompt_enhance.marker(opts.get("magic_prompt") or "off", False, "edit"),
              "user_prompt": text, "bulk": {"batch_id": batch.id, "item_id": item.id,
                                            **({"fix_of": fix["of"].id} if fix else {})}, **chosen}
    if opts.get("negative"):
        params["negative"] = opts["negative"]
    if people and (fix or not item.instruction):
        params["bulk_people"] = {**people, "status": "pending"}
    if fix or (people and not item.instruction):
        # the written instruction is already plain; nothing for the prompt writer to do
        params["magic_prompt"] = prompt_enhance.marker("off", False, "edit")
    out = MediaItem(id=new_id(), workspace_id=batch.workspace_id, kind="image", origin="generated",
                    title=PurePosixPath(item.filename).stem[:300], tags=[], width=w, height=h)
    db.add(out)
    db.flush()
    seed = opts.get("seed")
    if seed is not None and item.attempts:
        seed = (seed + item.attempts) % 2**31  # a remake after a failed check needs a different picture
    g = enqueue_generation(db, workspace_id=batch.workspace_id, project_id=None, target_type="media",
                           target_id=out.id, kind="image", prompt=text, params=params, seed=seed)
    out.generation_id = g.id
    return db.get(Job, g.job_id)


def _remove_job(db: Session, batch: BulkBatch, item: BulkItem, source: Generation) -> Job:
    from app import image_tools as it

    tool = it.TOOLS["remove"]
    if why := it.unavailable(tool):
        raise ValueError(f"{tool.label} can't run: {why}")
    try:
        rec = it.build_params(db, batch.workspace_id, tool, None, "", [source], batch.options or {}, None)
    except it.ToolError as e:
        raise ValueError(str(e)) from None
    w, h = rec["inputs"]["width"], rec["inputs"]["height"]
    text = f"Remove {rec['inputs']['words']}"
    params = {"width": w, "height": h, "image_tool": rec, "instruction": text,
              "edit_of": [{"media_id": item.media_id, "generation_id": source.id}],
              "created_by": {"user_id": batch.user_id, "flow": "bulk"}, "user_prompt": text,
              "bulk": {"batch_id": batch.id, "item_id": item.id}}
    out = MediaItem(id=new_id(), workspace_id=batch.workspace_id, kind="image", origin="generated",
                    title=PurePosixPath(item.filename).stem[:300], tags=[], width=w, height=h)
    db.add(out)
    db.flush()
    g = enqueue_generation(db, workspace_id=batch.workspace_id, project_id=None, target_type="media",
                           target_id=out.id, kind="image", prompt=text, params=params)
    out.generation_id = g.id
    return db.get(Job, g.job_id)


def queue_item(db: Session, batch: BulkBatch, item: BulkItem, *, priority: int, parent_job_id: str | None = None) -> Job | None:
    """The item's generate job, built the same way Cutout and Image Edit build theirs. None (and the item
    marked failed) when the picture can't be queued at all."""
    from app.photo import restore

    source = db.get(Generation, item.source_gen_id or "")
    try:
        if source is None or not source.file_path:
            raise ValueError("The uploaded picture is missing")
        if batch.action == "cutout":
            edge = {"feather": (batch.options or {}).get("feather", 0.6)}
            job = restore.queue_tool(db, source, "cutout", {"edge": edge, "op": "replace"}, batch.user_id)
        elif batch.action == "remove":
            job = _remove_job(db, batch, item, source)
        else:
            job = _edit_job(db, batch, item, source)
    except (ValueError, HTTPException, restore.RestoreError) as e:
        item.status, item.error = "failed", getattr(e, "detail", None) or str(e)
        item.finished_at = utcnow()
        return None
    return _attach(batch, item, job, priority, parent_job_id)


def _attach(batch: BulkBatch, item: BulkItem, job: Job, priority: int, parent_job_id: str | None = None) -> Job:
    job.priority = priority
    job.user_id = batch.user_id
    job.payload = {**(job.payload or {}), "bulk_item_id": item.id, "bulk_batch_id": batch.id,
                   **({"parent_job_id": parent_job_id} if parent_job_id else {})}
    item.job_id = job.id
    item.status = "queued"
    item.error = None
    item.result_gen_id = None
    item.prompt_used = None
    item.finished_at = None
    item.attempts += 1
    return job


def sync_item(db: Session, item: BulkItem, job: Job) -> None:
    """Copy a finished child job onto its item."""
    if job.status in LIVE:
        item.status = job.status
        return
    item.finished_at = job.finished_at or utcnow()
    if job.status == "done":
        g = db.get(Generation, job.generation_id or "")
        item.status, item.error = "done", None
        item.result_gen_id = g.id if g is not None else None
        item.prompt_used = (g.prompt if g is not None else None) or None
        if g is not None:
            _drop_fixed(db, g)
        verdict = ((g.params or {}).get("bulk_check") if g is not None else None) or {}
        if verdict.get("ok") is False:
            _failed_check(db, item, g, verdict, job)
    elif job.status == "failed":
        item.status, item.error = "failed", (job.error or "Failed")[:2000]
        g = db.get(Generation, job.generation_id or "")
        if g is not None and (old := db.get(Generation, ((g.params or {}).get("bulk") or {}).get("fix_of") or "")):
            # the fix itself didn't run: the picture that failed its check waits for a person instead
            item.status, item.result_gen_id = "review", old.id
            item.error = f"The fix didn't run: {(job.error or 'failed')[:300]}"
    else:
        item.status = "cancelled"


REMAKES = 1  # after a failed check: one more go (a fix of that result, or another seed), then a person looks
# a fix written by the people check: it looks at the failed result and names who to remove
PEOPLE_FIX = "Waiting for the people check"


def _drop_fixed(db: Session, g: Generation) -> None:
    """A fix is a new picture made from the one that failed its check; the failed one goes."""
    old = db.get(Generation, ((g.params or {}).get("bulk") or {}).get("fix_of") or "")
    out = db.get(MediaItem, old.target_id) if old is not None and old.target_type == "media" else None
    if out is not None and out.workspace_id == g.workspace_id:
        lib.delete_item(db, out)


def _failed_check(db: Session, item: BulkItem, g: Generation, verdict: dict, job: Job | None = None) -> None:
    batch = db.get(BulkBatch, item.batch_id)
    said = f"The check answered {verdict.get('answer')} to: {verdict.get('question')}"
    opts = (batch.options or {}) if batch is not None else {}
    already_fixed = bool(((g.params or {}).get("bulk") or {}).get("fix_of"))
    fix = (opts.get("check") or {}).get("fix") or (PEOPLE_FIX if opts.get("people") else None)
    if batch is not None and batch.action == "edit" and fix and not already_fixed:
        # edit the picture that failed, rather than making the same mistake again from the upload; try-outs too
        try:
            new = _edit_job(db, batch, item, g, fix={"text": fix, "of": g})
        except (ValueError, HTTPException) as e:
            item.status, item.error = "review", f"{said}. The fix couldn't start: {getattr(e, 'detail', e)}"[:2000]
            return
        _attach(batch, item, new, job.priority if job is not None else SAMPLE_PRIORITY)
        item.error = said[:2000]
        return
    # LaMa gives the same picture every time, and a preview's verdict is for the admin to see
    if batch is not None and batch.action == "edit" and not fix and not item.sample and item.attempts <= REMAKES:
        out = db.get(MediaItem, g.target_id) if g.target_type == "media" else None
        if out is not None and out.workspace_id == batch.workspace_id:
            lib.delete_item(db, out)
        item.status, item.error, item.job_id, item.finished_at = "uploaded", None, None, None
        item.result_gen_id = item.prompt_used = None
        return
    item.status, item.error = "review", said[:2000]


def keep(db: Session, item: BulkItem) -> None:
    if item.status != "review":
        raise HTTPException(409, "Only a picture waiting for review can be kept")
    item.status, item.error = "done", None


def remake(db: Session, batch: BulkBatch, item: BulkItem) -> None:
    if item.status != "review":
        raise HTTPException(409, "Only a picture waiting for review can be remade")
    g = db.get(Generation, item.result_gen_id or "")
    out = db.get(MediaItem, g.target_id) if g is not None and g.target_type == "media" else None
    if out is not None and out.workspace_id == batch.workspace_id:
        lib.delete_item(db, out)
    item.status, item.error, item.job_id, item.finished_at = "uploaded", None, None, None
    item.result_gen_id = item.prompt_used = None
    item.sample = False


COMFY_DOWN = "no healthy ComfyUI"  # app.drivers.comfy_client.pick_client, after the driver's start wait
COMFY_DOWN_NOTE = ("Paused by itself: ComfyUI stopped answering. Restart it in Settings → ComfyUI, then press "
                   "Resume. Nothing was lost; the pictures it couldn't make are back in line.")


def on_job_finished(db: Session, job: Job) -> None:
    """Worker hook: a bulk picture ended. Its item is updated and a waiting orchestrator tops the queue up."""
    item_id = (job.payload or {}).get("bulk_item_id")
    if not item_id:
        return
    item = db.get(BulkItem, item_id)
    if item is None or item.job_id != job.id:
        return
    sync_item(db, item, job)
    batch = db.get(BulkBatch, item.batch_id)
    if job.status == "failed" and COMFY_DOWN in (job.error or ""):
        # not the picture's fault: back in line, the try doesn't count, and the whole batch stops rather than
        # failing every remaining picture the same way
        item.status, item.error, item.job_id, item.finished_at = "uploaded", None, None, None
        item.attempts = max(0, item.attempts - 1)
        if batch is not None and batch.status == "running":
            pause(db, batch)
            batch.note = COMFY_DOWN_NOTE
        return
    run = db.get(Job, batch.run_job_id) if batch is not None and batch.run_job_id else None
    if run is not None and run.status == "queued" and run.priority == BULK_WAIT:
        run.priority = BULK_PRIORITY


# ---------------------------------------------------------------- run, pause, cancel

def live_run(db: Session, batch: BulkBatch) -> Job | None:
    j = db.get(Job, batch.run_job_id) if batch.run_job_id else None
    return j if j is not None and j.status in LIVE else None


def start(db: Session, batch: BulkBatch) -> Job:
    if not db.scalar(select(func.count()).select_from(BulkItem).where(BulkItem.batch_id == batch.id)):
        raise HTTPException(422, "Upload some pictures first")
    if batch.action == "edit" and not (batch.options or {}).get("instruction") \
            and not (batch.options or {}).get("people") and not db.scalar(
            select(func.count()).select_from(BulkItem).where(BulkItem.batch_id == batch.id,
                                                            BulkItem.instruction.is_not(None))):
        raise HTTPException(422, "Write the instruction first")
    if batch.action == "remove" and not (batch.options or {}).get("words"):
        raise HTTPException(422, NO_WORDS)
    batch.status, batch.note = "running", None
    job = live_run(db, batch)
    if job is not None:
        return job
    job = Job(workspace_id=batch.workspace_id, type=RUN_JOB, priority=BULK_PRIORITY, user_id=batch.user_id,
              payload={"batch_id": batch.id}, message="Waiting for a worker")
    db.add(job)
    db.flush()
    batch.run_job_id = job.id
    return job


def _unqueue(db: Session, batch: BulkBatch, *, to: str) -> int:
    """Take the batch's waiting pictures off the queue. A picture already rendering finishes (pause) or is
    stopped at its next progress tick (cancel)."""
    now = utcnow()
    n = 0
    items = db.scalars(select(BulkItem).where(BulkItem.batch_id == batch.id, BulkItem.status.in_(LIVE))).all()
    for item in items:
        job = db.get(Job, item.job_id or "")
        if job is None:
            item.status = to
            continue
        if job.status == "queued" or (to == "cancelled" and job.status == "running"):
            running = job.status == "running"
            job.status = "cancelled"
            job.message = "Cancelling…" if running else "Cancelled"
            if not running:
                job.finished_at = now
                g = db.get(Generation, job.generation_id or "")
                if g is not None and g.status in ("queued", "generating"):
                    g.status = "failed"
                # paused pictures go back to the start of the line, and the try doesn't count
                item.status = to
                if to == "uploaded":
                    item.attempts = max(0, item.attempts - 1)
                    item.job_id = None
            n += 1
    return n


def pause(db: Session, batch: BulkBatch) -> None:
    batch.status = "paused"
    run = live_run(db, batch)
    if run is not None and run.status == "queued":
        run.status, run.message, run.finished_at = "cancelled", "Paused", utcnow()
    _unqueue(db, batch, to="uploaded")


def cancel(db: Session, batch: BulkBatch) -> None:
    batch.status = "cancelled"
    run = live_run(db, batch)
    if run is not None:
        run.status, run.message = "cancelled", "Cancelled"
        if run.finished_at is None and run.started_at is None:
            run.finished_at = utcnow()
    _unqueue(db, batch, to="cancelled")


def retry_failed(db: Session, batch: BulkBatch) -> int:
    n = db.execute(update(BulkItem).where(BulkItem.batch_id == batch.id,
                                          BulkItem.status.in_(("failed", "cancelled")))
                   .values(status="uploaded", error=None, job_id=None)).rowcount
    return n or 0


def preview(db: Session, batch: BulkBatch, n: int = 3) -> list[BulkItem]:
    """Three pictures at normal priority so the admin sees the result before committing thousands."""
    if live_run(db, batch) is not None:
        raise HTTPException(409, "The batch is running; pause it to try new settings")
    picks = db.scalars(select(BulkItem).where(BulkItem.batch_id == batch.id, BulkItem.sample.is_(True))
                       .order_by(BulkItem.seq)).all()
    if len(picks) < n:
        picks += db.scalars(select(BulkItem).where(BulkItem.batch_id == batch.id, BulkItem.sample.is_(False),
                                                   BulkItem.status == "uploaded")
                            .order_by(BulkItem.seq).limit(n - len(picks))).all()
    if not picks:
        raise HTTPException(422, "Upload some pictures first")
    if batch.action == "remove" and not (batch.options or {}).get("words"):
        raise HTTPException(422, NO_WORDS)
    for item in picks:
        old = db.get(Job, item.job_id or "")
        if old is not None and old.status in LIVE:
            continue
        item.sample = True
        queue_item(db, batch, item, priority=SAMPLE_PRIORITY)
    return picks


def options_changed(db: Session, batch: BulkBatch) -> None:
    """New settings: the samples made with the old ones are redone by the next preview or run."""
    db.execute(update(BulkItem).where(BulkItem.batch_id == batch.id, BulkItem.sample.is_(True),
                                      BulkItem.status.in_(("done", "failed", "cancelled")))
               .values(status="uploaded", result_gen_id=None, prompt_used=None, error=None, job_id=None))


# ---------------------------------------------------------------- delete

def delete(db: Session, batch: BulkBatch) -> int:
    cancel(db, batch)
    db.flush()
    ids = set()
    for item in db.scalars(select(BulkItem).where(BulkItem.batch_id == batch.id)).all():
        ids.add(item.media_id)
        if item.result_gen_id:
            g = db.get(Generation, item.result_gen_id)
            if g is not None and g.target_type == "media":
                ids.add(g.target_id)
    n = 0
    for mid in filter(None, ids):
        m = db.get(MediaItem, mid)
        if m is not None and m.workspace_id == batch.workspace_id:
            lib.delete_item(db, m)
            n += 1
    from app.bulk.export import remove_exports

    remove_exports(db, batch)
    db.delete(batch)
    return n


def item_file(db: Session, gen_id: str | None) -> Path | None:
    g = db.get(Generation, gen_id or "")
    if g is None or not g.file_path:
        return None
    p = get_settings().data_dir / g.file_path
    return p if p.is_file() else None
