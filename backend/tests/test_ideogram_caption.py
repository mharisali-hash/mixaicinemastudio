"""Ideogram 4 gets a JSON caption written for it; the user's quoted words survive whatever the LLM does."""
import json

from app import ideogram_caption as ic
from app.drivers.comfy import plan_generation
from app.llm.client import ChatResult, LLMError
from app.workflows import build, find_node


class Ctx:
    class DB:
        commits = 0

        def commit(self):
            self.commits += 1

    def __init__(self):
        self.db = self.DB()

    def progress(self, *_):
        pass


class Gen:
    def __init__(self, prompt, params):
        self.prompt, self.params = prompt, params


def llm_says(monkeypatch, cap: dict | Exception):
    def fake(role, msgs, **kw):
        if isinstance(cap, Exception):
            raise cap
        assert kw["schema"] is ic.Caption and "Aspect ratio: 2:3" in msgs[1]["content"]
        return ChatResult(content="", thinking="", model="x", data=ic.Caption.model_validate(cap))
    monkeypatch.setattr(ic, "chat_sync", fake)


def test_quoted_words_win_over_a_paraphrase(monkeypatch):
    llm_says(monkeypatch, {
        "high_level_description": "A coffee shop poster with a latte.",
        "style_description": {"medium": "graphic_design", "color_palette": ["#F3E9DC"]},
        "background": "Cream backdrop over an oak table.",
        "elements": [
            {"type": "text", "bbox": [60, 80, 200, 920], "text": "Fresh Coffee!", "desc": "Bold headline."},
            {"type": "obj", "bbox": [380, 220, 900, 780], "desc": "A white cup of latte on a saucer."},
            {"type": "obj", "bbox": [900, 0, 100, 50], "desc": "A spoon."},  # upside-down box: dropped
        ]})
    cap, by_llm = ic.write('A poster that says "FRESH COFFEE" and "Öppet 08–22"', 832, 1248)
    data = json.loads(cap)
    assert by_llm and "aspect_ratio" not in data  # not a caption key: the size comes from the latent
    texts = [e["text"] for e in data["compositional_deconstruction"]["elements"] if e["type"] == "text"]
    assert texts == ["FRESH COFFEE", "Öppet 08–22"]  # the paraphrased headline is replaced, accents kept
    spoon = data["compositional_deconstruction"]["elements"][-3]
    assert "bbox" not in spoon
    assert "Öppet" in cap  # not \u-escaped


def test_no_llm_still_sends_a_caption(monkeypatch):
    llm_says(monkeypatch, LLMError("down"))
    cap, by_llm = ic.write('a sign "OPEN"', 832, 1248)
    data = json.loads(cap)
    assert not by_llm and data["high_level_description"] == "a sign 'OPEN'"
    assert data["compositional_deconstruction"]["elements"][-1]["text"] == "OPEN"
    assert ic.is_caption(cap)


def test_job_only_touches_ideogram_and_never_twice(monkeypatch):
    llm_says(monkeypatch, LLMError("down"))
    other = Gen("a fox", {"model": "zimage_turbo"})
    ic.run_in_job(Ctx(), other)
    assert "ideogram_caption" not in other.params
    pasted = Gen('{"high_level_description": "a fox"}', {"model": "ideogram4"})
    ic.run_in_job(Ctx(), pasted)
    assert "ideogram_caption" not in pasted.params
    gen = Gen("a fox", {"model": "ideogram4", "width": 832, "height": 1248})
    ic.run_in_job(Ctx(), gen)
    assert gen.prompt == "a fox" and gen.params["ideogram_caption_by"] == "fallback"
    first = gen.params["ideogram_caption"]
    ic.run_in_job(Ctx(), gen)
    assert gen.params["ideogram_caption"] == first


def test_driver_renders_the_caption_not_the_prose(tmp_path):
    cap = ic.fallback("a fox", "1:1")
    p = plan_generation("image", "a fox", {"model": "ideogram4", "ideogram_caption": cap}, 1, None)
    g, _ = build(p.template, p.inputs)
    assert g[find_node(g, "Positive")]["inputs"]["text"] == cap


