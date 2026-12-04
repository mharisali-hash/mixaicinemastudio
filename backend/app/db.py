import logging
import sys
import threading
import time
import traceback

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

log = logging.getLogger("mixai.db")

BUSY_S = 30
# a write held longer than this makes everyone else wait; it gets logged with where it began
SLOW_WRITE_S = 10.0
# ...and one still open after this is reported while it's happening (the 29 Nov lock ran 7 minutes)
STUCK_WRITE_S = 20.0

# connection id -> (monotonic start, where the write began, reported yet)
_open_writes: dict[int, list] = {}
_writes_lock = threading.Lock()


class Base(DeclarativeBase):
    pass


def _where() -> str:
    # the app's own frames, innermost first: enough to name the function that opened the write. A script or a
    # test has none, so then the nearest frame that isn't a library's
    stack = [(f, f.filename.replace("\\", "/")) for f in traceback.extract_stack()[:-3]]
    frames = [(f, p) for f, p in stack if "/app/" in p and not p.endswith("/app/db.py")]
    if not frames:
        frames = [(f, p) for f, p in stack if "site-packages" not in p and "/lib/python" not in p.lower()
                  and not p.endswith("/app/db.py") and "<frozen" not in p][-1:]
    def name(p: str) -> str:
        return p.rsplit("/app/", 1)[-1] if "/app/" in p else p.rsplit("/", 1)[-1]

    return " <- ".join(f"{name(p)}:{f.lineno} {f.name}" for f, p in reversed(frames[-4:])) or "unknown"


def _now_at(thread_id: int) -> str:
    # where it began says who opened the write; this says what it's doing instead of committing. On 3 Dec three
    # holds of 6-14 min began in a progress commit, which on its face can't last more than a moment
    frame = sys._current_frames().get(thread_id)
    if frame is None:
        return "(thread gone)"
    # innermost first, library frames included: a hang inside httpx or sqlite3 is the interesting part
    return " <- ".join(f"{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno} {f.name}"
                       for f in reversed(traceback.extract_stack(frame)[-8:]))


def _watch_writes(eng) -> None:
    """Who holds SQLite's single write lock, and for how long. Only one writer at a time; everyone else waits up to
    BUSY_S and then fails with "database is locked", so a slow writer shows up as other jobs failing. This names
    the slow one in the log instead."""

    # keyed by the DB-API connection: a session closed without a commit ends its write in the pool's reset
    @event.listens_for(eng, "after_cursor_execute")
    def _began(conn, _cursor, statement, _params, _context, _many):
        key = id(conn.connection.dbapi_connection)
        if key not in _open_writes and statement.lstrip()[:6].upper() in ("INSERT", "UPDATE", "DELETE"):
            with _writes_lock:
                _open_writes[key] = [time.monotonic(), _where(), False, threading.get_ident()]

    def _ended(dbapi_conn):
        with _writes_lock:
            w = _open_writes.pop(id(dbapi_conn), None)
        if w and (held := time.monotonic() - w[0]) > SLOW_WRITE_S:
            log.warning("held the database write lock for %.0f s (others give up after %d s); it began at %s",
                        held, BUSY_S, w[1])

    event.listen(eng, "commit", lambda conn: _ended(conn.connection.dbapi_connection))
    event.listen(eng, "rollback", lambda conn: _ended(conn.connection.dbapi_connection))
    event.listen(eng.pool, "reset", lambda dbapi_conn, *_: _ended(dbapi_conn))
    event.listen(eng.pool, "close", lambda dbapi_conn, *_: _ended(dbapi_conn))

    def _watchdog():
        while True:
            time.sleep(5)
            now = time.monotonic()
            with _writes_lock:
                stuck = [w for w in _open_writes.values() if not w[2] and now - w[0] > STUCK_WRITE_S]
                for w in stuck:
                    w[2] = True
            for w in stuck:
                log.error("the database write lock has been held for %.0f s and is still held; other writers "
                          "will fail with 'database is locked'. It began at %s; the thread holding it is now at %s",
                          now - w[0], w[1], _now_at(w[3]))

    threading.Thread(target=_watchdog, name="db-write-watch", daemon=True).start()


def make_engine(url: str):
    if url.startswith("sqlite"):
        # a SQLite connection is just an open file, so the pool can match the API's 40 request threads; at the
        # default 5 + 10, a Library page of video thumbs left nothing for anyone else (QueuePool timeouts)
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": BUSY_S},
                            pool_size=20, max_overflow=30)
        _watch_writes(eng)

        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            # WAL lets the API read while the worker writes progress updates
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            # the same 30 s as `timeout` above (this pragma overrides it): at 5 s, two ad campaigns plus three
            # video upscales writing progress at once failed with "database is locked" (22 Oct)
            cur.execute(f"PRAGMA busy_timeout={BUSY_S * 1000}")
            cur.close()

        return eng
    return create_engine(url, pool_pre_ping=True)


engine = make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def release(db) -> None:
    # FastAPI closes a yield dependency only after the whole response has been sent, so a file streaming
    # to a slow client would pin a pooled connection for minutes; a few of those starve every other
    # request (QueuePool timeout, 500 after 30 s). File routes call this once they've done their checks.
    db.close()
