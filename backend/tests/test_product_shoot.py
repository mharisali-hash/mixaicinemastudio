"""Product Shoot (M25): products, packshots, Exact mode's paste-back, videos, try-on and the extras."""
import numpy as np
import pytest
from PIL import Image

from app.config import get_settings
from app.db import SessionLocal
from app.models import Generation, MediaItem
from app.product_shoot import compose
from app.product_shoot import recipes as rc
from tests.test_photo_restore import picture, run, upload


def _product(client, fast_driver) -> str:
    ids = upload(client, picture())
    r = client.post("/api/product-shoot/products", json={"source_id": ids["item"], "title": "Red box"})
    assert r.status_code == 201, r.text
    assert r.json()["state"] == "cutting"
    run(fast_driver)
    p = client.get(f"/api/product-shoot/products/{r.json()['id']}").json()
    assert p["state"] == "ready", p
    return p["id"], ids


def _gen(item_id) -> Generation:
    with SessionLocal() as db:
        item = db.get(MediaItem, item_id)
        g = db.get(Generation, item.generation_id)
        db.expunge(g)
        return g


def test_options_lists_everything_the_page_needs(client):
    o = client.get("/api/product-shoot/options").json()
    assert len(o["scenes"]) >= 24 and {s["group"] for s in o["scenes"]} == {g for g, _ in rc.GROUPS}
    assert o["video_lengths"] == [5, 8, 10] and len(o["camera_moves"]) == 8
    assert {"daraz", "amazon", "instagram", "whatsapp", "shopify"} <= {m["id"] for m in o["marketplaces"]}
    assert len(o["wear"]) == 12 and "packaging" in o
    assert o["folder_id"] == client.get("/api/product-shoot/options").json()["folder_id"]
    # nothing see-through or underwear among the things we put on people
    assert not any(w in " ".join(x["label"].lower() for x in o["wear"]) for w in ("lingerie", "swim", "bikini"))


def test_product_is_a_hidden_copy_and_the_original_is_untouched(client, fast_driver):
    pid, ids = _product(client, fast_driver)
    with SessionLocal() as db:
        original = db.get(MediaItem, ids["item"])
        assert original.generation_id == ids["gen"]  # no new version on the user's own picture
        assert db.get(MediaItem, pid).home == "product-shoot:product"
    listed = client.get("/api/media", params={"kind": "image"}).json()["items"]
    assert pid not in [i["id"] for i in listed] and ids["item"] in [i["id"] for i in listed]
    assert [p["id"] for p in client.get("/api/product-shoot/products").json()] == [pid]
    assert client.delete(f"/api/product-shoot/products/{pid}").status_code == 204
    assert client.get("/api/product-shoot/products").json() == []


