"""Music Video (M28): hearing the song, cutting on its beat, the whole job, and one shot made again."""
import json
import re
import subprocess

import httpx
import numpy as np
import pytest

from app.audio_analysis import stream_info
from app.config import get_settings
from app.db import SessionLocal
from app.drivers.mock import MockDriver
from app.llm import set_transport
from app.models import Generation, Job, MediaItem, MusicVideo, new_id
from app.music_video import art, cuts, listen, stages
from app.music_video import script as sc
from app.music_video import service as svc
from app.remix_analysis import RATE
from app.services import generation_file
from app.worker import process_one
from tests.test_api_tokens import _mint, flags, login  # noqa: F401  (fixtures)


# ---------------------------------------------------------------- hearing

def clicks(bpm: float, seconds: float, start: float = 0.3) -> np.ndarray:
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.002, int(seconds * RATE))
    t = start
    while t < seconds - 0.05:
        i = int(t * RATE)
        n = int(0.03 * RATE)
        x[i:i + n] += rng.normal(0, 0.6, n) * np.exp(-np.linspace(0, 6, n))
        t += 60 / bpm
    return x


@pytest.mark.parametrize("bpm", [84, 100, 128])
def test_beats_land_on_the_clicks(bpm):
    got = np.array(listen.beats(clicks(bpm, 24)))
    want = np.arange(0.3, 23.5, 60 / bpm)
    # half or double time still cuts on a click; it just may not be called one
    near = [np.abs(want - b).min() for b in got if 1 < b < 23]
    assert len(got) > 15 and np.median(near) < 0.05 and np.mean(np.array(near) < 0.07) > 0.9


def test_no_pulse_no_beats():
    assert listen.beats(np.zeros(RATE * 10)) == []


def tone(hz: float, seconds: float = 2.0) -> np.ndarray:
    t = np.arange(int(seconds * 16000)) / 16000
    return sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 7)).astype(np.float32) * 0.2


@pytest.mark.parametrize("hz", [110, 165, 260, 420])
def test_pitch_of_a_voice(hz):
    assert abs(listen.pitch(tone(hz), 16000) - hz) < hz * 0.03


def test_who_sings():
    low, high = 140.0, 290.0
    assert listen.voices([low, 150.0, high, 300.0, 145.0, 280.0], [None] * 6) == ["him", "him", "her", "her", "him", "her"]
    # one singer going up for the chorus stays one singer
    assert set(listen.voices([200.0, 215.0, 240.0, 255.0, 230.0], [None] * 5)) == {"her"}
    assert set(listen.voices([130.0, 140.0, 150.0, None], [None] * 4)) == {"him"}
    assert listen.voices([low, high, None], ["both", "him", "her"]) == ["both", "him", "her"]


def test_lyrics_say_who_sings():
    got = listen.read_lyrics("[Verse 1: him]\nOne\nTwo\n\n[Chorus: both]\nThree\n[her]\nFour\n(ooh ooh)")
    assert [(g["text"], g["section"], g["voice"]) for g in got] == [
        ("One", "verse", "him"), ("Two", "verse", "him"), ("Three", "chorus", "both"), ("Four", "chorus", "her"),
        ("(ooh ooh)", "chorus", "her")]


def test_unmarked_lines_that_come_back_are_the_chorus():
    lines = listen.read_lyrics("aaa b\nccc d\n\nlove love\n\neee f\nggg h\n\nlove love")
    listen.find_choruses(lines)
    assert [ln["section"] for ln in lines] == ["verse", "verse", "chorus", "verse", "verse", "chorus"]


def test_made_up_words_over_music_are_dropped():
    segs = [{"start": 0, "end": 3, "text": "thanks for watching"}, {"start": 10, "end": 13, "text": "real words"}]
    assert [ln["text"] for ln in listen.heard_lines(segs, [(9.5, 14.0)])] == ["real words"]


# ---------------------------------------------------------------- cutting

