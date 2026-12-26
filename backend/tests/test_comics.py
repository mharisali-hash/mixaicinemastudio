"""Comics (M26): the stage job, lettering, both PDFs and every edit afterwards."""
import io
import json
import re
import zipfile

import httpx
import pytest
from PIL import Image

from app.comics import layouts as lo
from app.comics import lettering as lt
from app.comics import look as lk
from app.comics import pages as pg
from app.comics import service as svc
from app.db import SessionLocal
from app.drivers.mock import MockDriver
from app.llm import set_transport
from app.models import Character, Comic, Generation, Job, MediaItem
from app.worker import process_one

FATHA = "َ"
WORDS = {"en": ("Is anyone there?", "One cup, please."), "ur": ("کیا کوئی ہے؟", "ایک پیالی چائے۔")}


class Writer:
    def __init__(self):
        self.calls = []
        self.lang = "en"
        self.writing = False  # the vision model says words were drawn into the art
        self.down = False
        self.silent = False  # pages come back with hardly any speech
        self.mute = False  # and the second ask for speech brings none

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        schema = ((body.get("response_format") or {}).get("json_schema") or {}).get("schema") or {}
        title = schema.get("title")
        user = body["messages"][-1]["content"]
        if isinstance(user, list):
            user = " ".join(p.get("text", "") for p in user)
        self.calls.append({"schema": title, "user": user})
        if self.down:
            return httpx.Response(500, json={"error": "no model"})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(self.reply(title, user))},
                                                      "finish_reason": "stop"}], "usage": {}})

    def reply(self, title: str, user: str) -> dict:
        if title == "ComicOutline":
            n = int(re.search(r"exactly (\d+) entries", user)[1])
            return {"title": "The Tea Robot", "place": "a lane in old Lahore", "cover": "The robot lifts a teapot",
                    "cast": [{"name": "Zed", "look": "a small round copper robot with one blue eye"},
                             {"name": "Bano", "look": "an old woman in a green shawl with silver hair"}],
                    "pages": [f"Beat {i + 1}" for i in range(n)]}
        if title == "ComicPages":
            n = int(re.search(r"exactly (\d+) page", user)[1])
            a, b = WORDS[self.lang]
            two = {"scene": "Zed holds a kettle while Bano waits", "shot": "wide",
                   "people": [{"name": "Zed", "side": "left"}, {"name": "Bano", "side": "right"}],
                   "lines": [{"kind": "speech", "who": "Zed", "text": a}, {"kind": "speech", "who": "Bano", "text": b}]}
            empty = {"scene": "Steam over an empty lane", "shot": "detail", "people": [],
                     "lines": [{"kind": "sfx", "who": "", "text": "HISS"}]}
            if self.silent:
                two = {**two, "lines": [{"kind": "caption", "who": "", "text": "Rain."}]}
            return {"pages": [{"panels": [two, empty, two]} for _ in range(n)]}
        if title == "PageWords":
            a, b = ("Tea?", "A robot!") if self.lang == "en" else ("چائے؟", "روبوٹ!")
            say = [{"kind": "speech", "who": "Zed", "text": a}, {"kind": "thought", "who": "Bano", "text": b}]
            return {"panels": [] if self.mute else [{"panel": i, "lines": say} for i in (1, 2, 3, 9)]}
        if title == "PanelLook":
            return {"heads": [{"name": "Zed", "left": 150, "top": 400, "right": 300, "bottom": 600},
                              {"name": "Bano", "left": 650, "top": 400, "right": 800, "bottom": 600}],
                    "has_writing": self.writing}
        if title == "_Look":  # the content check on every finished picture
            return {"nudity_or_sexual": False}
        if title == "Marked":
            rows = [re.sub(r"^\d+\.\s*", "", ln) for ln in user.split("\n")]
            return {"lines": [r[:1] + FATHA + r[1:] if r else r for r in rows]}
        return {}


@pytest.fixture
def writer():
    w = Writer()
    set_transport(httpx.MockTransport(w))
    yield w
    set_transport(None)


