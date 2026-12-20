"""Product Shoot, New product: a product from words, exact and designed logos, the brand kit, and packs."""
from types import SimpleNamespace

from PIL import Image, ImageDraw

from app import ideogram_caption as ic
from app.config import get_settings
from app.db import SessionLocal
from app.models import BrandKit, Generation, MediaItem
from app.product_shoot import branding as bp
from app.product_shoot import logo_marks as lm
from tests.test_photo_restore import picture, run, upload


def _gen(item_id) -> Generation:
    with SessionLocal() as db:
        item = db.get(MediaItem, item_id)
        g = db.get(Generation, item.generation_id)
        db.expunge(g)
        return g


def _kit(client) -> dict:
    logos = client.post("/api/product-shoot/logos/exact", json={"name": "Hay Jagrys", "what": "Pure Jaggery",
                                                                 "feel": "desi"}).json()
    r = client.post("/api/product-shoot/brand", json={"logo_id": logos[0]["id"], "name": "Hay Jagrys",
                                                      "feel": "desi"})
    assert r.status_code == 201, r.text
    return r.json()


def test_options_carry_the_new_product_lists(client):
    o = client.get("/api/product-shoot/options").json()["new_product"]
    assert {f["id"] for f in o["feels"]} == set(lm.FEELS)
    assert {"stand_pouch", "window_pouch", "kraft_pouch", "tuck_box", "gift_box"} <= {p["id"] for p in o["packs"]}


def test_product_from_words_is_kept_off_the_library(client):
    r = client.post("/api/product-shoot/new", json={"what": 'golden "jaggery" cubes', "count": 2})
    assert r.status_code == 202, r.text
    ids = [i["id"] for i in r.json()["items"]]
    assert len(ids) == 2
    g = _gen(ids[0])
    assert "golden jaggery cubes" in g.prompt and "without any packaging" in g.prompt
    assert "label" in g.params["negative"]
    assert [i["id"] for i in client.get("/api/product-shoot/new").json()] == ids[::-1] or \
        {i["id"] for i in client.get("/api/product-shoot/new").json()} == set(ids)
    listed = {i["id"] for i in client.get("/api/media", params={"kind": "image"}).json()["items"]}
    assert not listed & set(ids)


def test_exact_logos_are_transparent_and_spelt_as_typed(client):
    r = client.post("/api/product-shoot/logos/exact", json={"name": "Hay Jagrys", "what": "Pure Cane Jaggery",
                                                             "feel": "natural", "palette": ["#123456"]})
    assert r.status_code == 201, r.text
    items = r.json()
    assert len(items) == len(lm.LAYOUTS)
    g = _gen(items[0]["id"])
    assert g.params["product_shoot"]["name"] == "Hay Jagrys" and g.params["product_shoot"]["colours"][0] == "#123456"
    im = Image.open(get_settings().data_dir / g.file_path)
    assert im.mode == "RGBA" and im.getpixel((2, 2))[3] == 0
    assert len(client.get("/api/product-shoot/logos").json()) == len(lm.LAYOUTS)


def test_every_feel_and_layout_draws_long_and_short_names():
    for feel, f in lm.FEELS.items():
        cols = [h for h, _ in f.palette]
        for layout in lm.LAYOUTS:
            for name in ("Mithu", "Shan Foods Pakistan Limited"):
                im = lm.draw(layout, name, what="Pure Jaggery", tagline="Slow cooked", feel=feel, colours=cols)
                assert im.getbbox() is not None


