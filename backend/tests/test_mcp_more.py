"""The later MCP tools (app.mcp_more): uploads, models, image-to-image, maps, zips and Product Shoot's tabs."""
import base64

from app import venv_runner
from tests.test_api_tokens import _mint, flags, login  # noqa: F401  (fixtures)
from tests.test_audio_edit import upload_video
from tests.test_dub import llm  # noqa: F401  (fixture)
from tests.test_library import png_bytes
from tests.test_mcp import ACCEPT, Mcp, _drain  # noqa: F401
from tests.test_remix import clicks, upload_audio
from tests.test_stories import BOOK, fake_runner, run_all
from tests.test_storyboard import _run_all
from tests.test_transcribe import talking_clip
from tests.test_video_podcast import _episode, fake_looks  # noqa: F401  (fixture)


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


# ---------------------------------------------------------------- dubbing, remix, story books

def test_dub_runs_to_the_end_and_exports(client, anon, tmp_path, fast_driver, llm):  # noqa: F811
    m = _m(client, anon)
    video = upload_video(client, talking_clip(tmp_path / "talk.mp4"))
    d = m.call_json("dub_video", video_id=video["id"], targets=["ur"])
    assert d["dub_id"] and d["job"]["job_id"]
    for _ in range(12):
        _run_all(fast_driver)
        d = m.call_json("get_dub", dub_id=d["dub_id"])
        if d["languages_done"]:
            break
        if "continue_dub" in d["next"]:
            d = m.call_json("continue_dub", dub_id=d["dub_id"])
    assert d["languages_done"] == ["ur"] and "export_dub" in d["next"]
    out = m.call_json("export_dub", dub_id=d["dub_id"], langs=["ur"], default_lang="ur")
    assert out["job"]["job_id"] and out["generation_id"]


def test_remix_recipes_and_a_version(client, anon, tmp_path, fast_driver):
    m = _m(client, anon)
    got = m.call_json("list_remix_recipes")
    assert {"lofi", "key_tempo"} <= {r["id"] for r in got["recipes"]}
    song = upload_audio(client, clicks(tmp_path / "a.wav", 100, 6.0), title="Alpha")
    assert m.call("remix_song", sources=[song["id"]])["isError"]
    out = m.call_json("remix_song", sources=[song["id"]], recipes=[{"recipe": "lofi"}])
    assert len(out["items"]) == 1 and out["jobs"]
    _drain(fast_driver)


def test_story_book_by_mcp_with_signed_files(client, anon, monkeypatch):
    m = _m(client, anon)
    monkeypatch.setattr(venv_runner, "run", fake_runner([]))
    job = m.call_json("narrate_story", story=BOOK)
    early = m.call_json("get_story_files", job_id=job["job_id"])
    assert "next" in early
    run_all()
    files = m.call_json("get_story_files", job_id=job["job_id"])["files"]
    assert {"p1.mp3", "p2.mp3", "full.mp3"} <= set(files)
    r = anon.get(files["full.mp3"].removeprefix("http://testserver"))
    assert r.status_code == 200 and len(r.content) > 1000
    assert anon.get(files["full.mp3"].removeprefix("http://testserver") + "x").status_code == 404


# ---------------------------------------------------------------- picture tools, photos, folders

def test_tools_photo_and_folders(client, anon, fast_driver):
    m = _m(client, anon)
    tools = m.call_json("list_image_tools")
    assert tools["image_tools"] and tools["photo_tools"] and "bw" in {e["id"] for e in tools["photo_effects"]}
    up = _upload(m)
    out = m.call_json("photo_effect", source_id=up["media_id"], name="bw")
    assert out["job_id"]
    early = m.call("photo_background", source_id=up["media_id"], background="colour", colour="#ffffff")
    assert early["isError"] and "cutout" in early["content"][0]["text"]
    assert m.call_json("restore_photo", source_id=up["media_id"], tool_id="cutout")["job_id"]
    _drain(fast_driver)
    out = m.call_json("photo_background", source_id=up["media_id"], background="colour", colour="#ffffff")
    assert out["job_id"]
    first = next(t["id"] for t in tools["image_tools"] if t.get("available", True))
    res = m.call("run_image_tool", source_id=up["media_id"], tool_id=first)
    assert not res["isError"] or "can't" in res["content"][0]["text"], res
    smart = m.call_json("restore_photo", source_id=up["media_id"])
    assert "next" in smart

    f = m.call_json("create_folder", name="Shoes")
    moved = m.call_json("move_to_folder", ids=[up["media_id"]], folder_id=f["id"])
    assert moved["done"] == [up["media_id"]]
    assert any(x["id"] == f["id"] and x["item_count"] == 1 for x in m.call_json("list_folders")["folders"])
    assert m.call_json("set_favourite", id=up["media_id"])["favourite"] is True
    _drain(fast_driver)


def test_podcast_video_steps_then_render(client, anon, fast_driver, fake_looks):  # noqa: F811
    m = _m(client, anon)
    ep = _episode(client, fast_driver)
    vp = m.call_json("make_podcast_video", episode_id=ep["id"], aspect="16:9")
    assert vp["ai_video_id"] and vp["job"]["job_id"]
    for _ in range(4):
        _run_all(fast_driver)
        vp = m.call_json("get_podcast_video", ai_video_id=vp["ai_video_id"])
        if vp["stage"] == "render":
            break
        vp = m.call_json("make_podcast_video", episode_id=ep["id"])
    assert vp["stage"] == "render" and vp["status"] == "idle"
    out = m.call_json("render_podcast_video", ai_video_id=vp["ai_video_id"])
    assert out["job_id"] and out["type"] == "video_podcast"