def run_all(driver=None):
    while process_one(driver_factory=lambda: driver or MockDriver(step_seconds=0)):
        pass


def make(client, run=True, **over) -> dict:
    r = client.post("/api/comics", json={"idea": "A shy robot opens a tea stall", "pages": 4, **over})
    assert r.status_code == 201, r.text
    if run:
        run_all()
    return get(client, r.json()["id"])


def get(client, cid: str) -> dict:
    return client.get(f"/api/comics/{cid}").json()


def panel_gens() -> int:
    with SessionLocal() as db:
        return db.query(Generation).filter(Generation.target_type == svc.PANEL).count()


# ---------------------------------------------------------------- the job

def test_idea_to_finished_book(client, writer):
    c = make(client, author="H. Ali")
    assert c["status"] == "done", c["stages"]
    assert c["title"] == "The Tea Robot" and [p["kind"] for p in c["pages"]] == ["cover", "page", "page", "page"]
    assert all(p["drawn"] and p["media_id"] for p in c["pages"])
    assert c["files"] == {"read": True, "booklet": True, "zip": True}
    assert c["pages"][1]["layout"] != c["pages"][2]["layout"]
    with SessionLocal() as db:
        items = [db.get(MediaItem, p["media_id"]) for p in c["pages"]]
        assert len({i.folder_id for i in items}) == 1 and all("comic" in i.tags for i in items)
        gens = db.query(Generation).filter(Generation.target_type == svc.PANEL).all()
        with_cast = [g for g in gens if g.params.get("reference_ids")]
        assert len(gens) == 10 and len(with_cast) == 7 and all(len(g.params["reference_ids"]) <= 3 for g in with_cast)
        # nobody in the scene: drawn from words alone
        assert any("Steam" in g.prompt and not g.params.get("reference_ids") for g in gens)
        assert all("speech bubble" in g.params["negative"] and "nudity" in g.params["negative"].lower() for g in gens)
        assert db.query(Generation).filter(Generation.target_type == svc.CAST).count() == 2
    assert client.get("/api/comics").json()[0]["cover_url"]

    pdf = client.get(f"/api/comics/{c['id']}/file/read")
    assert pdf.content[:5] == b"%PDF-" and pdf.content.count(b"/MediaBox") == 4
    book = client.get(f"/api/comics/{c['id']}/file/booklet")
    # four pages: both sides of one sheet
    assert book.content.count(b"/MediaBox") == 2 and book.content.count(b"/Subtype /Image") == 4
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/comics/{c['id']}/file/zip").content))
    assert z.namelist() == ["01.jpg", "02.jpg", "03.jpg", "04.jpg"]
    assert Image.open(io.BytesIO(z.read("02.jpg"))).size == lo.size_px("a5")


def test_empty_scenes_are_drawn_before_the_people(client, writer):
    make(client)
    with SessionLocal() as db:
        jobs = db.query(Job).join(Generation, Job.generation_id == Generation.id).filter(
            Generation.target_type == svc.PANEL).order_by(Job.created_at).all()
        people = [bool(db.get(Generation, j.generation_id).params.get("reference_ids")) for j in jobs]
    assert people == [False] * 3 + [True] * 7


def test_a_long_book_is_written_in_batches(client, writer):
    c = make(client, pages=8)
    assert c["status"] == "done" and len(c["pages"]) == 8
    asks = [x["user"] for x in writer.calls if x["schema"] == "ComicPages"]
    assert ["exactly 3 page" in a for a in asks] == [True, True, False] and "exactly 1 page" in asks[2]
    assert "The page before ended with" not in asks[0] and "The page before ended with" in asks[1]