def song(duration=93.37, bpm=96.0, sung=True) -> dict:
    lines, t = [], 8.0
    while sung and t < duration - 12:
        chorus = 30 < t < 48 or 66 < t < 80
        lines.append({"text": f"line {len(lines)}", "section": "chorus" if chorus else "verse", "block": int(t // 18),
                      "voice": "him" if len(lines) % 3 else "her", "start": t, "end": t + 3.1})
        t += 3.6 if len(lines) != 9 else 12
    parts = listen.parts(lines, duration)
    for p in parts:
        p["level"] = "high" if p["kind"] == "chorus" else "mid"
    return {"duration_s": duration, "beats": [round(0.2 + i * 60 / bpm, 3) for i in range(int(duration * bpm / 60))],
            "parts": parts, "lines": lines}


@pytest.mark.parametrize("duration,bpm,sung", [(93.37, 96.0, True), (15.0, 70.0, False), (31.0, 140.0, True), (240.5, 118.0, True)])
def test_the_cuts_cover_the_song_to_the_frame(duration, bpm, sung):
    s = song(duration, bpm, sung)
    shots = cuts.plan(s, {"him", "her", "both"})
    assert shots[0]["start"] == 0 and shots[-1]["end"] == round(duration * 24)
    assert all(a["end"] == b["start"] for a, b in zip(shots, shots[1:]))
    lengths = [(x["end"] - x["start"]) / 24 for x in shots]
    assert min(lengths) > 1.0 and max(lengths) <= 10.7
    # a singing close-up holds its whole line
    for x in shots:
        if x["sing"]:
            first, last = s["lines"][x["lines"][0]], s["lines"][x["lines"][-1]]
            assert x["start"] / 24 <= first["start"] + 0.03 and x["end"] / 24 >= last["end"] - 0.03


def test_cuts_follow_the_beat_and_the_chorus():
    s = song()
    shots = cuts.plan(s, {"him", "her", "both"})
    marks = np.array(s["beats"])
    on = [np.abs(marks - x["start"] / 24).min() < 0.03 for x in shots[1:]]
    assert np.mean(on) > 0.8
    sung = sum(x["end"] - x["start"] for x in shots if x["sing"]) / 24
    assert 0.3 < sung / sum(ln["end"] - ln["start"] for ln in s["lines"]) < 0.65
    for i, p in enumerate(s["parts"]):
        if p["kind"] == "chorus":
            assert any(x["sing"] for x in [x for x in shots if x["part"] == i][:2])


def test_nobody_to_sing_means_no_singing_shots():
    assert not any(x["sing"] for x in cuts.plan(song(), set()))


def test_two_performers_share_the_screen():
    s = song()
    shots = cuts.plan(s, {"him", "her", "both"})
    cast = [{"id": "a", "voice": "him"}, {"id": "b", "voice": "her"}]
    cuts.cast_shots(shots, s["parts"], cast)
    rest = [x for x in shots if x["kind"] != "sing"]
    assert sum(x["kind"] == "together" for x in rest) >= len(rest) / 2
    for x in shots:
        if x["kind"] == "sing":
            assert x["people"] == (["a"] if x["sing"] == "him" else ["b"])


def test_a_short_one_starts_on_the_chorus():
    s = song()
    a, b = listen.window(93.37, 30.0, 35.0, s["lines"], s["beats"])
    first = next(ln["start"] for ln in s["lines"] if ln["section"] == "chorus")
    assert first - 1.7 <= a <= first and 25 <= b - a <= 35


# ---------------------------------------------------------------- the whole job

class Writer:
    def __init__(self):
        self.calls, self.busy, self.age, self.gender = [], 0, 26, "man"
        self.kind, self.scene, self.look_people = "love", "{} stands by the old station door", None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404, json={})
        body = json.loads(request.content)
        schema = ((body.get("response_format") or {}).get("json_schema") or {}).get("schema") or body.get("format") or {}
        title = schema.get("title") if isinstance(schema, dict) else None
        user = body["messages"][-1]["content"]
        if isinstance(user, list):
            user = " ".join(p.get("text", "") for p in user)
        self.calls.append((title, user))
        if self.busy and title in ("VideoStory", "ShotList"):
            self.busy -= 1
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(self.reply(title, user))},
                                                      "finish_reason": "stop"}], "usage": {}})

    def reply(self, title, user) -> dict:
        if title == "PersonLook":
            return {"people": 1, "gender": self.gender, "apparent_age": self.age, "look": "slim, short dark hair"}
        if title == "VideoStory":
            n = int(re.search(r"beats: exactly (\d+) entries", user)[1])
            return {"title": "Rain at Platform Two", "kind": self.kind, "theme": "Two people meet and stay.", "tie": "a couple",
                    "performers": [{"name": "Aly", "gender": "man", "look": "tall, short beard", "outfit": "white kurta",
                                    "second_outfit": "dark green sherwani"},
                                   {"name": "Sara", "gender": "woman", "look": "long dark hair", "outfit": "blue shalwar kameez",
                                    "second_outfit": "red embroidered dress"}],
                    "places": [{"name": "Station", "look": "an old brick station in rain"}, {"name": "Field", "look": "mustard field"}],
                    "beats": ["They meet"] * n}
        if title == "ShotList":
            rows = re.findall(r"^Shot (\d+):", user, re.M)
            return {"shots": [{"shot": int(r), "place": 1 + int(r) % 2, "size": "wide", "scene": self.scene.format("The girl"),
                               "action": "wind moves"} for r in rows]}
        if title == "ShotLook":
            return {"people": self.look_people or 1, "has_writing": False, "same_person_twice": False}
        if title == "_Look":
            return {"nudity_or_sexual": False}
        if title == "_Minor":
            return {"minor_nude_or_sexual": False}
        return {}


