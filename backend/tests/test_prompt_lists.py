"""A prompt with lists, used as written: fixed words kept, one item of each list per picture."""
from app import prompt_lists as pl

SHOOT = """IDENTITY LOCK (highest priority): A woman in her late twenties, oval face, long dark wavy hair.
FRAMING: Medium shot from the waist up, 85mm lens. This framing is fixed across all 100 images.
SCENE RULE: Select exactly ONE single setting from the list below. Use ONLY that one setting. Do not combine, blend, or reference any other setting.
Scenes:
- on a quiet beach at golden hour
- in a sunlit cafe by a large window

- on a rainy city street at night
Poses:
1. standing with one hand in her hair
2. sitting with her chin on her hand
"""


def test_fixed_words_stay_and_the_rules_go():
    got = pl.expand(SHOOT, 3)
    assert got[0] == ("A woman in her late twenties, oval face, long dark wavy hair. Medium shot from the waist up, "
                      "85mm lens. On a quiet beach at golden hour. Standing with one hand in her hair")
    for p in got:
        low = p.lower()
        assert "select" not in low and "list" not in low and "identity lock" not in low and "fixed across" not in low
        assert sum(s in low for s in ("beach", "cafe", "rainy")) == 1


def test_every_scene_meets_every_pose_before_any_pair_repeats():
    got = pl.expand(SHOOT, 6)
    pairs = {(next(s for s in ("beach", "cafe", "rainy") if s in p), "standing" in p.lower()) for p in got}
    assert len(pairs) == 6


def test_wildcards_swap_in_place():
    assert pl.expand("a cat {sleeping|jumping} on a {red|blue} sofa", 4) == [
        "a cat sleeping on a red sofa", "a cat jumping on a blue sofa",
        "a cat sleeping on a blue sofa", "a cat jumping on a red sofa"]


def test_plain_heading_lists_and_plain_prompts():
    got = pl.expand("A red bicycle.\nSettings:\nleaning on a brick wall\nin a field of tulips", 2)
    assert got == ["A red bicycle. Leaning on a brick wall", "A red bicycle. In a field of tulips"]
    # no lists: nothing to pick, the words are used as they are
    assert pl.expand("a plain prompt\nsecond line", 3) is None
    # a heading that isn't about choices keeps its lines as words
    assert pl.expand("Look:\nwarm light\nsoft focus", 2) is None
    # a label on its own line goes; capitals inside a sentence stay
    assert pl.expand("IDENTITY LOCK\nA man, 40, in a NASA jacket.\nShots:\n- close-up\n- wide", 1) == [
        "A man, 40, in a NASA jacket. Close-up"]


BULLETED = """• IDENTITY LOCK (highest priority): A woman in her late twenties, oval face.
• olive skin, long dark wavy hair
• FRAMING: Medium shot from the waist up, plain background, 85mm lens.
• SCENE RULE: Select exactly ONE single setting from the list below. Use ONLY that one setting. Do not combine, blend, or reference any other setting. Show only one location, one time of day, one pose per image.
on a quiet beach at golden hour
in a sunlit cafe by a large window
on a rainy city street at night
• POSES:
- standing with one hand in her hair
- sitting with her chin on her hand

Shot on film, soft grain."""


def test_labelled_bullet_blocks_stay_fixed_and_the_lists_rotate():
    got = pl.expand(BULLETED, 6)
    assert got[0] == ("A woman in her late twenties, oval face. Olive skin, long dark wavy hair. Medium shot from the "
                      "waist up, plain background, 85mm lens. On a quiet beach at golden hour. Standing with one hand "
                      "in her hair. Shot on film, soft grain.")
    assert len({p.split("lens. ")[1] for p in got}) == 6
    assert not any(w in p.lower() for p in got for w in ("select", "identity", "framing", "rule", "poses"))


def test_inline_choices_after_the_label():
    got = pl.expand("A red kite.\nBACKGROUNDS: blue sky; storm clouds; sunset", 3)
    assert got == ["A red kite. Blue sky", "A red kite. Storm clouds", "A red kite. Sunset"]