def test_urdu_reads_from_the_right_with_aerab(client, writer):
    writer.lang = "ur"
    c = make(client, pages=1, language="ur")
    assert c["status"] == "done" and c["rtl"] and not c["files"]["booklet"]
    page = c["pages"][0]
    assert page["kind"] == "page"
    spoken = [ln["text"] for q in page["panels"] for ln in q["lines"] if ln["kind"] == "speech"]
    assert spoken and all(FATHA in t for t in spoken)
    rows = {}
    for q in page["panels"]:
        rows.setdefault(round(q["box"][1], 3), []).append(q["box"][0])
    assert any(len(xs) > 1 for xs in rows.values()) and all(xs == sorted(xs, reverse=True) for xs in rows.values())


def test_saved_character_is_the_reference(client, writer):
    from tests.test_library import png_bytes

    ch = client.post("/api/characters", json={"name": "Noor", "description": "a woman in a rose robe"}).json()
    from app.config import get_settings

    with SessionLocal() as db:
        ws = db.get(Character, ch["id"]).workspace_id
        f = get_settings().data_dir / "workspaces" / ws / "noor.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(png_bytes())
        g = Generation(workspace_id=ws, target_type="character", target_id=ch["id"], kind="portrait", version=1,
                       status="approved", prompt="p", seed=1, params={}, media_type="image/png",
                       file_path=f"workspaces/{ws}/noor.png")
        db.add(g)
        db.commit()
        gid = g.id
    c = make(client, pages=1, character_ids=[ch["id"]])
    assert [m["name"] for m in c["cast"]][0] == "Noor"
    outline = next(x["user"] for x in writer.calls if x["schema"] == "ComicOutline")
    assert "Noor: a woman in a rose robe" in outline
    with SessionLocal() as db:
        story = db.get(Comic, c["id"]).story
        noor = story["cast"][0]
        # the writer left Noor out of every panel, so there was no picture of them to make
        assert noor["character_id"] == ch["id"] and noor.get("gen") is None
        from app.comics import art

        job = db.get(Job, c["job"]["id"])
        g = art.cast_request(db, job, db.get(Comic, c["id"]), noor)
        assert g.params["reference_ids"] == [gid] and "recognisably the same" in g.prompt
        db.rollback()


def test_writing_in_the_art_gets_one_more_go(client, writer):
    writer.writing = True
    c = make(client, pages=1)
    assert c["status"] == "done"
    # both panels with people were drawn twice, the empty one is checked too
    assert panel_gens() == 6


def test_panel_that_keeps_failing_leaves_a_gap_to_fill(client, writer):
    class Bad(MockDriver):
        def generate_image(self, prompt, *a, **kw):
            if "Steam" in prompt:
                raise RuntimeError("out of memory")
            return super().generate_image(prompt, *a, **kw)

    r = client.post("/api/comics", json={"idea": "A shy robot", "pages": 1})
    with_bad = Bad(step_seconds=0)
    run_all(with_bad)
    c = get(client, r.json()["id"])
    assert c["status"] == "done" and c["pages"][0]["drawn"]
    bad = [q for q in c["pages"][0]["panels"] if q["error"]]
    assert "memory" not in bad[0]["error"] and "went wrong" in bad[0]["error"]
    assert len(bad) == 1 and "couldn't be drawn" in next(s["detail"] for s in c["stages"] if s["key"] == "pages")
    assert client.post(f"/api/comics/{c['id']}/continue").status_code == 202
    run_all()
    c = get(client, c["id"])
    assert c["status"] == "done" and not any(q["error"] for q in c["pages"][0]["panels"])


def test_writer_offline_then_carry_on(client, writer):
    writer.down = True
    c = make(client, pages=1)
    assert c["status"] == "failed" and "try again" in c["stages"][0]["detail"].lower()
    writer.down = False
    assert client.post(f"/api/comics/{c['id']}/continue").status_code == 202
    run_all()
    assert get(client, c["id"])["status"] == "done"


