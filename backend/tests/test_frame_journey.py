from types import SimpleNamespace

from PIL import Image

from app import frame_journey as fj
from app.llm import LLMError


class Ctx:
    def __init__(self):
        self.db = SimpleNamespace(commit=lambda: None)
        self.steps = []

    def progress(self, at, what):
        self.steps.append(what)


def gen(prompt="she walks to the window and sits down"):
    return SimpleNamespace(id="g1", prompt=prompt, params={
        "first_frame_id": "a", "last_frame_id": "b", "user_prompt": prompt, "journey": {"status": "pending"}})


def pictures(monkeypatch, answer):
    monkeypatch.setattr(fj, "_picture", lambda db, gid: Image.new("RGB", (64, 64)))
    monkeypatch.setattr(fj, "vision_model", lambda: "qwen-vl")
    seen = {}

    def chat(role, msgs, **kw):
        seen["images"] = len(msgs[-1]["images"])
        seen["text"] = msgs[-1]["content"]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(data=fj.Journey(**answer))

    monkeypatch.setattr(fj, "chat_sync", chat)
    return seen


def test_the_prompt_is_tied_to_the_start_pictures_person(monkeypatch):
    seen = pictures(monkeypatch, {"subject": "a woman in her 30s, long black hair, red saree with gold border.",
                                  "start": "standing by a door in a sunlit room",
                                  "end": "seated by the window, facing the camera, medium shot"})
    g = gen()
    fj.run_in_job(Ctx(), g)
    assert seen["images"] == 2 and "walks to the window" in seen["text"]
    assert g.prompt.startswith("One continuous shot of the same person throughout: a woman in her 30s")
    assert "she walks to the window and sits down" in g.prompt  # the person's own words, untouched
    assert g.prompt.endswith("seated by the window, facing the camera, medium shot.")  # not alone: no extra rule
    assert g.params["journey"]["status"] == "done"

    before = g.prompt
    fj.run_in_job(Ctx(), g)  # a retry doesn't stack it twice
    assert g.prompt == before


def test_no_vision_leaves_the_prompt_alone(monkeypatch):
    pictures(monkeypatch, LLMError("down"))
    g = gen()
    fj.run_in_job(Ctx(), g)
    assert g.prompt == "she walks to the window and sits down"
    assert g.params["journey"]["status"] == "skipped"

    monkeypatch.setattr(fj, "vision_model", lambda: None)
    g = gen()
    fj.run_in_job(Ctx(), g)
    assert g.prompt == "she walks to the window and sits down" and g.params["journey"]["status"] == "skipped"


def test_a_lone_person_keeps_the_shot_to_themselves(monkeypatch):
    pictures(monkeypatch, {"subject": "a woman in a teal kurta", "start": "chopping tomatoes",
                           "end": "seated at the table with tea", "alone": True})
    g = gen()
    fj.run_in_job(Ctx(), g)
    assert g.prompt.endswith("no one else enters or appears at any point.")