def test_the_sideways_subject_logo_is_repaired(monkeypatch):
    # the caption gemma wrote for the Ouroboros logo on 22 Oct: a tall thin text box printed the name on end,
    # and "Text logo for the subject." put the word "Subject" on the logo
    llm_says(monkeypatch, {
        "high_level_description": "An ouroboros serpent forms a grand spiral staircase.",
        "style_description": {"medium": "Graphic Design"},
        "background": "Midnight charcoal backdrop",
        "elements": [
            {"type": "obj", "bbox": [200, 100, 800, 900], "desc": "Ouroboros serpent coiled in a spiral."},
            {"type": "text", "bbox": [300, 100, 700, 200], "text": "Ouroboros Architectonica",
             "desc": "Text logo for the subject."}]})
    prompt = ('Visionary logo for "Ouroboros Architectonica", architectural white and blueprint cyan, '
              'precise neoclassical serif typography, centred composition')
    data = json.loads(ic.write(prompt, 832, 1248)[0])
    assert data["style_description"]["medium"] == "graphic_design"
    text = data["compositional_deconstruction"]["elements"][1]
    y1, x1, y2, x2 = text["bbox"]  # the tall box is gone; the name sits in a wide band under the emblem
    assert x2 - x1 > (y2 - y1) * 3
    assert "subject" not in text["desc"].lower()
    assert "precise neoclassical serif typography" in text["desc"]
    assert "blueprint cyan" not in text["desc"]  # only the lettering clauses travel


def test_a_wide_text_box_is_kept():
    assert ic._text_box([70, 100, 230, 900], "Daily Bread", "2:3") == [70, 100, 230, 900]
    assert ic._text_box([300, 100, 700, 200], "Daily Bread", "1:1") is None


def test_unplaced_name_gets_a_band_under_the_emblem(monkeypatch):
    # the second Ouroboros try: emblem across the whole canvas, the name with no box, printed tiny in the middle
    llm_says(monkeypatch, {
        "high_level_description": "A logo of an ouroboros staircase.",
        "background": "A solid midnight charcoal backdrop.",
        "elements": [{"type": "obj", "bbox": [100, 100, 900, 900], "desc": "An ouroboros serpent staircase."},
                     {"type": "text", "text": "Ouroboros Architectonica", "desc": "Neoclassical serif capitals."}]})
    data = json.loads(ic.write('Logo for "Ouroboros Architectonica", serif typography', 832, 1248)[0])
    emblem, name = data["compositional_deconstruction"]["elements"]
    assert name["bbox"][0] >= 560 and name["bbox"][2] <= 1000
    assert emblem["bbox"][2] < name["bbox"][0]
    w, h = emblem["bbox"][3] - emblem["bbox"][1], emblem["bbox"][2] - emblem["bbox"][0]
    assert abs(w - h) <= 2  # still square


def test_no_pictures_placed_leaves_the_words_free(monkeypatch):
    llm_says(monkeypatch, LLMError("down"))
    data = json.loads(ic.write('a sign "OPEN"', 832, 1248)[0])
    assert "bbox" not in data["compositional_deconstruction"]["elements"][0]


ANNOUNCEMENT = ('golden Islamic archway, elegant calligraphy above arch "Alhamdulillah A Grandson Is Born", '
                'ornate pillars left reads "Mr and Mrs Saadat Ali" right reads "Proud Grandparents", '
                'flowing ribbon beneath "Son of Adeel and Fatima 3rd October 2026", precise serif typography')


def test_each_line_carries_its_own_place_and_only_shared_type_words():
    assert ic._type_hint(ANNOUNCEMENT) == "precise serif typography"
    where = ic._placements(ANNOUNCEMENT)
    assert where["Mr and Mrs Saadat Ali"] == "ornate pillars left"
    assert where["Proud Grandparents"] == "ornate pillars right"
    assert where["Son of Adeel and Fatima 3rd October 2026"] == "flowing ribbon beneath"


