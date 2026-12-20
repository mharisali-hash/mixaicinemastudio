"""The later MCP tools (app.mcp_more): uploads, models, image-to-image, maps, zips and Product Shoot's tabs."""
import base64

from tests.test_api_tokens import _mint, flags, login  # noqa: F401  (fixtures)
from tests.test_library import png_bytes
from tests.test_mcp import ACCEPT, Mcp, _drain  # noqa: F401


def _m(client, anon):
    return Mcp(anon, _mint(client, ["read", "generate"])["token"])


def _upload(m, name="shoe.png", size=(320, 320)):
    return m.call_json("upload_media", filename=name, data_base64=base64.b64encode(png_bytes(size)).decode())


def test_upload_then_restyle_and_map(client, anon, fast_driver):
    m = _m(client, anon)
    up = _upload(m)
    assert up["kind"] == "image" and up["width"] == 320
    bad = m.call("upload_media", filename="x.png", data_base64=base64.b64encode(b"not a picture").decode())
    assert bad["isError"]

    out = m.call_json("image_to_image", source_id=up["media_id"], prompt="oil painting", strength=0.5,
                      negative="text", magic_prompt="off")
    assert len(out["items"]) == 1 and out["jobs"] and out["next"]
    out = m.call_json("image_from_map", source_id=up["media_id"], control="depth", prompt="a castle")
    assert out["items"]
    _drain(fast_driver)


def test_models_say_where_negatives_work(client, anon):
    rows = {r["id"]: r for r in _m(client, anon).call_json("list_models", type="image")["models"]}
    assert rows["zimage_turbo"]["negative"] is False
    assert {s["id"]: s["negative"] for s in rows["qwen_image_2512"]["speeds"]}["full"] is True


def test_zip_by_ids_or_everything(client, anon, fast_driver):
    m = _m(client, anon)
    a, b = _upload(m, "a.png"), _upload(m, "b.png", (200, 200))
    one = m.call_json("download_zip", ids=[a["media_id"]])
    every = m.call_json("download_zip", kind="image")
    assert one["done"] == [a["media_id"]] and set(every["done"]) >= {a["media_id"], b["media_id"]}
    _drain(fast_driver)
    done = m.call_json("get_job", job_id=every["jobs"][0]["job_id"])
    assert done["status"] == "done"


def test_new_product_logos_brand_and_packs(client, anon, fast_driver):
    m = _m(client, anon)
    opts = m.call_json("product_shoot_options")
    assert "stand_pouch" in {p["id"] for p in opts["new_product"]["packs"]}
    drafts = m.call_json("product_shoot_new_product", what="jaggery cubes", count=2)
    assert len(drafts["items"]) == 2 and drafts["jobs"]
    logos = m.call_json("product_shoot_logos", name="Hay Jagrys", what="Jaggery", designed=False)
    assert len(logos["exact"]) == 3 and "jobs" not in logos
    kit = m.call_json("product_shoot_save_brand", logo_id=logos["exact"][0]["media_id"], name="Hay Jagrys")
    kits = m.call_json("list_brand_kits")["kits"]
    assert any(k["name"] == "Hay Jagrys" and k["logo_id"] for k in kits)
    kit_id = kit.get("kit_id") or kit.get("id")
    packs = m.call_json("product_shoot_packs", kit_id=kit_id, kinds=["stand_pouch", "tuck_box"], show="pack_only",
                        what="Jaggery", weight="500 g")
    assert len(packs["items"]) == 2 and packs["jobs"]
    _drain(fast_driver)


def test_shop_tabs(client, anon, fast_driver):
    m = _m(client, anon)
    photo = _upload(m)
    _drain(fast_driver)
    model = m.call_json("product_shoot_model", count=1)
    assert model["items"]
    res = m.call("product_shoot_variants", image_id=photo["media_id"])
    assert res["isError"]
    v = m.call_json("product_shoot_variants", image_id=photo["media_id"], views=["back"], colours=["navy"])
    assert len(v["items"]) >= 2
    c = m.call_json("product_shoot_callouts", image_id=photo["media_id"],
                    notes=[{"text": "Soft leather", "x": 0.3, "y": 0.4}])
    assert c["kind"] == "image"
    mock = m.call_json("product_shoot_mockups", design_id=photo["media_id"], kinds=["box"])
    assert mock["items"]
    assert isinstance(m.call_json("product_shoot_products")["products"], list)
