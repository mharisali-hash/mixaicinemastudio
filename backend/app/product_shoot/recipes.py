"""Product Shoot recipes (M25): scene cards, shot types, motions, wear categories and sizes.

Plain data, so the page, the API and MCP all read the same lists. Scene prompts describe the setting only; the
product's own words come from the user (or nothing: the edit model sees the product).
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Scene:
    id: str
    label: str
    group: str
    prompt: str
    shot: str = "studio"  # the shot type it looks best with
    gloss: bool = False   # a shiny surface: the packshot draws a reflection


GROUPS = [
    ("clothing", "Clothing"), ("beauty", "Beauty"), ("food", "Food & drink"), ("jewellery", "Jewellery"),
    ("home", "Home"), ("seasonal", "Seasonal"),
]

SCENES: dict[str, Scene] = {s.id: s for s in (
    # clothing (folded, hung or laid out; worn shots are the On a model tab)
    Scene("linen-flatlay", "Linen flat lay", "clothing",
          "laid flat on natural beige linen, a few dried leaves at the edge, soft daylight from above", "flat_lay"),
    Scene("wooden-hanger", "Boutique rail", "clothing",
          "hung on a wooden hanger on a brass rail in a bright boutique with a blurred shelf behind"),
    Scene("concrete-studio", "Concrete studio", "clothing",
          "on a smooth light-grey concrete floor against a warm grey wall, soft studio light"),
    Scene("lawn-garden", "Garden lawn", "clothing",
          "laid on a low wooden bench in a green garden, soft afternoon sun, shallow depth of field", "lifestyle"),
    Scene("pastel-paper", "Pastel paper", "clothing",
          "on seamless pastel pink paper with a soft shadow, even studio light"),
    # beauty
    Scene("marble", "White marble", "beauty",
          "standing on polished white marble with soft grey veins, bright soft window light", gloss=True),
    Scene("silk", "Beige silk", "beauty",
          "resting on draped beige silk with gentle folds, soft warm light"),
    Scene("water-splash", "Water splash", "beauty",
          "standing in shallow clear water with a fresh splash and droplets around it, light blue background"),
    Scene("stone-plinth", "Stone plinth", "beauty",
          "on a round beige stone plinth, a dried palm leaf casting a soft shadow, sand-coloured backdrop"),
    Scene("bathroom-shelf", "Bathroom shelf", "beauty",
          "on a clean white bathroom shelf with a folded towel and a small plant, morning light", "lifestyle"),
    Scene("petals", "Rose petals", "beauty",
          "surrounded by scattered pink rose petals on a soft blush surface, diffused light"),
    # food & drink
    Scene("wood-table", "Wooden table", "food",
          "on a rustic wooden table with a linen napkin, warm side light, shallow depth of field", "lifestyle"),
    Scene("kitchen-counter", "Kitchen counter", "food",
          "on a light kitchen counter with fresh herbs and a chopping board blurred behind, daylight", "lifestyle"),
    Scene("ice", "On ice", "food",
          "on crushed ice with cold condensation droplets, cool blue light, dark background", gloss=True),
    Scene("picnic", "Picnic", "food",
          "on a checked picnic blanket in a sunny park, fruit beside it, soft bokeh", "lifestyle"),
    Scene("dark-moody", "Dark and moody", "food",
          "on dark slate with a single warm light from the side, deep shadows, spices scattered"),
    # jewellery
    Scene("velvet", "Black velvet", "jewellery",
          "on black velvet with a single soft spotlight, tiny sparkles", "close_up"),
    Scene("jewel-box", "Jewellery box", "jewellery",
          "resting on the cream satin of an open jewellery box, soft warm light", "close_up"),
    Scene("mirror", "Mirror glass", "jewellery",
          "on a mirror surface with a soft reflection, champagne-coloured background", "close_up", gloss=True),
    Scene("shell-sand", "Sand and shells", "jewellery",
          "on fine pale sand with small shells, soft sunlight", "close_up"),
    # home
    Scene("living-window", "Living room window", "home",
          "in a calm living room beside a large window, soft daylight, neutral furniture blurred", "lifestyle"),
    Scene("bedside", "Bedside table", "home",
          "on a wooden bedside table with a lamp glowing, cosy evening light", "lifestyle"),
    Scene("shelf-plants", "Shelf with plants", "home",
          "on an open oak shelf with small green plants and books, daylight", "lifestyle"),
    Scene("plain-white", "Seamless white", "home",
          "on a seamless pure white studio sweep, soft even light, a gentle contact shadow"),
    # seasonal (Pakistan first)
    Scene("eid-lights", "Eid lights", "seasonal",
          "on a table with warm fairy lights, a small brass lantern and a crescent moon decoration, festive evening"),
    Scene("ramadan-dates", "Ramadan iftar", "seasonal",
          "on an iftar table with dates in a brass bowl, a lantern glowing, warm evening light", "lifestyle"),
    Scene("wedding-marigold", "Wedding marigolds", "seasonal",
          "surrounded by marigold garlands and red and gold fabric, festive wedding colours"),
    Scene("independence-green", "14 August green", "seasonal",
          "on a green and white backdrop with small crescent and star bunting, bright cheerful light"),
    Scene("winter-snow", "Winter", "seasonal",
          "on soft white snow with pine twigs and a warm wool scarf, cool winter light"),
    Scene("sale-burst", "Big sale", "seasonal",
          "on a bold red and yellow podium with confetti, bright shop-window light"),
)}

SHOTS = {
    "studio": ("Studio", "a clean studio product photo, centred"),
    "lifestyle": ("Lifestyle", "a natural lifestyle photo in a real setting"),
    "in_use": ("In use", "a photo of the product being used, a hand holding it naturally"),
    "flat_lay": ("Flat lay", "a top-down flat lay photo"),
    "close_up": ("Close-up", "a close-up detail photo, macro lens, sharp texture"),
    "hero": ("Hero banner", "a wide hero banner photo with space on one side for text"),
}

BACKDROPS = {"white": "#ffffff", "cream": "#f3ead8", "sage": "#c9d5bf", "blush": "#efd3cf", "sky": "#cfe0ee",
             "sand": "#dcc7a5", "charcoal": "#2f3133", "black": "#111111"}

# phase 2: drawn by us on packshots, asked for in words in AI scenes
SHADOWS = {
    "soft": ("Soft", "a soft natural contact shadow under it"),
    "hard": ("Hard", "a crisp hard shadow from one strong light"),
    "floating": ("Floating", "floating slightly above the surface with a soft shadow below"),
    "reflection": ("Reflection", "standing on a glossy surface with a clear mirror reflection below"),
    "none": ("None", "no visible shadow"),
}

ASPECTS = ("1:1", "4:5", "3:4", "9:16", "16:9")

# phase 2: one click per marketplace; white = a pure-white packshot the marketplace asks for on the main picture
MARKETPLACES = {
    "daraz": {"label": "Daraz", "aspect": "1:1", "px": [1000, 1000], "white": True},
    "amazon": {"label": "Amazon main", "aspect": "1:1", "px": [2000, 2000], "white": True},
    "shopify": {"label": "Shopify", "aspect": "1:1", "px": [2048, 2048], "white": False},
    "instagram": {"label": "Instagram post", "aspect": "4:5", "px": [1080, 1350], "white": False},
    "story": {"label": "Story / Reel", "aspect": "9:16", "px": [1080, 1920], "white": False},
    "whatsapp": {"label": "WhatsApp catalogue", "aspect": "1:1", "px": [800, 800], "white": False},
    "facebook": {"label": "Facebook ad", "aspect": "16:9", "px": [1200, 675], "white": False},
}

# ---------------------------------------------------------------- videos

KEEP_PRODUCT = ("The product stays still, perfectly sharp and unchanged: same shape, same label, same text. "
                "Only the camera and the surroundings move.")

CAMERA_MOVES = {
    "push_in": ("Push in", "slow smooth camera push in towards the product"),
    "pull_out": ("Pull out", "slow camera pull back revealing the setting"),
    "orbit": ("Orbit", "the camera slowly orbits half way around the product"),
    "pan_label": ("Pan the label", "a slow sideways pan across the front of the product"),
    "rise": ("Rise", "the camera rises slowly from low to eye level"),
    "parallax": ("Parallax", "gentle parallax, foreground and background drift at different speeds"),
    "handheld": ("Handheld", "a subtle handheld camera with slight natural sway"),
    "light_sweep": ("Light sweep", "the camera holds still while a soft light sweeps across the product"),
}

SCENE_MOTIONS = {
    "steam": ("Steam", "soft steam rises and curls"),
    "ripples": ("Ripples", "the water ripples and small droplets splash"),
    "petals": ("Petals", "petals drift down slowly"),
    "mist": ("Mist", "light mist drifts across the floor"),
    "light_rays": ("Light rays", "sunbeams and floating dust sparkle in the light"),
    "breeze": ("Breeze", "a gentle breeze moves the fabric and leaves"),
    "rain": ("Rain on glass", "raindrops run down the glass behind"),
    "snow": ("Snow", "soft snowflakes fall"),
    "sparkle": ("Sparkle", "tiny sparkles glint and twinkle"),
}

VIDEO_LENGTHS = (5, 8, 10)
VIDEO_ASPECTS = ("9:16", "1:1", "16:9")

# ---------------------------------------------------------------- on a model


@dataclass(frozen=True)
class Wear:
    id: str
    label: str
    words: str          # how it's worn, written into the instruction
    framing: str        # full | half | feet | close
    extra_close: str | None = None  # a second, close take for small items
    keeps: tuple[str, ...] = field(default_factory=tuple)  # what else of the outfit stays


WEAR: dict[str, Wear] = {w.id: w for w in (
    Wear("top", "Top / shirt", "worn as their top, replacing the top they have on", "full", keeps=("trousers", "shoes")),
    Wear("kameez", "Kameez / kurta", "worn as a long kameez over their trousers, at its full length", "full",
         keeps=("trousers", "shoes")),
    Wear("dress", "Dress", "worn as a dress, replacing their top and trousers, at its full length", "full",
         keeps=("shoes",)),
    Wear("trousers", "Trousers / skirt", "worn as their trousers or skirt, replacing the ones they have on", "full",
         keeps=("top", "shoes")),
    Wear("abaya", "Abaya / hijab", "worn over their clothes as shown, covering as in the product photo", "full"),
    Wear("jacket", "Jacket / coat", "worn as an outer layer over their clothes", "full", keeps=("trousers", "shoes")),
    Wear("shoes", "Shoes", "on their feet, replacing their shoes", "full", extra_close="feet"),
    Wear("bag", "Bag", "held naturally or on the shoulder", "full", extra_close="half"),
    Wear("necklace", "Necklace", "around their neck, at a natural real-life size", "close"),
    Wear("earrings", "Earrings", "on their ears, at a natural real-life size", "close"),
    Wear("watch", "Watch / bracelet", "on their wrist, at a natural real-life size", "half", extra_close="close"),
    Wear("glasses", "Glasses / cap", "worn on their face or head", "close"),
)}

FRAMING = {
    "full": "Full-length photo, head to toe in frame.",
    "half": "Waist-up photo.",
    "close": "A close-up photo of the head, neck and shoulders, the item in sharp focus.",
    "feet": "A close-up photo of the lower legs and feet, the shoes in sharp focus.",
}

# a made-up model: picker values written into the person prompt. Adults only, modestly dressed
MODEL_PICKER = {
    "gender": {"woman": "woman", "man": "man"},
    "age": {"20s": "in their twenties", "30s": "in their thirties", "40s": "in their forties",
            "50s": "in their fifties", "60s": "in their sixties"},
    "look": {"south_asian": "South Asian", "middle_eastern": "Middle Eastern", "east_asian": "East Asian",
             "african": "Black African", "european": "European", "latin": "Latin American"},
    "body": {"slim": "slim build", "average": "average build", "curvy": "curvy build", "plus": "plus-size build",
             "athletic": "athletic build"},
    "hair": {"long_dark": "long dark hair", "short_dark": "short dark hair", "wavy_brown": "wavy brown hair",
             "blonde": "shoulder-length blonde hair", "grey": "short grey hair", "hijab": "wearing a plain hijab",
             "curly": "curly hair"},
    "pose": {"standing": "standing straight facing the camera, arms relaxed",
             "angle": "standing at a slight three-quarter angle",
             "walking": "mid-step walking towards the camera",
             "hand_hip": "standing with one hand on the hip"},
}

VIEWS = {"front": "from the front", "side": "from the side, in profile", "back": "from behind",
         "three_quarter": "from a three-quarter angle"}

# never offered, and refused in free text when a real uploaded person is in the picture
NOT_ON_REAL_PEOPLE = ("lingerie", "bra", "underwear", "panties", "bikini", "swimsuit", "swimwear", "see-through",
                      "sheer", "transparent", "nude", "naked", "topless", "thong", "negligee")


def options() -> dict:
    return {
        "groups": [{"id": g, "label": label} for g, label in GROUPS],
        "scenes": [{"id": s.id, "label": s.label, "group": s.group, "shot": s.shot} for s in SCENES.values()],
        "shots": [{"id": k, "label": v[0]} for k, v in SHOTS.items()],
        "backdrops": [{"id": k, "hex": v} for k, v in BACKDROPS.items()],
        "shadows": [{"id": k, "label": v[0]} for k, v in SHADOWS.items()],
        "aspects": list(ASPECTS),
        "marketplaces": [{"id": k, **v} for k, v in MARKETPLACES.items()],
        "camera_moves": [{"id": k, "label": v[0]} for k, v in CAMERA_MOVES.items()],
        "scene_motions": [{"id": k, "label": v[0]} for k, v in SCENE_MOTIONS.items()],
        "video_lengths": list(VIDEO_LENGTHS),
        "video_aspects": list(VIDEO_ASPECTS),
        "wear": [{"id": w.id, "label": w.label, "framing": w.framing, "extra_close": w.extra_close}
                 for w in WEAR.values()],
        "model_picker": {k: list(v) for k, v in MODEL_PICKER.items()},
        "views": [{"id": k, "label": k.replace("_", " ").capitalize()} for k in VIEWS],
    }