def test_the_picked_aspect_beats_the_pixel_ratio(monkeypatch):
    llm_says(monkeypatch, LLMError("down"))
    data = json.loads(ic.write(ANNOUNCEMENT, 832, 1280, aspect_ratio="2:3")[0])
    texts = {e["text"]: e["desc"] for e in data["compositional_deconstruction"]["elements"] if e["type"] == "text"}
    assert "ribbon beneath" in texts["Son of Adeel and Fatima 3rd October 2026"]
    assert "above arch" not in texts["Proud Grandparents"]


def test_a_word_drawn_as_an_object_is_not_drawn_twice(monkeypatch):
    llm_says(monkeypatch, {
        "high_level_description": "Gold calligraphy of the word on emerald.",
        "background": "A deep emerald wall with faint geometric patterns.",
        "elements": [{"type": "obj", "bbox": [300, 200, 700, 800],
                      "desc": 'The Arabic word "صبر" in flowing gold Thuluth calligraphy, centred.'},
                     {"type": "text", "text": "صبر", "desc": "Flowing gold Thuluth calligraphy, centred."}]})
    data = json.loads(ic.write('Arabic calligraphy of the word "صبر" in gold Thuluth script', 832, 1248)[0])
    els = data["compositional_deconstruction"]["elements"]
    assert [e["type"] for e in els] == ["obj", "text"]  # the stand-in frame, not the word as a picture
    assert "صبر" not in els[0]["desc"]
    assert els[1]["bbox"] == [180, 60, 820, 940]  # the word is the picture: big and centred, not a bottom band


def test_no_marker_words_reach_the_picture(monkeypatch):
    # "THIS LINE" was printed on the announcement: descs carry plain lowercase location words only
    llm_says(monkeypatch, LLMError("down"))
    cap = ic.write(ANNOUNCEMENT, 832, 1280, aspect_ratio="2:3")[0]
    assert "THIS LINE" not in cap and "another line" not in cap
    assert ic._placements(ANNOUNCEMENT)["Alhamdulillah A Grandson Is Born"] == "elegant calligraphy above arch"
    assert ic._placements('a sign titled “Chai & Chill”')["Chai & Chill"] == "a sign"


def test_a_words_only_caption_gets_a_picture_element(monkeypatch):
    llm_says(monkeypatch, {
        "high_level_description": "A Swiss typographic poster.",
        "style_description": {"aesthetics": "Swiss style, paper collage"},
        "background": "A cream paper sheet.",
        "elements": [{"type": "text", "text": "STAY CURIOUS", "desc": "Giant condensed sans-serif capitals."}]})
    els = json.loads(ic.write('Swiss poster with the words "STAY CURIOUS"', 832, 1248)[0])[
        "compositional_deconstruction"]["elements"]
    assert els[0]["type"] == "obj" and "paper collage" in els[0]["desc"]
    assert "STAY CURIOUS" not in els[0]["desc"]
    assert els[1]["text"] == "STAY CURIOUS"


def test_stray_quoted_words_are_cut_from_picture_descs(monkeypatch):
    llm_says(monkeypatch, {
        "high_level_description": 'A honey jar label "Wild Nordic Honey" with a "BIO" seal.',
        "background": 'Cream paper with a small "EST 1998" stamp.',
        "elements": [{"type": "obj", "desc": 'A gold bee above a round seal reading "BIO".'},
                     {"type": "text", "text": "Wild Nordic Honey", "desc": "Elegant black serif capitals, centred."}]})
    cap = ic.write('honey jar label reading "Wild Nordic Honey"', 832, 1248)[0]
    assert "BIO" not in cap and "EST 1998" not in cap
    assert "'Wild Nordic Honey'" in json.loads(cap)["high_level_description"]


def test_problems_counts_strays_and_misspellings():
    p = ic.problems(["The Moon Who Couldn't Sleep"], ["The Moon Who Coulen't Sleep", "THIS LINE."])
    assert p["extra"] == ["coulen", "line", "this"] and p["missing"] == ["couldn"]
    assert ic.problems(["Chai & Chill"], ["Chai & Chill"])["count"] == 0
    assert not ic._readable(["صبر"]) and ic._readable(["Öppet 08–22"])


