"""MiniMax H3 in Create Video: template, frame counts, start + end pictures, the licence switch."""
import pytest

from app import models_catalog as mc
from app.config import get_settings
from app.db import SessionLocal
from app.drivers.comfy import plan_generation
from app.models import Generation
from app.workflows import build, find_node
from tests.test_library import png_bytes, upload
from tests.test_models_catalog import Lookup, node, titles


def test_frames_are_17n_plus_5():
    for secs in (1, 4, 5, 7.5, 10, 15, 30):
        f = mc.h3_frames(secs)
        assert f % 17 == 5 and f >= secs * 24 or secs > mc.H3_MAX_S
    assert mc.h3_frames(5) == 124 and mc.h3_frames(30) == mc.h3_frames(10) == 243


def test_template_with_and_without_pictures():
    g, _ = build("minimax_h3", {"prompt": "rain", "width": 768, "height": 1344, "num_frames": 124, "seed": 3})
    assert not titles(g) & {"FirstImage", "LastImage", "FirstScale", "LastScale"}
    pos = node(g, "Positive")
    assert "first_frame" not in pos and "last_frame" not in pos and (pos["width"], pos["length"]) == (768, 124)
    assert node(g, "Save")["audio"] == [find_node(g, "AudioDecode"), 0]
    # W4A8 model -> turbo LoRA -> sparse attention -> sampler (h3lite's settings, 17 Dec compare)
    assert node(g, "Scheduler")["model"] == node(g, "Guider")["model"] == [find_node(g, "Sparse"), 0]
    assert node(g, "Sparse")["model"] == [find_node(g, "Turbo"), 0] and "w4a8" in node(g, "UNet")["unet_name"]

    g, _ = build("minimax_h3", {"prompt": "x", "first_image": "a.png", "last_image": "b.png", "width": 1344,
                                "height": 768})
    pos = node(g, "Positive")
    assert pos["first_frame"] == [find_node(g, "FirstScale"), 0] and pos["last_frame"] == [find_node(g, "LastScale"), 0]
    assert (node(g, "LastScale")["width"], node(g, "LastScale")["height"]) == (1344, 768)


def test_start_and_end_plan(tmp_path):
    p = plan_generation("video", "she turns and smiles", {"model": "minimax_h3", "aspect_ratio": "9:16",
                        "duration_s": 5, "first_frame_id": "s", "last_frame_id": "e"}, 1, Lookup(tmp_path))
    assert p.template == "minimax_h3" and set(p.images) == {"first_image", "last_image"}
    assert (p.inputs["width"], p.inputs["height"], p.inputs["num_frames"]) == (768, 1344, 124)
    assert "Nobody talks" in p.inputs["prompt"]  # it writes its own soundtrack, like LTX


def test_create_video_with_h3(client, monkeypatch):
    a = upload(client, "a.png", png_bytes(), "image/png").json()
    b = upload(client, "b.png", png_bytes(), "image/png").json()
    r = client.post("/api/videos/generate", json={"prompt": "she walks to the door", "model": "minimax_h3",
                                                  "image_id": a["id"], "end_image_id": b["id"], "duration_s": 5})
    assert r.status_code == 202, r.text
    with SessionLocal() as db:
        g = db.get(Generation, r.json()["generation_id"])
        assert g.params["num_frames"] == 124 and g.params["duration_s"] == pytest.approx(123 / 24, abs=1e-3)
        assert g.params["last_frame_id"] == b["generation_id"]
    # past 10 s H3 makes it in pieces that share 22 frames and joins them, like an LTX long take
    r = client.post("/api/videos/generate", json={"prompt": "x", "model": "minimax_h3", "duration_s": 20})
    assert r.status_code == 202, r.text
    with SessionLocal() as db:
        p = db.get(Generation, r.json()["generation_id"]).params
        assert p["longtake"] and p["engine"] == "h3" and p["continuity"] == "context" and p["context_frames"] == 22
        assert len(p["chunks"]) == 3 and p["duration_s"] == 20 and p["num_frames"] == 481

    monkeypatch.setattr(get_settings(), "video_allow_noncommercial", False)
    assert mc.hidden(mc.MODELS["minimax_h3"]) and not mc.hidden(mc.MODELS["ltx23_hq"])
    assert client.post("/api/videos/generate", json={"prompt": "x", "model": "minimax_h3"}).status_code == 422
    assert "minimax_h3" not in [m["id"] for m in client.get("/api/models?type=video").json()]