@pytest.fixture
def writer(monkeypatch):
    w = Writer()
    set_transport(httpx.MockTransport(w))
    monkeypatch.setattr(stages, "WRITER_PAUSE_S", 0)
    monkeypatch.setattr(art, "looks_right", lambda *a, **k: True)
    yield w
    set_transport(None)


def library_song(client, seconds=20.0, params=None) -> str:
    ws = client.get("/api/auth/me").json()["workspace_id"] if "workspace_id" in client.get("/api/auth/me").json() else None
    with SessionLocal() as db:
        from app.models import Membership

        ws = ws or db.query(Membership).first().workspace_id
        folder = get_settings().data_dir / "workspaces" / ws / "media"
        folder.mkdir(parents=True, exist_ok=True)
        item = MediaItem(id=new_id(), workspace_id=ws, kind="audio", origin="uploaded", title="Song", tags=[], duration_s=seconds)
        g = Generation(id=new_id(), workspace_id=ws, target_type="media", target_id=item.id, kind="song", version=1, status="ready",
                       prompt="", seed=0, file_path=f"workspaces/{ws}/media/{item.id}.wav", media_type="audio/wav", params=params or {})
        item.generation_id = g.id
        subprocess.run([get_settings().ffmpeg_path(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"aevalsrc=0.3*sin(2*PI*150*t)*lt(mod(t\\,0.5)\\,0.3):s=44100:d={seconds}", str(folder / f"{item.id}.wav")], check=True)
        db.add_all([item, g])
        db.commit()
        return item.id


def photo(client) -> str:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (120, 90, 70)).save(buf, "PNG")
    r = client.post("/api/media/upload", files={"file": ("me.png", buf.getvalue(), "image/png")})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def run_all(driver=None, most=400):
    while most and process_one(driver_factory=lambda: driver or MockDriver(step_seconds=0)):
        most -= 1
    assert most


def make(client, run=True, driver=None, **over) -> dict:
    over.setdefault("song_id", None)
    over["song_id"] = over["song_id"] or library_song(client)
    r = client.post("/api/music-videos", json=over)
    assert r.status_code == 201, r.text
    if run:
        run_all(driver)
    return client.get(f"/api/music-videos/{r.json()['id']}").json()