class Seeded(Gen):
    seed = 5


def _look(monkeypatch, tmp_path, verdicts, redraw=None):
    verdicts = list(verdicts)
    monkeypatch.setattr(ic, "check", lambda path, caption, tick=None, blank=False: verdicts.pop(0))
    first = tmp_path / "out.png"
    first.write_bytes(b"first")
    gen = Seeded("x", {"ideogram_caption": ic.fallback('a sign "OPEN"', "1:1")})
    calls = []

    def render(seed, path):
        calls.append(seed)
        if redraw:
            raise redraw
        path.write_bytes(b"second")
        return "result-2"

    out = ic.second_look(Ctx(), gen, render, first, "result-1")
    return out, gen, first.read_bytes(), calls


def test_clean_lettering_is_kept_without_a_redraw(monkeypatch, tmp_path):
    out, gen, data, calls = _look(monkeypatch, tmp_path, [{"count": 0}])
    assert (out, data, calls) == ("result-1", b"first", [])


def test_a_better_redraw_replaces_the_first(monkeypatch, tmp_path):
    out, gen, data, calls = _look(monkeypatch, tmp_path, [{"count": 3}, {"count": 0}])
    assert (out, data, gen.seed) == ("result-2", b"second", calls[0])
    assert gen.params["text_check"]["kept"] == "second"
    assert not (tmp_path / "out_retry.png").exists()


def test_a_redraw_no_better_or_broken_keeps_the_first(monkeypatch, tmp_path):
    out, gen, data, _ = _look(monkeypatch, tmp_path, [{"count": 2}, {"count": 2}])
    assert (out, data, gen.seed) == ("result-1", b"first", 5)
    out, gen, data, _ = _look(monkeypatch, tmp_path, [{"count": 2}], redraw=RuntimeError("OOM"))
    assert (out, data) == ("result-1", b"first") and gen.params["text_check"]["kept"] == "first"


def test_a_lone_headline_fills_the_poster(monkeypatch):
    # the third STAY CURIOUS: a thin strip of letters across an empty page, "giant" never reached the text
    llm_says(monkeypatch, {
        "high_level_description": "A Swiss typographic poster.",
        "style_description": {"aesthetics": "Swiss style, minimalist."},
        "background": "A plain, textured cream backdrop.",
        "elements": [{"type": "text", "text": "STAY CURIOUS", "desc": "Overlapping condensed sans-serif capitals."}]})
    prompt = 'Bold Swiss-style typographic poster with the words “STAY CURIOUS” in giant, overlapping letters'
    frame, text = json.loads(ic.write(prompt, 832, 1248)[0])["compositional_deconstruction"]["elements"]
    assert text["bbox"] == [180, 60, 820, 940]
    assert "in giant" in text["desc"]
    assert ".." not in frame["desc"] and "cream backdrop" not in frame["desc"]


def test_every_line_names_its_alphabet():
    assert ic._script("Alhamdulillah A Grandson Is Born") == "Latin letters"
    assert ic._script("صبر") == "Arabic script"
    assert ic._script("Öppet alla dagar") == "Latin letters"
    cap = json.loads(ic.fallback('elegant calligraphy above arch "Alhamdulillah A Grandson Is Born"', "2:3"))
    text = cap["compositional_deconstruction"]["elements"][-1]
    assert text["desc"].endswith("Written in Latin letters.")


def test_no_filler_words_and_straight_apostrophes():
    cap = json.loads(ic.fallback('a book cover titled “The Moon Who Couldn’t Sleep”', "2:3"))
    text = cap["compositional_deconstruction"]["elements"][-1]
    assert text["text"] == "The Moon Who Couldn't Sleep"
    assert " as " not in f" {text['desc']} "