def test_cancel_stops_every_picture_and_keeps_the_story(client, writer):
    c = make(client, run=False)
    for _ in range(40):
        process_one(driver_factory=lambda: MockDriver(step_seconds=0))
        if panel_gens():
            break
    c = get(client, c["id"])
    assert client.post(f"/api/jobs/{c['job']['id']}/cancel").status_code == 200
    with SessionLocal() as db:
        assert not db.query(Job).filter(Job.status.in_(("queued", "running"))).count()
    c = get(client, c["id"])
    assert c["status"] == "idle" and len(c["pages"]) == 4
    n = len([x for x in writer.calls if x["schema"] == "ComicOutline"])
    client.post(f"/api/comics/{c['id']}/continue")
    run_all()
    assert get(client, c["id"])["status"] == "done"
    assert len([x for x in writer.calls if x["schema"] == "ComicOutline"]) == n


def test_mcp_tools(client, anon, writer):
    from tests.test_api_tokens import _mint
    from tests.test_mcp import Mcp

    m = Mcp(anon, _mint(client, ["read", "generate"])["token"])
    made = m.call_json("make_comic", idea="A shy robot opens a tea stall", pages=4)
    run_all()
    got = m.call_json("get_comic", comic_id=made["comic_id"])
    assert got["status"] == "done" and set(got["downloads"]) == {"read", "booklet", "zip"}
    path = got["downloads"]["booklet"].split("/api/", 1)[1]
    assert anon.get(f"/api/{path}").content[:5] == b"%PDF-"
    assert anon.get("/api/files/comic/forged").status_code == 404
    q = got["pages"][1]["panels"][0]
    line = {**{k: q["lines"][0][k] for k in ("id", "kind", "who")}, "text": "Chai, anyone?"}
    m.call_json("edit_comic_panel", comic_id=made["comic_id"], panel_id=q["id"], lines=[line])
    got = m.call_json("get_comic", comic_id=made["comic_id"])
    assert [ln["text"] for ln in got["pages"][1]["panels"][0]["lines"]] == ["Chai, anyone?"]
    assert m.call("edit_comic_panel", comic_id=made["comic_id"], panel_id=q["id"])["isError"]
    assert anon.get(got["downloads"]["zip"].split("testserver", 1)[-1]).content[:2] == b"PK"
    page = got["pages"][1]
    other = next(x for x in page["layouts"] if x != page["layout"])
    m.call_json("edit_comic", comic_id=made["comic_id"], title="Chai", page_id=page["id"], layout=other)
    got = m.call_json("get_comic", comic_id=made["comic_id"])
    assert got["title"] == "Chai" and got["pages"][1]["layout"] == other
    assert m.call("edit_comic", comic_id=made["comic_id"], layout=other)["isError"]
    assert [c["comic_id"] for c in m.call_json("list_comics")["result"]] == [made["comic_id"]]
    assert m.call("continue_comic", comic_id=made["comic_id"])["isError"]  # nothing left to do


def test_api_tokens_reach_comics_by_scope(client, anon, writer):
    from tests.test_api_tokens import _mint

    both = {"Authorization": f"Bearer {_mint(client, ['read', 'generate'])['token']}"}
    read = {"Authorization": f"Bearer {_mint(client, ['read'])['token']}"}
    body = {"idea": "A shy robot", "pages": 1}
    assert anon.post("/api/comics", json=body).status_code == 401
    assert anon.post("/api/comics", json=body, headers=read).status_code == 403
    r = anon.post("/api/comics", json=body, headers=both)
    assert r.status_code == 201, r.text
    run_all()
    url = f"/api/comics/{r.json()['id']}"
    assert anon.get(url, headers=read).json()["status"] == "done"
    assert anon.get(f"{url}/file/read", headers=read).content[:5] == b"%PDF-"
    assert anon.get("/api/comics/options", headers=read).status_code == 200


# ---------------------------------------------------------------- edits

