"""Admin → Error log, the write-lock watcher, and jobs that ride out a locked database."""
import logging

import pytest
from sqlalchemy import select, text

from app import db as appdb
from app import error_log, worker
from app.db import SessionLocal
from app.drivers.mock import MockDriver
from app.models import Job
from tests.test_api_tokens import _user, flags, login  # noqa: F401  (fixtures)


def _drop_handlers():
    for name in ("mixai", "uvicorn.error"):
        lg = logging.getLogger(name)
        for h in [h for h in lg.handlers if isinstance(h, error_log.Handler)]:
            lg.removeHandler(h)


@pytest.fixture
def errlog():
    # the app's lifespan in an earlier test may have installed its own ("api"); start from ours alone
    _drop_handlers()
    error_log.install("test")
    with error_log._connect() as con:
        con.execute("DELETE FROM error_group")
    yield
    _drop_handlers()


def _boom(job_id: str):
    try:
        raise RuntimeError(f"ComfyUI said no to {job_id}")
    except RuntimeError:
        logging.getLogger("mixai.worker").exception("job %s failed", job_id)


def test_the_same_error_is_one_row_with_a_count(errlog):
    _boom("11460ce4-aafc-41f2-9709-385adb1b8f9f")
    _boom("6a77db17-8905-45e9-bb5e-ca64a3fdcaed")
    rows = error_log.groups()["items"]
    assert len(rows) == 1 and rows[0]["count"] == 2
    assert "RuntimeError: ComfyUI said no to" in rows[0]["title"] and "Traceback" in rows[0]["trace"]
    assert rows[0]["source"] == "test"


def test_ordinary_warnings_stay_out_but_lock_trouble_is_kept(errlog):
    logging.getLogger("mixai.policy").warning("refused a request from someone")
    logging.getLogger("mixai.db").warning("held the database write lock for 40 s")
    assert [r["logger"] for r in error_log.groups()["items"]] == ["mixai.db"]


def test_marked_fixed_then_back_again(errlog, client):
    _boom("0ec06626-3a30-4dd7-9800-5c566fd509c2")
    fp = error_log.groups()["items"][0]["fp"]
    assert client.post(f"/api/admin/errors/{fp}/fixed", json={"note": "busy_timeout raised"}).status_code == 200
    assert client.get("/api/admin/errors").json()["items"] == []
    fixed = client.get("/api/admin/errors", params={"status": "fixed"}).json()["items"][0]
    assert fixed["fixed_note"] == "busy_timeout raised" and fixed["fixed_by"]

    _boom("df0b46c8-a1e5-4eb0-aa27-c5bdb9be60d5")
    back = client.get("/api/admin/errors").json()
    assert back["open"] == 1 and back["items"][0]["came_back"] is True and back["items"][0]["count"] == 2


def test_admins_only(errlog, login):  # noqa: F811
    ed = login(_user("ed@test.local", "editor"))
    assert ed.get("/api/admin/errors").status_code in (403, 404)
    assert ed.post("/api/admin/errors/x/fixed", json={}).status_code in (403, 404)


def test_a_slow_write_is_named_in_the_log(monkeypatch, caplog):
    monkeypatch.setattr(appdb, "SLOW_WRITE_S", -1.0)
    with caplog.at_level(logging.WARNING, logger="mixai.db"), SessionLocal() as db:
        # an UPDATE that matches nothing still takes the write lock (the bulk hand-back leak, 29 Nov)
        db.execute(text("UPDATE job SET message = message WHERE 0"))
        db.commit()
    hit = [r for r in caplog.records if "held the database write lock" in r.getMessage()]
    assert hit and "test_error_log.py" in hit[0].getMessage()


class _Locked(MockDriver):
    def generate_image(self, *a, **k):
        raise RuntimeError("(sqlite3.OperationalError) database is locked")


def test_a_locked_database_requeues_without_using_up_tries(client):
    assert client.post("/api/images/generate", json={"prompt": "a lighthouse"}).status_code == 202
    for _ in range(worker.DB_BUSY_REQUEUES):
        worker.process_one(driver_factory=lambda: _Locked(step_seconds=0))
        with SessionLocal() as db:
            job = db.scalars(select(Job).where(Job.type == "generate")).one()
            assert job.status == "queued" and job.attempts == 0
    # past the allowance it fails like anything else, rather than looping for ever
    worker.process_one(driver_factory=lambda: _Locked(step_seconds=0))
    with SessionLocal() as db:
        job = db.scalars(select(Job).where(Job.type == "generate")).one()
        assert job.status == "failed" and job.payload["db_busy_requeues"] == worker.DB_BUSY_REQUEUES


def test_mcp_reads_and_fixes_the_error_log(errlog, client, anon, login, flags):  # noqa: F811
    from tests.test_mcp import Mcp
    from tests.test_api_tokens import _mint

    _boom("0ec06626-3a30-4dd7-9800-5c566fd509c2")
    m = Mcp(anon, _mint(client, ["read", "generate"])["token"])
    assert {"list_errors", "mark_error_fixed"} <= m.tools()
    got = m.call_json("list_errors")
    assert got["open"] == 1 and "Traceback" in got["items"][0]["trace"]
    assert m.call_json("mark_error_fixed", fp=got["items"][0]["fp"], note="fixed in abc123")["fixed"]
    assert m.call_json("list_errors")["items"] == []

    flags(public_api=True)
    other = Mcp(anon, _mint(login(_user("ed2@test.local", "editor")), ["read", "generate"])["token"])
    assert not {"list_errors", "mark_error_fixed"} & other.tools()
    res = other.call("list_errors")
    assert res["isError"] and res["content"][0]["text"] == "Unknown tool: list_errors"


def test_house_rules_are_not_errors(errlog):
    from app import content_policy as cp

    for msg in (cp.HELD_MSG, cp.SEXUAL_MSG):
        try:
            raise RuntimeError(msg)
        except RuntimeError:
            logging.getLogger("mixai.worker").exception("job 9f999d9b-4fb3-4e90-be9a-96145467534e failed")
    assert error_log.groups()["items"] == []


def test_a_restart_cutting_off_open_requests_is_not_an_error(errlog):
    import asyncio

    logging.getLogger("uvicorn.error").error("Cancel 1 running task(s), timeout graceful shutdown exceeded")
    try:
        raise asyncio.CancelledError("Task cancelled, timeout graceful shutdown exceeded")
    except asyncio.CancelledError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    assert error_log.groups()["items"] == []