def test_brand_kit_from_a_logo_on_white_gets_the_white_keyed_out(client):
    img = Image.new("RGB", (400, 400), "white")
    ImageDraw.Draw(img).ellipse((100, 100, 300, 300), fill="#7a1f1f")
    path = get_settings().data_dir / "logo_on_white.png"
    img.save(path)
    with open(path, "rb") as fh:
        up = client.post("/api/media/upload", files={"file": ("logo.png", fh, "image/png")})
    assert up.status_code in (200, 201), up.text
    r = client.post("/api/product-shoot/brand", json={"logo_id": up.json()["id"], "name": "Hay Jagrys",
                                                      "feel": "desi", "tagline": "Slow cooked"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["logo_id"] != up.json()["id"]
    cut = Image.open(get_settings().data_dir / _gen(body["logo_id"]).file_path)
    assert cut.mode == "RGBA" and cut.getpixel((1, 1))[3] == 0
    with SessionLocal() as db:
        kit = db.get(BrandKit, body["kit_id"])
        assert kit.name == "Hay Jagrys" and kit.tagline == "Slow cooked"
        assert kit.logos["primary"]["media_id"] == body["logo_id"] and kit.palette[0]["hex"] == "#7a1f1f"


def test_packs_print_only_the_typed_words(client, fast_driver):
    kit = _kit(client)
    product = upload(client, picture())["item"]
    r = client.post("/api/product-shoot/packs", json={
        "kit_id": kit["kit_id"], "product_id": product, "what": "Pure Jaggery", "weight": "500 g",
        "kinds": ["window_pouch", "tuck_box"], "show": "spilling"})
    assert r.status_code == 202, r.text
    items = r.json()["items"]
    assert len(items) == 2
    g = _gen(items[0]["id"])
    assert '"Pure Jaggery" "500 g"' in g.prompt and "clear window" in g.prompt and "spilling" in g.prompt
    assert "No other words" in g.prompt and g.params["model"] == "qwen_image_edit_2511"
    assert g.params["product_shoot"]["pack_text"]["name"] == "Hay Jagrys"
    assert "window" not in _gen(items[1]["id"]).prompt.split("Print the logo")[1]
    run(fast_driver)
    assert _gen(items[0]["id"]).status == "ready"
    listed = client.get("/api/product-shoot/packs", params={"kit_id": kit["kit_id"]}).json()
    assert {i["id"] for i in listed} == {i["id"] for i in items}
    assert client.get("/api/product-shoot/packs", params={"kit_id": "other"}).json() == []


def test_pack_without_a_product_is_the_pack_alone(client):
    kit = _kit(client)
    r = client.post("/api/product-shoot/packs", json={"kit_id": kit["kit_id"], "kinds": ["kraft_pouch"],
                                                      "show": "spilling"})
    assert r.status_code == 202, r.text
    assert "picture 2" not in _gen(r.json()["items"][0]["id"]).prompt


def test_packs_refuse_a_kit_without_logo_and_unknown_packs(client):
    with SessionLocal() as db:
        ws = db.get(MediaItem, upload(client, picture())["item"]).workspace_id
        k = BrandKit(workspace_id=ws, name="Empty", settings={})
        db.add(k)
        db.commit()
        kid = k.id
    assert client.post("/api/product-shoot/packs", json={"kit_id": kid, "kinds": ["tin"]}).status_code == 422
    kit = _kit(client)
    assert client.post("/api/product-shoot/packs", json={"kit_id": kit["kit_id"],
                                                         "kinds": ["barrel"]}).status_code == 422


def test_misspelt_name_on_a_pack_is_redrawn_once(tmp_path, monkeypatch):
    first = tmp_path / "pack.png"
    Image.new("RGB", (8, 8), "red").save(first)
    reads = iter([["Hay Jagrus", "500 g"], ["Hay Jagrys", "500 g"]])
    monkeypatch.setattr(ic, "read_text", lambda path, tick=None: SimpleNamespace(lines=next(reads), other_script=False))
    seeds = []

    def render(seed, path):
        seeds.append(seed)
        Image.new("RGB", (8, 8), "blue").save(path)
        return "second"

    gen = SimpleNamespace(seed=5, params={"product_shoot": {"pack_text": {"name": "Hay Jagrys",
                                                                          "lines": ["Hay Jagrys", "500 g"]}}})
    ctx = SimpleNamespace(progress=lambda *a: None)
    out = bp.second_look(ctx, gen, render, first, "first")
    assert out == "second" and len(seeds) == 1 and gen.seed == seeds[0]
    rec = gen.params["product_shoot"]["name_check"]
    assert rec["name_ok"] and rec["first"]["name_missing"] == ["jagrys"]
    assert Image.open(first).getpixel((0, 0)) == (0, 0, 255)


def test_right_name_first_time_is_not_redrawn(tmp_path, monkeypatch):
    first = tmp_path / "pack.png"
    Image.new("RGB", (8, 8), "red").save(first)
    monkeypatch.setattr(ic, "read_text", lambda path, tick=None: SimpleNamespace(lines=["HAY JAGRYS"],
                                                                                 other_script=False))
    gen = SimpleNamespace(seed=5, params={"product_shoot": {"pack_text": {"name": "Hay Jagrys",
                                                                          "lines": ["Hay Jagrys"]}}})
    out = bp.second_look(SimpleNamespace(progress=lambda *a: None), gen, lambda s, p: 1 / 0, first, "first")
    assert out == "first" and gen.params["product_shoot"]["name_check"]["name_ok"]


def test_designed_logos_go_to_ideogram_with_the_name_quoted(client):
    r = client.post("/api/product-shoot/logos/designed", json={"name": "Hay Jagrys", "what": "jaggery",
                                                                "feel": "premium", "count": 2})
    assert r.status_code == 202, r.text
    g = _gen(r.json()["items"][0]["id"])
    assert g.params["model"] == "ideogram4" and '"Hay Jagrys"' in g.prompt or '"Hay Jagrys"' in \
        g.params.get("user_prompt", "")