def test_words_and_balloons_cost_no_pictures(client, writer):
    c = make(client, pages=1)
    page = c["pages"][0]
    q = page["panels"][0]
    before = panel_gens()
    lines = [{**{k: ln[k] for k in ("id", "kind", "who", "text")}} for ln in q["lines"]]
    lines[0].update(text="Tea is ready!", x=0.3, y=0.85)
    r = client.patch(f"/api/comics/{c['id']}/panels/{q['id']}", json={"lines": lines})
    assert r.status_code == 200, r.text
    new = r.json()["pages"][0]
    ln = new["panels"][0]["lines"][0]
    assert ln["text"] == "Tea is ready!" and ln["id"] == q["lines"][0]["id"]
    assert ln["box"][1] + ln["box"][3] / 2 == pytest.approx(0.85, abs=0.03)
    assert new["image_url"] != page["image_url"] and new["media_id"] == page["media_id"]
    assert panel_gens() == before
    # the old page file is gone, not left behind
    assert client.get(page["image_url"]).status_code == 404
    url = f"/api/comics/{c['id']}/panels/{q['id']}"
    assert client.patch(url, json={"lines": [{"text": "hi", "who": "nobody"}]}).status_code == 422
    assert client.patch(url, json={"lines": [{"text": "   "}]}).status_code == 422
    assert client.patch(url, json={"lines": []}).json()["pages"][0]["panels"][0]["lines"] == []


def test_redraw_touches_one_panel(client, writer):
    c = make(client, pages=1)
    old = [q["picture"]["id"] for q in c["pages"][0]["panels"]]
    pid = c["pages"][0]["panels"][0]["id"]
    r = client.post(f"/api/comics/{c['id']}/panels/{pid}/redraw", json={"change": "make it night"})
    assert r.status_code == 202 and r.json()["status"] == "running"
    assert client.patch(f"/api/comics/{c['id']}", json={"title": "X"}).status_code == 409
    run_all()
    c = get(client, c["id"])
    now = [q["picture"]["id"] for q in c["pages"][0]["panels"]]
    assert c["status"] == "done" and now[0] != old[0] and now[1:] == old[1:]
    with SessionLocal() as db:
        g = db.get(Generation, now[0])
        assert g.params["reference_ids"] == [old[0]] and "make it night" in g.prompt
        assert "change" not in db.get(Comic, c["id"]).pages[0]["panels"][0]


def test_layout_and_title(client, writer):
    c = make(client)
    page = c["pages"][1]
    other = next(x for x in page["layouts"] if x != page["layout"])
    r = client.patch(f"/api/comics/{c['id']}/pages/{page['id']}", json={"layout": other})
    assert r.status_code == 200 and r.json()["pages"][1]["layout"] == other
    assert client.patch(f"/api/comics/{c['id']}/pages/{page['id']}", json={"layout": "6a"}).status_code == 422
    r = client.patch(f"/api/comics/{c['id']}", json={"title": "Chai"}).json()
    assert r["title"] == "Chai" and r["pages"][0]["image_url"] != c["pages"][0]["image_url"]
    assert r["pages"][2]["image_url"] == c["pages"][2]["image_url"]


def test_delete_keeps_the_pages_in_the_library(client, writer):
    c = make(client, pages=1)
    assert client.delete(f"/api/comics/{c['id']}").status_code == 204
    assert client.get(f"/api/comics/{c['id']}").status_code == 404
    assert client.get(c["pages"][0]["image_url"]).status_code == 200


@pytest.mark.parametrize("body", [{"idea": ""}, {"pages": 25}, {"pages": 0}, {"style": "x"}, {"language": "zz"},
                                  {"character_ids": ["nope"]}, {"idea": "a nude woman on a beach"}])
def test_refused_requests(client, writer, body):
    assert client.post("/api/comics", json={"idea": "a robot", "pages": 1, **body}).status_code == 422


def test_edited_words_are_checked_even_for_an_admin(client, writer):
    c = make(client, pages=1)
    q = c["pages"][0]["panels"][0]
    r = client.patch(f"/api/comics/{c['id']}/panels/{q['id']}", json={"lines": [{"text": "a naked woman having sex"}]})
    assert r.status_code == 422


# ---------------------------------------------------------------- pages on their own