# ------------------------------------------------------------------ H3 as the default engine (owner, 17 Dec)

@pytest.fixture
def h3_engine(monkeypatch):
    monkeypatch.setattr(get_settings(), "video_engine", "h3")
    monkeypatch.setattr(get_settings(), "film_lipsync_engine", "h3")


def test_default_follows_the_engine(h3_engine, monkeypatch):
    assert mc.default_for("video").id == "minimax_h3" and mc.video_engine() == "h3"
    assert mc.h3_fits(10) and not mc.h3_fits(11)
    monkeypatch.setattr(get_settings(), "video_allow_noncommercial", False)
    # H3 switched off: everything falls back to LTX and Wan S2V by itself
    assert mc.default_for("video").id == "ltx23_distilled" and mc.lipsync_engine("h3") == "wan_s2v"


def test_takes_and_lipsync_go_to_h3(h3_engine, tmp_path):
    lk = Lookup(tmp_path)
    p = plan_generation("take", "she turns", {"first_frame_id": "s", "duration_s": 4, "aspect_ratio": "9:16"}, 1, lk)
    # 97 frames asked for; H3 renders 107 and the graph cuts back to 97, picture and sound
    assert p.template == "minimax_h3" and p.inputs["num_frames"] == 107 and p.inputs["out_frames"] == 97
    g, _ = build(p.template, {**p.inputs, "first_image": "a.png"})
    assert node(g, "Save")["images"] == [find_node(g, "Cut"), 0] and node(g, "Cut")["length"] == 97

    p = plan_generation("take", "he speaks", {"first_frame_id": "s", "speech_audio": "/v.wav", "num_frames": 145,
                                              "audio_start_s": 2.5}, 1, lk)
    assert p.template == "minimax_h3" and set(p.images) == {"first_image", "speech_audio"}
    assert (p.inputs["audio_start_s"], p.inputs["audio_s"], p.inputs["out_frames"]) == (2.5, round(145 / 24, 4), 145)
    g, _ = build(p.template, {**p.inputs, "first_image": "a.png", "speech_audio": "v.wav"})
    assert node(g, "Guider")["conditioning"] == [find_node(g, "AudioGuide"), 0]
    assert node(g, "SpeechTrim")["start_index"] == 2.5

    # a film that chose Wan S2V keeps it
    p = plan_generation("take", "he speaks", {"first_frame_id": "s", "speech_audio": "/v.wav", "duration_s": 5,
                                              "lipsync_engine": "wan_s2v"}, 1, lk)
    assert p.template == "wan22_s2v"


def test_create_video_defaults_and_audio(client, h3_engine, tmp_path):
    from tests.test_audio import tone

    a = upload(client, "a.png", png_bytes(), "image/png").json()
    r = client.post("/api/videos/generate", json={"prompt": "waves", "duration_s": 5}).json()
    assert r["model_resolved"] == "minimax_h3"
    # past 10 s it stays on H3, in pieces
    assert client.post("/api/videos/generate", json={"prompt": "waves", "duration_s": 30}).json()["model_resolved"] \
        == "minimax_h3"
    assert next(m for m in client.get("/api/models?type=video").json() if m["default"])["id"] == "minimax_h3"

    voice = upload(client, "v.wav", tone(tmp_path / "v.wav", 3.0), "audio/wav").json()
    r = client.post("/api/videos/generate", json={"prompt": "he talks", "image_id": a["id"], "audio_id": voice["id"],
                                                  "duration_s": 10})
    assert r.status_code == 202, r.text
    with SessionLocal() as db:
        g = db.get(Generation, r.json()["generation_id"])
        assert g.params["speech_audio"].endswith(".wav") and g.params["lipsync_engine"] == "h3"
        assert g.params["duration_s"] == pytest.approx(3.0, abs=0.1)
    bad = client.post("/api/videos/generate", json={"prompt": "x", "model": "ltx23_distilled", "audio_id": voice["id"]})
    assert bad.status_code == 422 and "MiniMax H3" in bad.json()["detail"]


