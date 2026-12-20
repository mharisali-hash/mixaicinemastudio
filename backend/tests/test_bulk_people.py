"""Bulk "Who's in the picture" (app.bulk.people): the vision model looks first, then each picture gets a plain
instruction of its own."""
from types import SimpleNamespace

import pytest

from app.bulk import people as bp
from app.db import SessionLocal
from app.models import Generation
from tests.test_bulk import drain, fill, items, make_batch

W = lambda x, h=0.8, **k: bp.Person(gender="woman", x=x, height=h, **k)  # noqa: E731
M = lambda x, h=0.8, **k: bp.Person(gender="man", x=x, height=h, **k)  # noqa: E731
RULE = bp.clean({"on": True, "keep": "woman", "outfit": "a navy linen summer dress"})


def test_solo_woman():
    text, _ = bp.build(RULE, [W(0.5)])
    assert text == ("Replace the background with a plain solid white background. Change the woman's outfit to a navy "
                    "linen summer dress. Keep her face, hair, body shape and pose exactly the same.")


def test_man_and_woman_removes_the_man_by_side():
    text, seen = bp.build(RULE, [M(0.8), W(0.3)])
    assert text.startswith("Remove the man on the right. Replace the background")
    assert "Change the remaining woman's outfit" in text and seen["kept"] == 1
    assert "if" not in text.lower().split()


def test_several_women_keeps_the_one_in_front_or_on_a_side():
    group = [W(0.2, 0.5), W(0.5, 0.9), W(0.8, 0.6)]
    assert bp.build(RULE, group)[1]["kept"] == 1
    left = bp.clean({"on": True, "keep": "woman", "which": "left"})
    assert bp.build(left, group)[1]["kept"] == 0
    text, _ = bp.build(RULE, group + [M(0.9)])
    assert text.startswith("Remove the three people, keeping only the woman in the middle")


def test_nobody_to_keep_a_child_or_undressing_is_refused():
    with pytest.raises(RuntimeError, match="No woman"):
        bp.build(RULE, [M(0.5)])
    with pytest.raises(RuntimeError, match="child"):
        bp.build(RULE, [W(0.3), bp.Person(gender="girl", child=True, x=0.7)])
    with pytest.raises(RuntimeError, match="No person"):
        bp.build(RULE, [])
    with pytest.raises(ValueError):
        bp.clean({"on": True, "outfit": "red lingerie"})
    assert bp.clean({"keep": "man"}) is None


@pytest.fixture
def seen(monkeypatch):
    queue = []

    def fake(role, msgs, **kw):
        return SimpleNamespace(data=bp.Seen(people=queue.pop(0)))
    monkeypatch.setattr(bp, "vision_model", lambda: "qwen-vl")
    monkeypatch.setattr(bp, "chat_sync", fake)
    return queue


def test_a_bulk_run_writes_each_pictures_own_instruction(client, fast_driver, seen):
    bid = make_batch(client, instruction="", people={"on": True, "keep": "woman", "outfit": "a white kurta"})
    fill(client, bid, 3)
    seen.extend([[W(0.5)], [M(0.2), W(0.7)], [M(0.5)]])
    assert client.post(f"/api/admin/bulk/{bid}/run").status_code in (200, 202)
    drain(fast_driver)
    rows = items(bid)
    assert [r.status for r in rows] == ["done", "done", "failed"]
    assert "No woman" in rows[2].error
    with SessionLocal() as db:
        got = [db.get(Generation, r.result_gen_id) for r in rows[:2]]
        assert got[0].prompt.startswith("Replace the background") and "white kurta" in got[0].prompt
        assert got[1].prompt.startswith("Remove the man on the left.")
        assert got[1].params["bulk_people"]["status"] == "done" and got[1].params["magic_prompt"]["status"] == "off"
    assert rows[1].prompt_used.startswith("Remove the man on the left.")


def test_the_rule_refuses_undressing_words(client):
    r = client.post("/api/admin/bulk", json={"name": "x", "action": "edit",
                                             "options": {"people": {"on": True, "outfit": "a bikini"}}})
    assert r.status_code == 422 and "real people" in r.text


# ---------------------------------------------------------------- a failed check is fixed, not remade

@pytest.fixture
def eye(monkeypatch):
    from app.bulk import check as bc

    said = {"answers": []}

    def fake(role, msgs, **kw):
        return SimpleNamespace(data=bc.Answer(answer=said["answers"].pop(0) if said["answers"] else "no"))
    monkeypatch.setattr(bc, "vision_model", lambda: "qwen-vl")
    monkeypatch.setattr(bc, "chat_sync", fake)
    return said


def _gens(rows):
    with SessionLocal() as db:
        out = [db.get(Generation, r.result_gen_id) for r in rows]
        db.expunge_all()
    return out


def test_a_try_out_that_fails_is_fixed_with_the_written_fix(client, fast_driver, eye):
    from app.models import MediaItem
    from sqlalchemy import select

    bid = make_batch(client, instruction="white background", check={
        "question": "Is any man still visible?", "fail_on": "yes", "fix": "Remove every man. Keep the rest the same."})
    fill(client, bid, 1)
    eye["answers"] = ["yes", "no"]
    client.post(f"/api/admin/bulk/{bid}/preview")
    drain(fast_driver)
    [row] = items(bid)
    assert row.status == "done" and row.prompt_used == "Remove every man. Keep the rest the same."
    [g] = _gens([row])
    first = g.params["bulk"]["fix_of"]
    assert g.params["reference_ids"] == [first] and g.params["magic_prompt"]["status"] == "off"
    with SessionLocal() as db:
        # the failed first go is gone; only the fixed picture is left
        outs = db.scalars(select(MediaItem).where(MediaItem.origin == "generated", MediaItem.removed_at.is_(None))).all()
        assert [m.generation_id for m in outs] == [g.id]


def test_a_fix_that_still_fails_waits_for_a_person(client, fast_driver, eye):
    bid = make_batch(client, check={"question": "Is any man still visible?", "fail_on": "yes", "fix": "Remove every man."})
    fill(client, bid, 1)
    eye["answers"] = ["yes", "yes"]
    client.post(f"/api/admin/bulk/{bid}/run")
    drain(fast_driver)
    [row] = items(bid)
    assert row.status == "review" and "answered yes" in row.error and row.prompt_used == "Remove every man."


def test_with_the_people_rule_the_fix_names_who_is_left(client, fast_driver, eye, seen):
    bid = make_batch(client, instruction="", people={"on": True, "keep": "woman"},
                     check={"question": "Is any man still visible?", "fail_on": "yes"})
    fill(client, bid, 1)
    # the first look sees both, the edit misses the man, the second look (of the result) still finds him
    seen.extend([[M(0.2), W(0.7)], [M(0.15), W(0.6)]])
    eye["answers"] = ["yes", "no"]
    client.post(f"/api/admin/bulk/{bid}/run")
    drain(fast_driver)
    [row] = items(bid)
    assert row.status == "done"
    assert row.prompt_used == "Remove the man on the left. Keep everything else in the picture exactly the same."