def test_caption_follows_the_official_schema(monkeypatch):
    llm_says(monkeypatch, {
        "high_level_description": 'A sign that says "OPEN".',
        "style_description": {"color_palette": ["#ff8c00", "orange", "#14213d"], "medium": "graphic design",
                              "lighting": "flat", "aesthetics": "bold"},
        "background": "A brick wall.",
        "elements": [{"desc": "Bold red sans-serif capitals.", "text": "OPEN", "bbox": [100, 100, 300, 900],
                      "type": "text"}]})
    data = json.loads(ic.write('a sign "OPEN"', 832, 1248)[0])
    assert list(data) == ["high_level_description", "style_description", "compositional_deconstruction"]
    assert list(data["style_description"]) == ["aesthetics", "lighting", "medium", "color_palette"]
    assert data["style_description"]["color_palette"] == ["#FF8C00", "#14213D"]
    text = data["compositional_deconstruction"]["elements"][-1]
    assert list(text) == ["type", "bbox", "text", "desc"]
    assert data["high_level_description"] == "A sign that says 'OPEN'."


def test_marks_are_not_mistakes_but_other_scripts_are(monkeypatch, tmp_path):
    assert ic.problems(["Alhamdulillah A Grandson Is Born"], ["Alḥamdulillāh A Grandson Is Born"])["count"] == 0
    cap = ic.fallback('arch "A Grandson Is Born"', "2:3")
    monkeypatch.setattr(ic, "read_text", lambda path, tick=None: ic.SeenText(lines=["A Grandson Is Born"],
                                                                               other_script=True))
    out = ic.check(tmp_path / "x.png", cap)
    assert out["count"] == 3 and out["other_script"]


def test_a_dropped_line_scores_worse_than_a_garbled_one():
    want = ["Mr and Mrs Saadat Ali", "Proud Grandparents"]
    garbled = ic.problems(want, ["Mr ark ms Saadat Ali", "Drous Grandparents"])["count"]
    dropped = ic.problems(want, [])["count"]
    assert dropped > garbled


def test_a_line_painted_twice_counts():
    p = ic.problems(["Life Happens, Coffee Helps"], ["Life Happens, Coffee Helps", "Life Happens, Coffee Helps"])
    assert p["count"] >= 1 and "coffee" in p["repeated"]
    assert ic.problems(["Life Happens, Coffee Helps"], ["Life Happens, Coffee Helps"])["count"] == 0


def test_big_caption_model_is_unloaded_straight_after(monkeypatch):
    seen = {}

    def fake(role, msgs, **kw):
        seen.update(kw)
        return ChatResult(content="", thinking="", model="x", data=ic.Caption(high_level_description="A sign."))
    monkeypatch.setattr(ic, "chat_sync", fake)
    monkeypatch.setattr(ic, "_caption_model", lambda: "gemma4:26b")
    ic.write('a sign "OPEN"', 832, 1248)
    assert seen["model"] == "gemma4:26b" and seen["keep_alive"] == "0s"


def test_exact_summary_loses_its_lettering_words():
    cap = json.dumps({"high_level_description": "A golden archway with celebratory calligraphy for a birth "
                                                "announcement, titled 'One'.",
                      "compositional_deconstruction": {"background": "Hall.", "elements": [
                          {"type": "text", "text": "One", "desc": "Serif."}, {"type": "text", "text": "Two",
                                                                              "desc": "Serif."},
                          {"type": "text", "text": "Three", "desc": "Serif."}]}})
    hld = json.loads(ic.blank_out(cap, '"One" "Two" "Three"')[0])["high_level_description"]
    assert "calligraphy" not in hld and "One" not in hld and "golden archway" in hld


def test_my_prompt_exactly_skips_the_caption_writer(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the writer was asked")
    monkeypatch.setattr(ic, "chat_sync", boom)
    gen = Gen("a fox at dawn", {"model": "ideogram4", "width": 1024, "height": 1024,
                                "magic_prompt": {"mode": "off", "status": "off", "asked": True}})
    ic.run_in_job(Ctx(), gen)
    assert gen.params["ideogram_caption_by"] == "as_written"
    assert json.loads(gen.params["ideogram_caption"])["high_level_description"] == "a fox at dawn"