def test_every_layout_stays_on_the_page():
    for size in lo.SIZES:
        for n, grids in lo.GRIDS.items():
            for key in grids:
                for rtl in (False, True):
                    bs = lo.boxes(key, size, rtl)
                    assert len(bs) == n
                    assert all(x > 0 and y > 0 and x + w < 1 and y + h < 1 for x, y, w, h in bs)
                    for i, a in enumerate(bs):
                        assert not any(lt._overlap(a, b) for b in bs[i + 1:])
                    for b in bs:
                        w, h = lo.art_size(b, size)
                        assert w % 16 == h % 16 == 0 and 0.8e6 < w * h < 1.3e6


@pytest.mark.parametrize("n", range(1, 25))
def test_booklet_folds_into_reading_order(n):
    sides = pg.booklet_order(n)
    assert len(sides) % 2 == 0
    # fold it: right halves of the fronts and left halves of the backs, outside in, are the first half of the book
    first, second = [], []
    for i in range(0, len(sides), 2):
        front, back = sides[i], sides[i + 1]
        first += [front[1], back[0]]
        second = [back[1], front[0]] + second
    assert [p for p in first + second if p] == list(range(1, n + 1))
    if n > 1:
        assert (first + second)[-1] == n  # the last page is the back cover
    assert pg.booklet_order(n, rtl=True) == [(b, a) for a, b in sides]


def lines(*texts):
    return [{"id": str(i), "kind": k, "who": w, "text": t} for i, (k, w, t) in enumerate(texts)]


@pytest.mark.parametrize("lang,rtl", [("en", False), ("ur", True)])
@pytest.mark.parametrize("size", [(1500, 800), (760, 700), (560, 700)])
def test_balloons_keep_clear_of_each_other_faces_and_edges(lang, rtl, size):
    a, b = WORDS[lang]
    first, then = ("b", "a") if rtl else ("a", "b")
    panel = lt.Panel(size, 1748, [{"who": "a", "x": .12, "y": .5, "w": .2, "h": .25},
                                  {"who": "b", "x": .68, "y": .5, "w": .2, "h": .25}], rtl=rtl)
    placed = lt.place(lines(("speech", first, a), ("speech", then, b)), panel, lang)
    W, H = size
    for p in placed:
        x, y, w, h = p.box
        assert x >= 0 and y >= 0 and x + w <= W + 1 and y + h <= H + 1
        assert not any(lt._overlap(p.box, (q["x"] * W, q["y"] * H, q["w"] * W, q["h"] * H)) for q in panel.heads)
        assert p.tail is not None
    one, two = placed
    assert not lt._overlap(one.box, two.box)
    assert lt._after(one.box, two.box, rtl)


def test_a_balloon_too_big_still_comes_out_whole():
    panel = lt.Panel((420, 420), 1748)
    p, = lt.place(lines(("speech", None, "word " * 35)), panel, "en")
    assert " ".join(p.rows).split() == ["WORD"] * 35 and p.tail is None


def test_heads_are_settled_by_side_when_names_dont_match():
    cast = [{"id": "z", "name": "Zed", "look": ""}, {"id": "b", "name": "Bano", "look": ""}]
    look = lk.PanelLook(heads=[lk.HeadBox(name="woman", left=700, top=100, right=800, bottom=300),
                               lk.HeadBox(name="", left=100, top=100, right=200, bottom=300),
                               lk.HeadBox(name="Zed", left=-50, top=0, right=5000, bottom=10)])
    got = lk.heads_of(look, cast, {"z": 0.25, "b": 0.75})
    assert [(h["who"], h["x"]) for h in sorted(got, key=lambda h: h["x"])] == [("z", 0.1), ("b", 0.7)]
    assert lk.heads_of(None, cast, {}) == []


# ---------------------------------------------------------------- speech on every page

def words(c: dict) -> list[str]:
    return [ln["text"] for p in c["pages"] for q in p["panels"] for ln in q["lines"]]