def test_packshot_draws_marketplace_sizes_on_the_cpu(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    r = client.post("/api/product-shoot/packshot", json={"product_ids": [pid], "marketplaces": ["daraz", "story"],
                                                         "shadow": "reflection"})
    assert r.status_code == 201, r.text
    items = r.json()["items"]
    assert [(i["width"], i["height"]) for i in items] == [(1000, 1000), (1080, 1920)]
    g = _gen(items[0]["id"])
    im = Image.open(get_settings().data_dir / g.file_path).convert("RGB")
    assert im.getpixel((5, 5)) == (255, 255, 255)
    assert g.params["product_shoot"]["tab"] == "packshot"


def test_exact_mode_stages_then_pastes_the_real_product_back(client, fast_driver, monkeypatch):
    pid, _ = _product(client, fast_driver)
    r = client.post("/api/product-shoot/photos", json={"product_ids": [pid], "scene_id": "marble", "takes": 1,
                                                       "aspect": "4:5"})
    assert r.status_code == 202, r.text
    body = r.json()
    item = body["items"][0]
    g = _gen(item["id"])
    recipe = g.params["product_shoot"]
    assert recipe["mode"] == "exact" and recipe["paste"]["layer"].endswith(".layer.png")
    assert g.params["model"] == "qwen_image_edit_2511"
    assert "Keep the product" in g.prompt and "white marble" in g.prompt
    run(fast_driver)
    g = _gen(item["id"])
    assert g.status == "ready", g.status
    # the mock's take doesn't line up with the canvas, so the guard keeps it as drawn and says so
    assert "pasted" in g.params["product_shoot"]["result"]


def test_free_mode_sends_the_product_photo_itself(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    r = client.post("/api/product-shoot/photos", json={"product_ids": [pid], "mode": "free", "scene_text":
                                                       "on a beach at sunset", "takes": 2})
    assert r.status_code == 202, r.text
    g = _gen(r.json()["items"][0]["id"])
    assert "paste" not in g.params["product_shoot"] and "beach at sunset" in g.prompt
    assert len(r.json()["items"]) == 2


def test_photos_one_run_per_marketplace_shape(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    r = client.post("/api/product-shoot/photos", json={"product_ids": [pid], "scene_id": "velvet", "takes": 1,
                                                       "marketplaces": ["daraz", "instagram", "story", "amazon"]})
    assert r.status_code == 202, r.text
    shapes = sorted(_gen(i["id"]).params["product_shoot"]["aspect"] for i in r.json()["items"])
    assert shapes == ["1:1", "4:5", "9:16"]


def test_unknown_scene_and_no_scene_are_refused(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    assert client.post("/api/product-shoot/photos", json={"product_ids": [pid], "scene_id": "moon"}).status_code == 422
    assert client.post("/api/product-shoot/photos", json={"product_ids": [pid]}).status_code == 422


def test_paste_back_guard():
    rng = np.random.default_rng(1)
    prod = Image.fromarray(rng.integers(0, 255, (120, 80, 3), dtype=np.uint8)).convert("RGBA")
    canvas, placed = compose.stage(prod, "1:1", "studio")
    aligned = np.asarray(canvas).astype(np.float32) * 0.8 + 20  # relit but in place
    assert compose.alignment(Image.fromarray(aligned.astype(np.uint8)), placed) > compose.GUARD_MIN
    moved = Image.fromarray(np.roll(np.asarray(canvas), 60, axis=1))
    assert compose.alignment(moved, placed) < compose.GUARD_MIN


def test_paste_back_writes_the_product_pixels(tmp_path):
    rng = np.random.default_rng(2)
    prod = Image.fromarray(rng.integers(0, 255, (200, 150, 3), dtype=np.uint8)).convert("RGBA")
    canvas, placed = compose.stage(prod, "1:1", "studio")
    take = Image.fromarray((np.asarray(canvas) * 0.9).astype(np.uint8))
    take.save(tmp_path / "t.png")
    placed.save(tmp_path / "l.png")
    out = compose.paste_back(tmp_path / "t.png", tmp_path / "l.png", match_light=False)
    assert out["pasted"]
    a = np.asarray(Image.open(tmp_path / "t.png"), dtype=np.int16)
    inside = np.asarray(placed.getchannel("A")) == 255
    core = np.asarray(placed.getchannel("A").resize(placed.size)) == 255
    assert np.abs(a[inside & core] - np.asarray(canvas, dtype=np.int16)[inside & core]).mean() < 6


def test_video_holds_the_product_still_on_ltx(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    pk = client.post("/api/product-shoot/packshot", json={"product_ids": [pid]}).json()["items"][0]
    r = client.post("/api/product-shoot/videos", json={"image_id": pk["id"], "camera": "orbit",
                                                       "scene_motion": "mist", "duration_s": 8})
    assert r.status_code == 202, r.text
    g = _gen(r.json()["id"])
    assert rc.KEEP_PRODUCT in g.prompt and "orbits" in g.prompt and "mist" in g.prompt
    assert g.params["model"].startswith("ltx")
    assert client.post("/api/product-shoot/videos", json={"image_id": pk["id"], "duration_s": 7}).status_code == 422
    s = client.get(f"/api/product-shoot/suggest-motion/{pk['id']}").json()
    assert len(s["camera"]) == 3


def test_ai_model_then_try_on_needs_no_consent(client, fast_driver):
    r = client.post("/api/product-shoot/models", json={"gender": "woman", "age": "30s", "count": 1})
    assert r.status_code == 202, r.text
    model = r.json()["items"][0]
    assert "adult" in _gen(model["id"]).prompt and "modestly dressed" in _gen(model["id"]).prompt
    run(fast_driver)
    assert [m["id"] for m in client.get("/api/product-shoot/models").json()] == [model["id"]]
    garment = upload(client, picture())["item"]
    r = client.post("/api/product-shoot/on-model", json={"person_ids": [model["id"]], "product_ids": [garment],
                                                         "category": "shoes"})
    assert r.status_code == 202, r.text
    # shoes: the full look and a feet close-up
    framings = [_gen(i["id"]).params["product_shoot"]["framing"] for i in r.json()["items"]]
    assert framings == ["full", "feet"]
    assert "same coverage or more" in _gen(r.json()["items"][0]["id"]).prompt


def test_real_person_needs_consent_and_no_underwear(client, fast_driver):
    person = upload(client, picture())["item"]
    garment = upload(client, picture())["item"]
    body = {"person_ids": [person], "product_ids": [garment], "category": "top"}
    r = client.post("/api/product-shoot/on-model", json=body)
    assert r.status_code == 422 and "permission" in r.json()["detail"]
    r = client.post("/api/product-shoot/on-model", json={**body, "consent": True, "note": "make it a bikini top"})
    assert r.status_code == 422
    r = client.post("/api/product-shoot/on-model", json={**body, "consent": True})
    assert r.status_code == 202, r.text
    assert _gen(r.json()["items"][0]["id"]).params["product_shoot"]["consent"]["ticked"] is True


def test_views_colours_room_packaging(client, fast_driver):
    pid, ids = _product(client, fast_driver)
    pk = client.post("/api/product-shoot/packshot", json={"product_ids": [pid]}).json()["items"][0]
    r = client.post("/api/product-shoot/views", json={"image_id": pk["id"], "views": ["side", "back"]})
    assert r.status_code == 202 and len(r.json()["items"]) == 2
    r = client.post("/api/product-shoot/colours", json={"image_id": pk["id"], "colours": ["navy blue", "olive"]})
    assert r.status_code == 202 and "olive" in _gen(r.json()["items"][1]["id"]).prompt
    room = upload(client, picture())["item"]
    r = client.post("/api/product-shoot/room", json={"room_id": room, "product_id": pid, "size_cm": 40})
    assert r.status_code == 202 and "40 cm" in _gen(r.json()["items"][0]["id"]).prompt
    r = client.post("/api/product-shoot/packaging", json={"design_id": ids["item"], "kinds": ["box", "mug"]})
    assert r.status_code == 202 and len(r.json()["items"]) == 2


def test_listing_set_and_callouts_and_looks(client, fast_driver):
    pid, _ = _product(client, fast_driver)
    r = client.post("/api/product-shoot/listing-set", json={"product_id": pid, "group": "beauty"})
    assert r.status_code == 202, r.text
    assert len(r.json()["packshots"]) == 1 and len(r.json()["items"]) == 3
    pk = r.json()["packshots"][0]
    r = client.post("/api/product-shoot/callouts", json={"image_id": pk["id"], "notes": [
        {"text": "100% cotton", "x": 0.4, "y": 0.4}, {"text": "پائیدار", "x": 0.6, "y": 0.6}]})
    assert r.status_code == 201, r.text
    r = client.post("/api/product-shoot/looks", json={"name": "Marble", "recipe": {"scene_id": "marble",
                                                                                   "shot": "studio", "junk": 1}})
    assert r.status_code == 201 and r.json()["recipe"] == {"scene_id": "marble", "shot": "studio"}
    assert len(client.get("/api/product-shoot/looks").json()) == 1
    assert client.delete(f"/api/product-shoot/looks/{r.json()['id']}").status_code == 204


@pytest.mark.parametrize("style", list(rc.SHADOWS))
def test_every_shadow_draws(style):
    prod = Image.new("RGBA", (100, 160), (200, 30, 30, 255))
    im = compose.packshot(prod, (400, 400), 0.8, "#ffffff", style)
    assert im.size == (400, 400)


def test_mcp_product_photos_waits_for_the_cut_out_then_shoots(client, anon, fast_driver):
    from tests.test_api_tokens import _mint
    from tests.test_mcp import Mcp

    ids = upload(client, picture())
    m = Mcp(anon, _mint(client, ["read", "generate"])["token"])
    first = m.call_json("product_shoot_photos", product=ids["item"], scene="marble")
    assert first["job_id"] and "call this tool again" in first["next"]
    run(fast_driver)
    out = m.call_json("product_shoot_photos", product=first["product_id"], scene="marble", takes=1)
    assert len(out["items"]) == 1 and out["jobs"]
    pk = m.call_json("product_shoot_photos", product=first["product_id"], mode="packshot")
    assert pk["items"][0]["width"] == 1024
    v = m.call_json("product_shoot_video", image_id=pk["items"][0]["media_id"], camera="orbit")
    assert v["job"]["job_id"]
    t = m.call_json("try_on", person_id=ids["item"], product_ids=[ids["item"]], category="top", consent=True)
    assert len(t["items"]) == 1