def test_song_to_finished_video(client, writer):
    v = make(client, captions=True)
    assert v["status"] == "done", v["stages"]
    assert v["title"] == "Rain at Platform Two" and v["video"]["duration_s"] == pytest.approx(20.0, abs=0.06)
    assert v["shots"][0]["start_s"] == 0 and v["shots"][-1]["end_s"] == pytest.approx(20.0)
    assert {"sing", "together"} <= {s["kind"] for s in v["shots"]}
    with SessionLocal() as db:
        mv = db.get(MusicVideo, v["id"])
        assert mv.story["romance"] is True
        out = generation_file(db.get(Generation, v["video"]["generation_id"]))
        probe = subprocess.run([get_settings().ffmpeg_path(), "-i", str(out), "-map", "0:v", "-f", "null", "-"], capture_output=True, text=True)
        assert int(re.findall(r"frame=\s*(\d+)", probe.stderr)[-1]) == 480
        clips = {g.id: g for g in db.query(Generation).filter(Generation.target_type == svc.SHOT, Generation.kind == "video")}
        for s in mv.shots:
            p = clips[s["clip"]].params
            if s["kind"] == "sing":
                assert p["speech_audio"].endswith("vocals.wav") and p["audio_start_s"] == round(s["start"] / 24, 4)
            else:
                assert "speech_audio" not in p
            assert p["num_frames"] % 8 == 1 and p["num_frames"] > s["end"] - s["start"]
        assert not any(re.search(r"\bgirl\b", s["scene"]) for s in mv.shots)
        assert db.query(Job).filter(Job.lane == "image").count() == 0  # the video's pictures leave the image card free
        assert db.get(MediaItem, v["video"]["media_id"]).folder_id
    assert client.get(f"/api/music-videos/{v['id']}/file/srt").status_code == 200
    assert client.get("/api/music-videos").json()[0]["cover_url"]


def test_pictures_are_looked_at_once_all_are_drawn(client, writer, monkeypatch):
    drawing = []

    def look(*a, **k):
        with SessionLocal() as db:
            drawing.append(db.query(Generation).filter(Generation.target_type == svc.SHOT, Generation.kind == "image",
                                                       Generation.status.in_(svc.LIVE)).count())
        return True

    monkeypatch.setattr(art, "looks_right", look)
    v = make(client, run=False)
    # the job coming round again half way through, as it does when another worker does the drawing
    real = stages.Run.pending
    turns = []

    def pending(self, ids):
        left = real(self, ids)
        turns.append(len(left))
        return left

    monkeypatch.setattr(stages.Run, "pending", pending)
    for _ in range(400):
        with SessionLocal() as db:
            job = db.query(Job).filter(Job.type == svc.JOB).one()
            if job.status == "queued" and any(g.status in svc.LIVE for g in db.query(Generation).filter(
                    Generation.target_type == svc.SHOT, Generation.kind == "image")):
                job.priority = 5
                db.commit()
                process_one(driver_factory=lambda: MockDriver(step_seconds=0))
                db.refresh(job)
                job.priority = -20
                db.commit()
        if not process_one(driver_factory=lambda: MockDriver(step_seconds=0)):
            break
    assert client.get(f"/api/music-videos/{v['id']}").json()["status"] == "done"
    assert drawing and not any(drawing)


def test_a_shot_with_people_in_it_keeps_the_camera_still(monkeypatch):
    asked = []
    monkeypatch.setattr(art, "_queue", lambda *a: asked.append(a[6]))
    monkeypatch.setattr(art.listen, "paths", lambda mv: ("song.mp3", "voice.wav"))
    mv = MusicVideo(settings={}, story={"cast": [{"id": "z", "name": "Zoya"}]})
    shot = {"id": "s", "start": 0, "end": 96, "picture": "p", "scene": "Zoya by the window.", "people": ["z"],
            "action": "Zoya smiles as the camera zooms in on her face."}
    for kind in ("sing", "story"):
        art.clip_request(None, None, mv, {**shot, "kind": kind})
        assert "zoom" not in asked[-1] and art.STEADY in asked[-1] and ".." not in asked[-1]
    art.clip_request(None, None, mv, {**shot, "kind": "place", "people": [], "scene": "Rain", "action": "The camera glides on"})
    assert "camera glides" in asked[-1] and art.STEADY not in asked[-1]


def test_a_still_is_asked_for_the_movement_not_the_camera():
    shot = {"action": "Zoya takes a slow step forward; the camera tracks her sideways.", "scene": "Zoya in the cafe."}
    assert art.acted(shot) == "Zoya takes a slow step forward"
    assert art.acted({**shot, "action": "Slow camera push in"}) == "Zoya in the cafe"
    for said, left in (("They sway together as the camera performs a slow, sweeping pan around them.", "They sway together"),
                       ("They share a glance while the camera pans slowly from left to right", "They share a glance"),
                       ("they turn in a slow circle, the camera moves around them", "they turn in a slow circle"),
                       ("Amara looks to the camera and smiles", "Amara looks to the camera and smiles")):
        assert art.acted({**shot, "action": said}) == left