def test_h3_makes_10_seconds_in_one_go(h3_engine, tmp_path):
    from app import shot_speech

    p = plan_generation("take", "a long walk", {"first_frame_id": "s", "duration_s": 10}, 1, Lookup(tmp_path))
    assert p.template == "minimax_h3" and p.inputs["num_frames"] == 243 and p.inputs["out_frames"] == 241
    params = {}
    shot_speech.timing(params, 10.0, allow_long=True)
    assert "longtake" not in params and params["num_frames"] == 241
    # 15 s in one go cut to a second shot after 3.5 s (18 Dec), so 13 s is two pieces now
    params = {}
    shot_speech.timing(params, 13.0, allow_long=True)
    assert params["longtake"] is True and len(params["chunks"]) == 2


def test_long_h3_takes_are_made_in_pieces(h3_engine, tmp_path):
    from app import longtake, shot_speech

    chunks = longtake.h3_chunks(40)
    # 961 frames: five pieces of at most 10 s, each repeating the last 22 frames of the one before
    assert len(chunks) == 5 and max(c["frames"] for c in chunks) <= 241
    assert chunks[-1]["start_frame"] + chunks[-1]["frames"] == 961
    assert all(b["start_frame"] == a["start_frame"] + a["frames"] - 22 for a, b in zip(chunks, chunks[1:]))
    assert len(longtake.h3_chunks(10)) == 1 and longtake.h3_chunks(10)[0]["frames"] == 241
    assert longtake.is_long(11) and not longtake.is_long(10) and longtake.is_long(11, "ltx")

    p = plan_generation("take_chunk", "he keeps talking", {
        "engine": "h3", "chunk_idx": 1, "num_frames": 231, "first_image_path": str(tmp_path / "last_0.png"),
        "speech_audio": "/v.wav", "audio_start_s": 15.0, "aspect_ratio": "9:16"}, 1, Lookup(tmp_path))
    assert p.template == "minimax_h3" and set(p.images) == {"first_image", "speech_audio"}
    assert p.inputs["audio_start_s"] == 15.0 and p.inputs["out_frames"] == 231 and p.inputs["width"] == 768

    # a lip-synced take keeps the last-frame join: the hand-over was only tried without a voice on top
    params = {"duration_s": 40}
    shot_speech.timing(params, 40.0, allow_long=True)
    assert params["engine"] == "h3" and params["continuity"] == "i2v" and len(params["chunks"]) == 4
    assert params["context_frames"] == 1
    assert longtake.estimate(40, engine="h3")["chunks"] == 5


def test_a_later_piece_carries_on_from_the_last_22_frames(h3_engine, tmp_path):
    tail = tmp_path / "tail_0.mp4"
    p = plan_generation("take_chunk", "he walks on", {
        "engine": "h3", "chunk_idx": 1, "num_frames": 231, "context_video": str(tail), "context_frames": 22,
        "last_frame_id": "e", "aspect_ratio": "16:9"}, 1, Lookup(tmp_path))
    assert set(p.images) == {"context_video", "last_image"} and p.sources["context_frames"] == 22
    assert p.inputs["prompt"].startswith("One continuous shot that carries straight on")
    g, _ = build(p.template, {**p.inputs, "context_video": "tail.mp4", "last_image": "e.png"})
    guide = node(g, "ContextGuide")
    assert node(g, "Guider")["conditioning"] == [find_node(g, "ContextGuide"), 0]
    assert guide["image"] == [find_node(g, "ContextScale"), 0] and guide["audio"] == [find_node(g, "ContextVideo"), 2]
    assert guide["positive"] == [find_node(g, "Positive"), 0] and node(g, "ContextScale")["width"] == 1344
    assert "first_frame" not in node(g, "Positive")
    # without one, the guide is gone and the sampler sees the plain conditioning
    g, _ = build(p.template, {"prompt": "x", "num_frames": 124})
    assert not titles(g) & {"ContextVideo", "ContextScale", "ContextGuide"}
    assert node(g, "Guider")["conditioning"] == [find_node(g, "Positive"), 0]


def test_a_start_picture_keeps_its_person_and_place(tmp_path):
    lk = Lookup(tmp_path)
    p = plan_generation("video", "a boy talks in a cosy living room", {"model": "minimax_h3", "duration_s": 5,
                        "first_frame_id": "s"}, 1, lk)
    # without this H3 played the picture as shot one and cut to another boy in another room (18 Dec)
    assert p.inputs["prompt"].startswith("One continuous shot") and "cosy living room" in p.inputs["prompt"]
    p = plan_generation("video", "waves at dusk", {"model": "minimax_h3", "duration_s": 5}, 1, lk)
    assert p.inputs["prompt"].startswith("waves at dusk")
