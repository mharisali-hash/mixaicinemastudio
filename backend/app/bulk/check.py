"""Bulk "Check each picture": one yes/no question the vision model answers about every finished picture.

The admin writes the question ("Is any man still visible?") and says which answer means the edit failed.
The answer is put on the picture's generation (params.bulk_check) by the generate job itself, right after the
content checks; bulk.service.sync_item reads it and remakes the picture once with another seed, or sets it
aside as "review". No vision model, or no clear answer, and the picture stands: the check never fails a run.
"""
import logging
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, field_validator

from app.ads.vision import b64, vision_model
from app.config import get_settings
from app.llm import LLMError, chat_sync
from app.models import BulkBatch

log = logging.getLogger("mixai.bulk")

QUESTION_MAX = 300


def clean(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    q = " ".join(str(raw.get("question") or "").split())[:QUESTION_MAX]
    if not q:
        return None
    out = {"question": q, "fail_on": "no" if raw.get("fail_on") == "no" else "yes"}
    # what to do to a picture that fails: an edit of that result ("Remove every man; keep the rest the same")
    if fix := " ".join(str(raw.get("fix") or "").split())[:600]:
        out["fix"] = fix
    return out


class Answer(BaseModel):
    answer: str = ""

    @field_validator("answer", mode="before")
    @classmethod
    def _yes_no(cls, v):
        v = str(v or "").strip().lower()
        return "yes" if v.startswith("y") else "no" if v.startswith("n") else ""


def messages(img: Image.Image, question: str) -> list[dict]:
    return [{"role": "system", "content": "You check pictures. Answer only with JSON."},
            {"role": "user", "content": f"Look at the picture carefully. {question}\n"
                                        'Answer ONLY yes or no, as JSON {"answer": "yes"} or {"answer": "no"}.',
             "images": [b64(img)]}]


def run(ctx, gen, path: Path) -> None:
    bulk = (gen.params or {}).get("bulk") or {}
    batch = ctx.db.get(BulkBatch, bulk.get("batch_id") or "")
    rule = ((batch.options or {}).get("check") if batch is not None else None) or None
    if not rule:
        return
    verdict: dict = {"question": rule["question"], "fail_on": rule["fail_on"], "ok": None}
    model = vision_model()
    if model is None:
        verdict["why"] = "no vision model"
    else:
        try:
            with Image.open(path) as im:
                img = im.convert("RGB")
            res = chat_sync("vision", messages(img, rule["question"]), schema=Answer, temperature=0.0,
                            max_tokens=40, timeout=get_settings().vision_timeout_s, model=model,
                            tick=lambda: ctx.progress(0.99, "Checking the picture"))
            said = res.data.answer
            if said:
                verdict.update(answer=said, ok=said != rule["fail_on"])
            else:
                verdict["why"] = "no clear answer"
        except (LLMError, OSError) as e:
            log.warning("bulk check on %s: %s", gen.id, e)
            verdict["why"] = str(e)[:200]
    gen.params = {**(gen.params or {}), "bulk_check": verdict}
