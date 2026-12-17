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
    assert mc.h3_frames(5) == 124 and mc.h3_frames(30) == mc.h3_frames(15) == 362


def test_template_with_and_without_pictures():
    g, _ = build("minimax_h3", {"prompt": "rain", "width": 768, "height": 1344, "num_frames": 124, "seed": 3})
    assert not titles(g) & {"FirstImage", "LastImage", "FirstScale", "LastScale"}
    pos = node(g, "Positive")
    assert "first_frame" not in pos and "last_frame" not in pos and (pos["width"], pos["length"]) == (768, 124)
    assert node(g, "Save")["audio"] == [find_node(g, "AudioDecode"), 0]
    assert node(g, "Scheduler")["model"] == [find_node(g, "Turbo"), 0]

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
    bad = client.post("/api/videos/generate", json={"prompt": "x", "model": "minimax_h3", "duration_s": 20})
    assert bad.status_code == 422 and "15.0 s" in bad.json()["detail"]

    monkeypatch.setattr(get_settings(), "video_allow_noncommercial", False)
    assert mc.hidden(mc.MODELS["minimax_h3"]) and not mc.hidden(mc.MODELS["ltx23_hq"])
    assert client.post("/api/videos/generate", json={"prompt": "x", "model": "minimax_h3"}).status_code == 422
    assert "minimax_h3" not in [m["id"] for m in client.get("/api/models?type=video").json()]