def test_a_quiet_page_is_given_speech(client, writer):
    writer.silent = True
    c = make(client, pages=1)
    assert c["status"] == "done" and not c["quiet"]
    first = c["pages"][0]["panels"][0]["lines"]
    # the caption that was there stays, ahead of the new balloons, and all of them are on the page
    assert [ln["text"] for ln in first] == ["Rain.", "Tea?", "A robot!"] and all(ln["box"] for ln in first)
    ask = next(x["user"] for x in writer.calls if x["schema"] == "PageWords")
    assert "for panels 1, 2, 3" in ask and "caption: Rain." in ask


@pytest.mark.parametrize("over", [{"idea": "A wordless comic about a robot"}, {"idea": "", "script": "Zed walks home."}])
def test_no_speech_is_added_where_the_author_decided(client, writer, over):
    writer.silent = True
    c = make(client, pages=1, **over)
    assert "Tea?" not in words(c) and not c["quiet"]
    assert all(x["schema"] != "PageWords" for x in writer.calls)


def test_a_story_written_without_speech_gets_it_when_the_pages_are_made(client, writer):
    writer.silent = writer.mute = True
    cid = make(client, run=False)["id"]
    while True:  # up to the pictures, as an older version left it
        with SessionLocal() as db:
            if (db.get(Comic, cid).pages or []) and db.query(Generation).filter(Generation.target_type == svc.PANEL).count():
                break
        assert process_one(driver_factory=lambda: MockDriver(step_seconds=0))
    assert "Tea?" not in words(get(client, cid))
    writer.mute = False
    run_all()
    c = get(client, cid)
    assert c["status"] == "done" and not c["quiet"] and words(c).count("Tea?") == 9
    assert all(ln["box"] for p in c["pages"] if p["kind"] == "page" for q in p["panels"] for ln in q["lines"])


def test_speech_is_added_to_a_finished_book(client, writer):
    writer.silent = writer.mute = True
    c = make(client)
    assert c["status"] == "done" and c["quiet"]
    drawn = panel_gens()
    # nothing came: the book stays whole and can be asked again
    assert client.post(f"/api/comics/{c['id']}/dialogue").status_code == 202
    run_all()
    stuck = get(client, c["id"])
    assert stuck["status"] == "failed" and all(p["drawn"] for p in stuck["pages"]) and words(stuck) == words(c)
    writer.mute = False
    assert client.post(f"/api/comics/{c['id']}/continue").status_code == 202
    run_all()
    done = get(client, c["id"])
    assert done["status"] == "done" and not done["quiet"] and words(done).count("Tea?") == 9
    assert panel_gens() == drawn and words(done).count("Rain.") == words(c).count("Rain.")
    assert client.post(f"/api/comics/{c['id']}/dialogue").status_code == 409


def test_added_urdu_speech_has_its_marks(client, writer):
    writer.silent = writer.mute = True
    writer.lang = "ur"
    c = make(client, pages=1, language="ur")
    writer.mute = False
    client.post(f"/api/comics/{c['id']}/dialogue")
    run_all()
    new = [t for t in words(get(client, c["id"])) if t.replace(FATHA, "") in ("چائے؟", "روبوٹ!")]
    assert len(new) == 6 and all(FATHA in t for t in new)


def test_a_drawn_on_border_is_trimmed():
    from PIL import ImageDraw

    im = Image.new("RGB", (1000, 800), (250, 250, 250))
    d = ImageDraw.Draw(im)
    d.rectangle((30, 28, 969, 771), fill=(10, 10, 10))
    d.rectangle((36, 34, 963, 765), fill=(200, 120, 60))
    out, heads = pg.trim(im, [{"who": "z", "x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1}])
    assert out.getextrema() == ((200, 200), (120, 120), (60, 60))
    assert abs(heads[0]["x"] * out.width + 38 - 500) < 3
    # a white sky isn't a border
    snow = Image.new("RGB", (1000, 800), (200, 120, 60))
    ImageDraw.Draw(snow).rectangle((0, 0, 999, 300), fill=(255, 255, 255))
    assert pg.trim(snow)[0].size == (1000, 800)
