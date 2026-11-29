"""Admin → Error log: every error the API and the workers log, grouped so the same problem is one row with a count.

Kept in its own SQLite file (data_dir/errors.db), not the app database: the errors worth catching include
"database is locked", and a log that needed that lock would lose exactly those. An admin marks a group fixed;
if it happens again it reopens with came_back set, so a fix that didn't hold is visible.
"""
import hashlib
import logging
import re
import sqlite3
import threading
import traceback
from datetime import datetime, timedelta, timezone

from app.config import get_settings

# below ERROR only these: the database lock watcher, re-queues and ComfyUI trouble. The rest of the warnings
# are ordinary (a refused prompt, a model that couldn't answer) and would bury the real ones
WARN_LOGGERS = ("mixai.db", "mixai.worker", "mixai.comfy", "mixai.bulk")
KEEP_FIXED_DAYS = 90
MAX_GROUPS = 2000
TRACE_MAX = 20_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS error_group (
    fp TEXT PRIMARY KEY, level TEXT, logger TEXT, title TEXT, sample TEXT, trace TEXT, source TEXT,
    count INTEGER NOT NULL DEFAULT 0, first_seen TEXT, last_seen TEXT,
    fixed_at TEXT, fixed_by TEXT, fixed_note TEXT, came_back INTEGER NOT NULL DEFAULT 0
)"""

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX = re.compile(r"\b[0-9a-f]{12,}\b", re.I)
_NUM = re.compile(r"\d+(\.\d+)?")
_QUOTED = re.compile(r"'[^']{0,200}'|\"[^\"]{0,200}\"")
_local = threading.local()


def _path():
    return get_settings().data_dir / "errors.db"


def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(_path(), timeout=5)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(SCHEMA)
    return con


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _shape(msg: str) -> str:
    # what stays the same each time it happens: ids, numbers and quoted values out
    s = _UUID.sub("<id>", msg)
    s = _HEX.sub("<hex>", s)
    s = _QUOTED.sub("<v>", s)
    return _NUM.sub("<n>", s)


def _where(exc_info) -> str:
    if not exc_info or not exc_info[2]:
        return ""
    frames = [f for f in traceback.extract_tb(exc_info[2]) if "/app/" in f.filename.replace("\\", "/")]
    f = frames[-1] if frames else None
    return f"{f.filename.replace(chr(92), '/').rsplit('/app/', 1)[-1]}:{f.name}" if f else ""


def _house_rule(record: logging.LogRecord) -> bool:
    # a refused prompt or a picture held for the age check is the rules working, not a fault; the moderation
    # log and Held for review already have them (the first row in the live log was a held video, 29 Nov)
    from app import content_policy as cp

    exc = record.exc_info[1] if record.exc_info else None
    return exc is not None and str(exc) in (cp.SEXUAL_MSG, cp.RELIGIOUS_MSG, cp.CHILD_MSG, cp.HELD_MSG)


def _restart_noise(record: logging.LogRecord) -> bool:
    # an update restarts the API with 3 s for open requests (a page's event stream never finishes on its own):
    # uvicorn reports the cut-off ones, every deploy, and the browser just reconnects
    exc = record.exc_info[1] if record.exc_info else None
    return "graceful shutdown" in record.getMessage() or "graceful shutdown" in str(exc or "")


def wanted(record: logging.LogRecord) -> bool:
    if _house_rule(record) or _restart_noise(record):
        return False
    if record.levelno >= logging.ERROR:
        return record.name.startswith(("mixai", "uvicorn.error"))
    return record.levelno >= logging.WARNING and record.name.startswith(WARN_LOGGERS)


def record(rec: logging.LogRecord, source: str) -> None:
    msg = rec.getMessage()
    first = msg.splitlines()[0] if msg else rec.levelname
    exc = rec.exc_info[1] if rec.exc_info else None
    # the exception's own first line names the real problem better than "job <id> failed"
    cause = f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}" if exc else ""
    key = "|".join((rec.name, _shape(first), _shape(cause), _where(rec.exc_info)))
    fp = hashlib.sha1(key.encode()).hexdigest()[:16]
    title = f"{first} — {cause}" if cause else first
    trace = "".join(traceback.format_exception(*rec.exc_info)) if rec.exc_info else ""
    now = _now()
    with _connect() as con:
        con.execute(
            """INSERT INTO error_group (fp, level, logger, title, sample, trace, source, count, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
               ON CONFLICT(fp) DO UPDATE SET count = count + 1, last_seen = excluded.last_seen,
                 level = excluded.level, title = excluded.title, sample = excluded.sample, trace = excluded.trace,
                 source = excluded.source, came_back = CASE WHEN fixed_at IS NOT NULL THEN 1 ELSE came_back END,
                 fixed_at = NULL""",
            (fp, rec.levelname, rec.name, title[:500], msg[:4000], trace[-TRACE_MAX:], source, now, now))
    con.close()


class Handler(logging.Handler):
    def __init__(self, source: str):
        super().__init__(level=logging.WARNING)
        self.source = source

    def emit(self, rec: logging.LogRecord) -> None:
        # a failure in here must never become another log line (or another error), and never stop the caller
        if getattr(_local, "busy", False) or not wanted(rec):
            return
        _local.busy = True
        try:
            record(rec, self.source)
        except Exception:
            pass
        finally:
            _local.busy = False


def install(source: str) -> None:
    """Once per process: the API passes "api", a worker its lanes."""
    for name in ("mixai", "uvicorn.error"):
        lg = logging.getLogger(name)
        if not any(isinstance(h, Handler) for h in lg.handlers):
            lg.addHandler(Handler(source))
    try:
        prune()
    except Exception:
        pass


def prune() -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_FIXED_DAYS)).isoformat()
    with _connect() as con:
        con.execute("DELETE FROM error_group WHERE fixed_at IS NOT NULL AND last_seen < ?", (cutoff,))
        con.execute("DELETE FROM error_group WHERE fp NOT IN "
                    "(SELECT fp FROM error_group ORDER BY last_seen DESC LIMIT ?)", (MAX_GROUPS,))
    con.close()


# ---------------------------------------------------------------- the admin page

COLS = ("fp", "level", "logger", "title", "sample", "trace", "source", "count", "first_seen", "last_seen",
        "fixed_at", "fixed_by", "fixed_note", "came_back")


def groups(status: str = "open", limit: int = 200) -> dict:
    where = {"open": "WHERE fixed_at IS NULL", "fixed": "WHERE fixed_at IS NOT NULL"}.get(status, "")
    with _connect() as con:
        rows = con.execute(f"SELECT {', '.join(COLS)} FROM error_group {where} "
                           "ORDER BY came_back DESC, last_seen DESC LIMIT ?", (limit,)).fetchall()
        n_open = con.execute("SELECT COUNT(*) FROM error_group WHERE fixed_at IS NULL").fetchone()[0]
    con.close()
    items = [dict(zip(COLS, r)) for r in rows]
    for it in items:
        it["came_back"] = bool(it["came_back"])
    return {"items": items, "open": n_open}


def mark_fixed(fp: str, by: str, note: str) -> bool:
    with _connect() as con:
        n = con.execute("UPDATE error_group SET fixed_at = ?, fixed_by = ?, fixed_note = ?, came_back = 0 "
                        "WHERE fp = ?", (_now(), by, note.strip()[:1000], fp)).rowcount
    con.close()
    return bool(n)


def reopen(fp: str) -> bool:
    with _connect() as con:
        n = con.execute("UPDATE error_group SET fixed_at = NULL WHERE fp = ?", (fp,)).rowcount
    con.close()
    return bool(n)