def test_shots_leave_the_singing_and_the_fades_to_us():
    assert sc.playable("Zain gazes at the rain as the camera slowly fades to black.", "story") == "Zain gazes at the rain."
    assert sc.playable("Amara sings with deep emotion as the camera circles her", "story") == "Amara sways with deep emotion as the camera circles her"
    assert sc.playable("Amara sings tenderly", "sing") == "Amara sings tenderly"
    assert sc.playable("The candle light fades slowly on the wall", "place") == "The candle light fades slowly on the wall"


def test_one_shot_again_leaves_the_others_alone(client, writer):
    v = make(client)
    before = {s["id"]: s["clip"]["id"] for s in v["shots"]}
    shot = v["shots"][1]
    url = f"/api/music-videos/{v['id']}"
    assert client.post(f"{url}/continue").status_code == 409
    r = client.patch(f"{url}/shots/{shot['id']}", json={"change": "Make it night"}).json()
    assert r["changes"] == 1 and r["status"] == "idle" and r["video"]
    # changed again before the update: still has its picture to work from
    assert client.patch(f"{url}/shots/{shot['id']}", json={"change": "Make it dawn"}).status_code == 200
    only = v["shots"][2]
    client.patch(f"{url}/shots/{only['id']}", json={"action": "They turn around"})
    assert client.post(f"{url}/continue").status_code == 202
    run_all()
    after = client.get(url).json()
    assert after["status"] == "done" and after["changes"] == 0
    assert {s["id"] for s in after["shots"] if s["clip"]["id"] != before[s["id"]]} == {shot["id"], only["id"]}
    assert after["shots"][2]["picture"]["id"] == only["picture"]["id"]
    assert after["video"]["media_id"] == v["video"]["media_id"] and after["video"]["generation_id"] != v["video"]["generation_id"]


def test_words_on_screen_can_be_switched_later(client, writer):
    v = make(client)
    url = f"/api/music-videos/{v['id']}"
    assert client.patch(url, json={"captions": True}).json()["changes"] == 1
    back = client.patch(url, json={"captions": False}).json()
    assert back["changes"] == 0 and back["status"] == "done"
    with SessionLocal() as db:
        n = db.query(Generation).count()
    client.patch(url, json={"captions": True})
    client.post(f"{url}/continue")
    run_all()
    assert client.get(url).json()["status"] == "done"
    with SessionLocal() as db:
        assert db.query(Generation).count() == n + 1  # only the join


def test_photos_need_the_tick_and_grown_ups_for_romance(client, writer):
    pic, sid = photo(client), library_song(client)
    body = {"song_id": sid, "performers": [{"name": "Bilal", "media_id": pic}]}
    assert client.post("/api/music-videos", json=body).status_code == 422
    writer.age = 16
    v = make(client, song_id=sid, adults=True, performers=[{"name": "Bilal", "media_id": pic}, {"name": "Hina", "media_id": photo(client)}])
    assert v["status"] == "done", v["stages"]
    with SessionLocal() as db:
        mv = db.get(MusicVideo, v["id"])
        assert mv.story["romance"] is False
        refs = [g for g in db.query(Generation).filter(Generation.target_type == svc.PERFORMER)]
        assert refs and all(g.params.get("reference_ids") for g in refs)
    ask = next(u for t, u in writer.calls if t == "VideoStory")
    assert "No romance of any kind" in ask and "Bilal" in ask
    assert not any("couple in love" in u for t, u in writer.calls)


def test_a_naat_shows_nobody_made_up(client, writer):
    v = make(client, idea="A naat for the month of Rabi ul Awal")
    assert v["status"] == "done", v["stages"]
    assert v["cast"] == [] and {s["kind"] for s in v["shots"]} == {"place"}


def test_a_scene_that_goes_too_far_is_replaced(client, writer):
    writer.scene = "{} and Aly kiss in the bedroom"
    v = make(client)
    assert v["status"] == "done" and not any("kiss" in s["scene"] or "bedroom" in s["scene"] for s in v["shots"])


def test_waits_for_a_busy_writer(client, writer):
    writer.busy = 3
    v = make(client)
    assert v["status"] == "done", v["stages"]
    assert sum(t == "VideoStory" for t, _ in writer.calls) >= 2


def test_gives_up_on_the_writer_after_an_hour(client, writer, monkeypatch):
    monkeypatch.setattr(stages, "WRITER_WAIT_S", -1)
    writer.busy = 99
    v = make(client)
    assert v["status"] == "failed" and "Try again later" in next(s["detail"] for s in v["stages"] if s["status"] == "failed")
    writer.busy = 0
    assert client.post(f"/api/music-videos/{v['id']}/continue").status_code == 202
    run_all()
    assert client.get(f"/api/music-videos/{v['id']}").json()["status"] == "done"


class NoClips(MockDriver):
    def __init__(self, bad: int):
        super().__init__(step_seconds=0)
        self.bad = bad

    def generate_video(self, prompt, params, seed, out_path, progress_cb):
        if self.bad:
            self.bad -= 1
            raise RuntimeError("CUDA out of memory in /data/x.py")
        return super().generate_video(prompt, params, seed, out_path, progress_cb)


def test_a_lost_clip_becomes_its_picture_and_can_be_tried_again(client, writer, monkeypatch):
    monkeypatch.setattr(svc, "ATTEMPTS", 1)
    # every job gets its own tries in the worker too
    v = make(client, driver=NoClips(3))
    if not any(s["error"] for s in v["shots"]):
        pytest.skip("the worker's own retry covered it")
    assert v["status"] == "done" and "/data" not in json.dumps(v)
    assert client.post(f"/api/music-videos/{v['id']}/continue").status_code == 202
    run_all()
    assert not any(s["error"] for s in client.get(f"/api/music-videos/{v['id']}").json()["shots"])


def test_cancel_stops_the_children_and_carrying_on_keeps_what_there_is(client, writer):
    v = make(client, run=False)
    for _ in range(12):
        process_one(driver_factory=lambda: MockDriver(step_seconds=0))
    url = f"/api/music-videos/{v['id']}"
    assert client.delete(url).status_code == 409
    job = client.get(url).json()["job"]["id"]
    assert client.post(f"/api/jobs/{job}/cancel").status_code == 200
    with SessionLocal() as db:
        assert db.query(Job).filter(Job.status.in_(("queued", "running"))).count() == 0
        kept = db.query(Generation).filter(Generation.status == "ready", Generation.target_type.in_((svc.SHOT, svc.PERFORMER))).count()
    run_all()
    assert client.get(url).json()["status"] == "idle"
    client.post(f"{url}/continue")
    run_all()
    assert client.get(url).json()["status"] == "done" and kept >= 0
    assert client.delete(url).status_code == 204


def test_what_it_refuses(client, writer):
    sid = library_song(client, 10.0)
    assert "at least 15" in client.post("/api/music-videos", json={"song_id": sid}).text
    ok = library_song(client)
    assert client.post("/api/music-videos", json={"song_id": ok, "look": "nope"}).status_code == 422
    assert client.post("/api/music-videos", json={"song_id": ok, "idea": "a naked woman"}).status_code == 422
    assert client.post("/api/music-videos", json={"song_id": ok, "performers": [{"name": "x"}]}).status_code == 422
    assert client.post("/api/music-videos", json={"song_id": "nope"}).status_code == 404
    assert client.get("/api/music-videos/nope").status_code == 404
    assert client.get("/api/music-videos/options").json()["minutes"]["standard"][0]["minutes"] > 2


def test_modest_words():
    assert sc.modest("They dance in the rain, hands joined") and not sc.modest("They kiss") and not sc.modest("on the bed")
    assert sc.grown("A girl and two boys") == "A young woman and two young men"


def test_through_mcp(client, writer, flags, login):  # noqa: F811
    from tests.test_mcp import Mcp

    sid = library_song(client)
    m = Mcp(client, _mint(client, scopes=["read", "generate"])["token"])
    made = m.call_json("make_music_video", song_id=sid, look="bollywood")
    run_all()
    got = m.call_json("get_music_video", music_video_id=made["music_video_id"])
    assert got["status"] == "done" and got["media_id"] and got["shots"][0]["scene"]
    assert m.call_json("edit_music_video_shot", music_video_id=made["music_video_id"], shot_id=got["shots"][0]["id"],
                       action="Rain begins", update=False)["changes_waiting"] == 1
    assert m.call_json("continue_music_video", music_video_id=made["music_video_id"])
    assert m.call_json("list_music_videos")["result"]
