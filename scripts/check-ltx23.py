#!/usr/bin/env python3
"""LTX-2.3 side-by-side trials on the GPU box, before anything in the app changes.

Run as the user that owns ComfyUI (gpu), from the app folder:

    python3 scripts/check-ltx23.py check                # read-only: nodes and files that are here
    python3 scripts/check-ltx23.py download --dry-run   # the two add-ons (3.5 GB) and what is missing
    python3 scripts/check-ltx23.py download             # needs a Hugging Face read token, see below
    python3 scripts/check-ltx23.py quality [--first a.png]   # one clip five ways, same seed; needs no download
    python3 scripts/check-ltx23.py length [--seconds 10,15,20] [--prompt "..."]   # how long one piece can be
    python3 scripts/check-ltx23.py retake [--video a.mp4] [--from 2 --to 3.5] [--prompt "..."]
    python3 scripts/check-ltx23.py people [--pics a.png,b.png] [--prompt "..."]   # same person, new scene
    python3 scripts/check-ltx23.py dub [--video a.mp4] [--lang Spanish --says "..."]

Run `quality` first: without --video / --pics the other trials use the clip it made. Clips land in
ComfyUI/output/mixai/ltx23_trial. Each trial prints wall time and peak VRAM; paste that back.
`length` stops at the first piece that fails. Give it `--url` with the video card's ComfyUI.
`--only name,name` limits quality to some variants, `--seconds` and `--seed` apply to it too.

The add-ons are gated: accept the terms on their Hugging Face pages, then `export HF_TOKEN=...` in the shell
(or log in with the hf tool). LTX-2 Community Licence. Graphs are the app's own, changed only where a trial says so.
"""
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKFLOWS = HERE.parent / "backend" / "app" / "workflows"
_spec = importlib.util.spec_from_file_location("h3_trial", HERE / "check-minimax-h3.py")
h3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(h3)
opt = h3.opt

INGREDIENTS = "ltx-2.3-22b-ic-lora-ingredients-0.9.safetensors"
DUBIT = "ltx-2.3-22b-ic-lora-dubit-0.9.safetensors"
ADDONS = [("Lightricks/LTX-2.3-22b-IC-LoRA-Ingredients", INGREDIENTS),
          ("Lightricks/LTX-2.3-22b-IC-LoRA-DubIt", DUBIT)]
FOLDER = "mixai/ltx23_trial"
FPS = 24
NODES = {"quality": ["LTXVImgToVideoInplace", "LTXVLatentUpsampler", "VHS_VideoCombine"],
         "length": ["VHS_VideoCombine"],
         "retake": ["LTXVAudioVideoMask", "VHS_LoadVideo"],
         "people": ["LTXICLoRALoaderModelOnly", "LTXAddVideoICLoRAGuide", "RepeatImageBatch"],
         "dub": ["LTXICLoRALoaderModelOnly", "LTXAddVideoICLoRAGuide", "LTXVSetAudioRefTokens"]}

SCENE = ("Realistic live-action shot. A woman in her thirties with shoulder-length dark hair and a mustard yellow "
         "jacket stands at a street food stall at dusk, facing the camera. She lifts a cup of tea, looks up, smiles "
         "and says in a warm, clear voice: \"This is the best tea in the whole city.\" Steam drifts past her face, "
         "people walk by behind her, a kettle hisses softly. The camera pushes in slowly.")
TALK = ("Realistic live-action shot. Medium two-shot at a small table in a warm tea shop in the evening. An old woman "
        "with grey hair and a green cardigan sits on the left and a young man in a grey jacket sits on the right. "
        "He says: \"I finally opened the letter.\" She leans in and asks: \"What did your father say?\" "
        "He looks at his cup and says: \"He says, come home.\" She smiles and says: \"Then why are you still here?\" "
        "He laughs softly and says: \"I wanted one last cup with you.\" Both stay seated at the table. The camera is "
        "still, natural expressions, clear voices, quiet cups and rain on the window, no music.")
RETAKE = ("Realistic live-action shot. The same woman in the mustard yellow jacket at the food stall turns her head "
          "to look at the street on her left, then turns back to the camera. Steam, soft street sounds.")
PEOPLE = ("The same woman from the reference sheet walks slowly along a quiet beach in the morning, wind moving her "
          "hair, waves behind her. She stops, turns to the camera and smiles. Medium shot, natural light, sound of waves.")
SPANISH = "Este es el mejor té de toda la ciudad."


# ---------------------------------------------------------------- graphs

def node(g: dict, title: str) -> str:
    return next(k for k, n in g.items() if n.get("_meta", {}).get("title") == title)


def bypass(g: dict, title: str, outputs: dict[int, str]) -> None:
    """Take a node out; whoever read its output n now reads what fed its input outputs[n]."""
    gone = node(g, title)
    feeds = {n: g[gone]["inputs"][name] for n, name in outputs.items()}
    del g[gone]
    for n in g.values():
        for k, v in n["inputs"].items():
            if isinstance(v, list) and v[0] == gone:
                n["inputs"][k] = feeds[v[1]]


def drop(g: dict, *titles: str) -> None:
    for t in titles:
        del g[node(g, t)]


def put(g: dict, title: str, **inputs) -> None:
    g[node(g, title)]["inputs"].update(inputs)


def app_graph(name: str, prompt: str, w: int, h: int, frames: int, seed: int, first: str | None, tag: str) -> dict:
    """ltx23_i2v or ltx23_two_stage as the app sends it: no end picture, no smooth motion."""
    g = json.loads((WORKFLOWS / name / "workflow.json").read_text(encoding="utf-8"))
    two = name == "ltx23_two_stage"
    ends = {0: "positive", 1: "negative", 2: "latent"}
    for t in ["LastGuide", "LastGuide2"] if two else ["LastGuide"]:
        bypass(g, t, ends)
    drop(g, "LastImage", "LastScale", "LastPre")
    bypass(g, "TemporalUp", {0: "samples"})
    drop(g, "TemporalLoader")
    if first:
        put(g, "FirstImage", image=first)
        put(g, "FirstScale", width=w, height=h)
    else:
        for t in ["FirstFrame", "FirstFrame2"] if two else ["FirstFrame"]:
            bypass(g, t, {0: "latent"})
        drop(g, "FirstImage", "FirstScale", "FirstPre")
    half = 2 if two else 1
    put(g, "VideoLatent", width=w // half, height=h // half, length=frames)
    put(g, "AudioLatent", frames_number=frames, frame_rate=float(FPS))
    put(g, "Conditioning", frame_rate=float(FPS))
    put(g, "Positive", text=prompt)
    put(g, "Negative", text="blurry, low quality, still frame, frozen, watermark, overlay, titles, subtitles")
    put(g, "Noise", noise_seed=seed)
    if two:
        put(g, "Noise2", noise_seed=seed)
    put(g, "Save", filename_prefix=f"{FOLDER}/{tag}", frame_rate=float(FPS))
    return g


def cfg_pp(g: dict) -> None:
    """The samplers of Lightricks' own 2.3 two-stage graph. They look at the negative prompt too, so each
    step costs about double."""
    put(g, "SamplerSelect", sampler_name="euler_ancestral_cfg_pp")
    g["131"] = {"class_type": "KSamplerSelect", "_meta": {"title": "SamplerSelect2"},
                "inputs": {"sampler_name": "euler_cfg_pp"}}
    put(g, "Sampler2", sampler=["131", 0])


def add(g: dict, key: str, cls: str, **inputs) -> str:
    g[key] = {"class_type": cls, "_meta": {"title": key}, "inputs": inputs}
    return key


def guide(g: dict, key: str, cond: str, latent: list, image: list, scale) -> str:
    return add(g, key, "LTXAddVideoICLoRAGuide", positive=[cond, 0], negative=[cond, 1],
               vae=[node(g, "Checkpoint"), 2], latent=latent, image=image, frame_idx=0, strength=1.0,
               latent_downscale_factor=scale, crop="disabled", use_tiled_encode=True, tile_size=256, tile_overlap=64)


def people_graph(prompt: str, sheet: str, strength: float, seed: int, tag: str) -> dict:
    """Ingredients: one sheet on black, repeated for every frame, as an in-context reference. 768x448 and 121
    frames is the only size it was trained at, one pass."""
    w, h, frames = 768, 448, 121
    g = app_graph("ltx23_two_stage", prompt, w * 2, h * 2, frames, seed, None, tag)
    for t in ("SpatialLoader", "Upsample", "AVLatent2", "Noise2", "Sigmas2", "Guider2", "Sampler2", "CropGuides2"):
        drop(g, t)
    lora = add(g, "ic", "LTXICLoRALoaderModelOnly", model=[node(g, "DistillLoRA"), 0], lora_name=INGREDIENTS,
               strength_model=strength)
    add(g, "sheet", "LoadImage", image=sheet)
    add(g, "sheet_size", "ImageScale", image=["sheet", 0], upscale_method="lanczos", width=w, height=h, crop="disabled")
    add(g, "sheet_clip", "RepeatImageBatch", image=["sheet_size", 0], amount=frames)
    ref = guide(g, "ref", node(g, "Conditioning"), [node(g, "VideoLatent"), 0], ["sheet_clip", 0], [lora, 1])
    put(g, "AVLatent", video_latent=[ref, 2])
    put(g, "Guider", model=[lora, 0], positive=[ref, 0], negative=[ref, 1])
    put(g, "CropGuides", positive=[ref, 0], negative=[ref, 1])
    put(g, "Decode", samples=[node(g, "CropGuides"), 2])
    put(g, "AudioDecode", samples=[node(g, "Separate"), 1])
    drop(g, "Separate2")
    return g


def dub_graph(prompt: str, video: str, w: int, h: int, frames: int, seed: int, tag: str) -> dict:
    """Dub-It, after LTX-2.3_ICLoRA_DubIt_Two_Stage: the clip is the picture reference in both passes and its own
    voice the speaker reference; the second pass keeps the first pass's sound frozen."""
    g = app_graph("ltx23_two_stage", prompt, w, h, frames, seed, None, tag)
    vae_audio = [node(g, "AudioVAE"), 0]
    lora = add(g, "ic", "LTXICLoRALoaderModelOnly", model=[node(g, "DistillLoRA"), 0], lora_name=DUBIT, strength_model=1.0)
    add(g, "clip", "VHS_LoadVideo", video=video, force_rate=FPS, custom_width=0, custom_height=0,
        frame_load_cap=frames, skip_first_frames=0, select_every_nth=1, format="None")
    for key, k in (("clip_half", 2), ("clip_full", 1)):
        add(g, key, "ImageScale", image=["clip", 0], upscale_method="area", width=w // k, height=h // k, crop="center")
    ref1 = guide(g, "ref1", node(g, "Conditioning"), [node(g, "VideoLatent"), 0], ["clip_half", 0], 1.0)
    add(g, "voice", "LTXVAudioVAEEncode", audio=["clip", 2], audio_vae=vae_audio)
    add(g, "speaker", "LTXVSetAudioRefTokens", positive=[ref1, 0], negative=[ref1, 1], audio_latent=["voice", 0])
    put(g, "AVLatent", video_latent=[ref1, 2])
    put(g, "Guider", model=[lora, 0], positive=["speaker", 0], negative=["speaker", 1])
    crop, sep = node(g, "CropGuides"), node(g, "Separate")
    put(g, "CropGuides", positive=[ref1, 0], negative=[ref1, 1])
    add(g, "new_voice", "LTXVSetAudioRefTokens", positive=[crop, 0], negative=[crop, 1], audio_latent=[sep, 1])
    ref2 = guide(g, "ref2", "new_voice", [node(g, "Upsample"), 0], ["clip_full", 0], 1.0)
    put(g, "AVLatent2", video_latent=[ref2, 2], audio_latent=["new_voice", 2])
    put(g, "Guider2", model=[lora, 0], positive=[ref2, 0], negative=[ref2, 1])
    put(g, "Sigmas2", sigmas="0.909375, 0.725, 0.421875, 0.0")
    put(g, "CropGuides2", positive=[ref2, 0], negative=[ref2, 1])
    return g


def retake_graph(prompt: str, video: str, w: int, h: int, frames: int, start: float, end: float, seed: int,
                 tag: str) -> dict:
    """The whole clip goes in as latents and only start..end is noised and drawn again, picture and sound."""
    g = app_graph("ltx23_i2v", prompt, w, h, frames, seed, None, tag)
    add(g, "clip", "VHS_LoadVideo", video=video, force_rate=FPS, custom_width=0, custom_height=0,
        frame_load_cap=frames, skip_first_frames=0, select_every_nth=1, format="None")
    add(g, "clip_size", "ImageScale", image=["clip", 0], upscale_method="lanczos", width=w, height=h, crop="center")
    add(g, "clip_latent", "VAEEncode", pixels=["clip_size", 0], vae=[node(g, "Checkpoint"), 2])
    add(g, "voice", "LTXVAudioVAEEncode", audio=["clip", 2], audio_vae=[node(g, "AudioVAE"), 0])
    add(g, "window", "LTXVAudioVideoMask", video_latent=["clip_latent", 0], audio_latent=["voice", 0],
        video_fps=float(FPS), video_start_time=start, video_end_time=end, audio_start_time=start, audio_end_time=end,
        max_length="pad", existing_mask_mode="add")
    put(g, "AVLatent", video_latent=["window", 0], audio_latent=["window", 1])
    drop(g, "VideoLatent", "AudioLatent")
    return g


def loose_ends(g: dict) -> list[str]:
    return [f"{k}.{name} -> {v[0]}" for k, n in g.items() for name, v in n["inputs"].items()
            if isinstance(v, list) and v[0] not in g]


# ---------------------------------------------------------------- running

def state_file() -> Path:
    return h3.comfy_root() / "output" / FOLDER / "trial.json"


def state() -> dict:
    f = state_file()
    return json.loads(f.read_text()) if f.is_file() else {}


def go(url: str, label: str, g: dict) -> dict:
    bad = loose_ends(g)
    if bad:
        sys.exit(f"{label}: broken graph, {bad}")
    print(f"\n=== {label}")
    res = h3.run(url, g)
    clips = [o for o in res["outputs"] if o.endswith(".mp4")]
    # VHS lists the silent file and the one with sound
    res["clip"] = str(h3.comfy_root() / "output" / next((c for c in clips if "-audio" in c), (clips or [""])[-1]).lstrip("/")) \
        if clips else None
    return res


def need(url: str, trial: str) -> None:
    info = h3.get_json(f"{url}/object_info", 120)
    missing = [n for n in NODES[trial] if n not in info]
    if missing:
        sys.exit(f"{trial} needs nodes this ComfyUI doesn't have: {', '.join(missing)}. Update ComfyUI-LTXVideo / KJNodes.")
    wanted = {"people": INGREDIENTS, "dub": DUBIT}.get(trial)
    if wanted and wanted not in h3.installed(url, "LoraLoaderModelOnly", "lora_name"):
        sys.exit(f"{wanted} isn't installed (or ComfyUI wasn't restarted since); run `download` first")


def probe(path: str) -> tuple[int, int, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    return d["streams"][0]["width"], d["streams"][0]["height"], float(d["format"]["duration"])


def source_clip(args: list[str]) -> str:
    path = opt(args, "--video") or state().get("clip")
    if not path or not Path(path).is_file():
        sys.exit("no clip: run `quality` first or give --video clip.mp4")
    return path


def frames_in(seconds: float, top: int) -> int:
    """8n+1, never past the end of the clip."""
    return min(top, max(9, (int(seconds * FPS + 0.01) - 1) // 8 * 8 + 1))


def shaped(w: int, h: int, pixels: int, step: int) -> tuple[int, int]:
    k = min(1.0, math.sqrt(pixels / (w * h)))
    return max(step, round(w * k / step) * step), max(step, round(h * k / step) * step)


def quality(url: str, args: list[str]) -> int:
    need(url, "quality")
    first, tall = opt(args, "--first"), False
    if first:
        w, h, _ = picture_size(first)
        tall = h > w
        first = h3.upload(url, first)
    prompt, seed = opt(args, "--prompt", SCENE), int(opt(args, "--seed", "4242"))
    frames = frames_in(float(opt(args, "--seconds", "5")) + 0.05, 257)

    def make(tag: str, name: str, w: int, h: int, crf: int | None = None, pp: bool = False) -> dict:
        w, h = (h, w) if tall else (w, h)
        g = app_graph(name, prompt, w, h, frames, seed, first, tag)
        if crf and first:
            put(g, "FirstPre", img_compression=crf)
        if pp:
            cfg_pp(g)
        return g

    variants = {
        "standard_now": ("Standard, as the app makes it today (832x480)", ("ltx23_i2v", 832, 480)),
        "standard_crf18": ("Standard with the start picture compressed less", ("ltx23_i2v", 832, 480, 18)),
        "hq_now": ("High quality, as the app makes it today (1280x704)", ("ltx23_two_stage", 1280, 704)),
        "hq_samplers": ("High quality with Lightricks' own samplers", ("ltx23_two_stage", 1280, 704, None, True)),
        "hq_big": ("High quality, larger (1536x896)", ("ltx23_two_stage", 1536, 896)),
    }
    if not first:
        variants.pop("standard_crf18")  # nothing to compress
    only = [x for x in (opt(args, "--only") or "").split(",") if x]
    rows, keep = [], state()
    for tag, (label, spec) in variants.items():
        if only and tag not in only:
            continue
        res = go(url, label, make(tag, *spec))
        rows.append((tag, res))
        if res["ok"] and tag.startswith("hq") and (tag == "hq_now" or not keep.get("clip")):
            keep["clip"] = res["clip"]
    if keep:
        state_file().parent.mkdir(parents=True, exist_ok=True)
        state_file().write_text(json.dumps(keep))
    print("\nSummary (times include any wait behind the app's own jobs; the first clip also loads the model)")
    for tag, res in rows:
        print(f"  {tag:<15} {'ok' if res['ok'] else 'FAILED':<7} {res['took']:6.0f} s  peak {res['peak']} MiB  {res['clip'] or ''}")
    return 0 if all(r["ok"] for _, r in rows) else 1


def ram_free() -> int:
    """MiB the system could still hand out."""
    line = next(x for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable"))
    return int(line.split()[1]) // 1024


def length(url: str, args: list[str]) -> int:
    """The same talk as one piece at each length. The app cuts at 257 frames, a limit of ours and not the model's."""
    need(url, "length")
    prompt, seed = opt(args, "--prompt", TALK), int(opt(args, "--seed", "4242"))
    rows = []
    for secs in sorted(float(x) for x in opt(args, "--seconds", "10,15,20").split(",")):
        frames = frames_in(secs + 0.05, 721)
        low, stop = [ram_free()], threading.Event()

        def watch(low=low, stop=stop):
            while not stop.wait(1):
                low[0] = min(low[0], ram_free())
        threading.Thread(target=watch, daemon=True).start()
        try:
            res = go(url, f"One piece of {(frames - 1) / FPS:g} s ({frames} frames, 832x480)",
                     app_graph("ltx23_i2v", prompt, 832, 480, frames, seed, None, f"length_{secs:g}s"))
        except OSError as e:
            # an out-of-memory kill takes ComfyUI with it
            print(f"ComfyUI stopped answering: {e}")
            res = {"ok": False, "took": 0.0, "peak": [], "clip": None}
        stop.set()
        rows.append((secs, res, low[0]))
        if not res["ok"]:
            break
        time.sleep(2)
    print("\nSummary (times include any wait behind the app's own jobs; the first clip also loads the model)")
    for secs, res, low_mib in rows:
        print(f"  {secs:4g} s  {'ok' if res['ok'] else 'FAILED':<7} {res['took']:6.0f} s  peak {res['peak']} MiB  "
              f"least free RAM {low_mib} MiB  {res['clip'] or ''}")
    return 0 if all(res["ok"] for _, res, _ in rows) else 1


def picture_size(path: str) -> tuple[int, int, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    w, h = out.strip().split(",")[:2]
    return int(w), int(h), 0.0


def retake(url: str, args: list[str]) -> int:
    need(url, "retake")
    clip = source_clip(args)
    w, h, secs = probe(clip)
    w, h = shaped(w, h, 1280 * 704, 32)
    frames = frames_in(secs, 241)
    start, end = float(opt(args, "--from", "2")), float(opt(args, "--to", "3.5"))
    if not 0 <= start < end <= frames / FPS:
        sys.exit(f"--from / --to must sit inside the clip's {frames / FPS:.1f} s")
    g = retake_graph(opt(args, "--prompt", RETAKE), h3.upload(url, clip), w, h, frames, start, end,
                     int(opt(args, "--seed", "7")), "retake")
    res = go(url, f"Only {start:g}-{end:g} s made again, {w}x{h}", g)
    print(f"Before: {clip}\nAfter:  {res['clip']}")
    return 0 if res["ok"] else 1


def sheet_of(pics: list[str]) -> str:
    """The pictures side by side on black, 768x448: how the add-on was taught to read them."""
    out = state_file().with_name("sheet.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    each = 768 // len(pics)
    parts = [f"[{i}:v]scale={each}:448:force_original_aspect_ratio=decrease,pad={each}:448:(ow-iw)/2:(oh-ih)/2:black,"
             f"setsar=1[p{i}]" for i in range(len(pics))]
    joined = "".join(f"[p{i}]" for i in range(len(pics)))
    parts.append(f"{joined}hstack=inputs={len(pics)},scale=768:448[o]" if len(pics) > 1 else "[p0]null[o]")
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for p in pics:
        cmd += ["-i", p]
    subprocess.run([*cmd, "-filter_complex", ";".join(parts), "-map", "[o]", "-frames:v", "1", str(out)], check=True)
    return str(out)


def people(url: str, args: list[str]) -> int:
    need(url, "people")
    pics = [p for p in (opt(args, "--pics") or "").split(",") if p]
    about = opt(args, "--about", "the person as pictured")
    if not pics:
        still = state_file().with_name("person.png")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", source_clip(args), "-frames:v", "1", str(still)], check=True)
        pics = [str(still)]
        about = "a woman in her thirties with shoulder-length dark hair and a mustard yellow jacket"
    if len(pics) > 4:
        sys.exit("four pictures at most")
    prompt = f"### Reference Sheet Description\n**Character:** {about}.\n### Target Description\n{opt(args, '--prompt', PEOPLE)}"
    sheet = h3.upload(url, sheet_of(pics))
    ok = True
    # Lightricks' card says 1.4 and their ComfyUI graph 1.0, so both
    for strength in (1.0, 1.4):
        res = go(url, f"Same person in a new scene, strength {strength}",
                 people_graph(prompt, sheet, strength, int(opt(args, "--seed", "42")), f"people_{int(strength * 10)}"))
        ok = ok and res["ok"]
        print(f"Clip: {res['clip']}")
    print(f"Reference sheet: {state_file().with_name('sheet.png')}")
    return 0 if ok else 1


def dub(url: str, args: list[str]) -> int:
    need(url, "dub")
    clip = source_clip(args)
    w, h, secs = probe(clip)
    w, h = shaped(w, h, 1280 * 704, 64)
    frames = frames_in(secs, 121)
    prompt = f"A person speaking in {opt(args, '--lang', 'Spanish')} saying: \"{opt(args, '--says', SPANISH)}\""
    res = go(url, f"New words, same face and voice, {w}x{h}, {frames / FPS:.1f} s",
             dub_graph(prompt, h3.upload(url, clip), w, h, frames, int(opt(args, "--seed", "43")), "dub"))
    print(f"Before: {clip}\nAfter:  {res['clip']}")
    return 0 if res["ok"] else 1


# ---------------------------------------------------------------- what is here, and the add-ons

def check() -> int:
    root = h3.comfy_root()
    pack = root / "custom_nodes" / "ComfyUI-LTXVideo"
    ver = subprocess.run(["git", "-C", str(pack), "log", "-1", "--format=%h %cs"], capture_output=True, text=True).stdout.strip()
    print(f"ComfyUI folder: {root}\nComfyUI-LTXVideo: {ver or ('here, version unknown' if pack.is_dir() else 'NOT FOUND')}")
    print(f"Disk free under models/: {shutil.disk_usage(root / 'models').free / h3.GB:.0f} GB")
    for url in h3.comfy_urls():
        try:
            info = h3.get_json(f"{url}/object_info", 120)
        except Exception as e:  # noqa: BLE001
            print(f"{url}: can't read /object_info ({e})")
            continue
        for trial, nodes in NODES.items():
            missing = [n for n in nodes if n not in info]
            print(f"{url}  {trial:<8} {'nodes ok' if not missing else 'MISSING ' + ', '.join(missing)}")
    for _, name in ADDONS:
        print(f"{'have   ' if (root / 'models' / 'loras' / name).exists() else 'missing'} {name}")
    return 0


def token() -> str:
    if os.environ.get("HF_TOKEN"):
        return os.environ["HF_TOKEN"].strip()
    f = Path.home() / ".cache" / "huggingface" / "token"
    return f.read_text().strip() if f.is_file() else ""


def download(args: list[str]) -> int:
    root = h3.comfy_root()
    loras = root / "models" / "loras"
    if os.geteuid() == 0 and not os.environ.get("ALLOW_ROOT"):
        sys.exit(f"run this as the user that owns {root} (e.g. gpu), not root")
    todo = []
    for repo, name in ADDONS:
        f = next(x for x in h3.get_json(f"https://huggingface.co/api/models/{repo}/tree/main") if x["path"] == name)
        size, oid = f["lfs"]["size"], f["lfs"]["oid"]
        done = (loras / name).exists() and (loras / name).stat().st_size == size
        print(f"  {'have' if done else 'get '}  {size / h3.GB:4.1f} GB  {name}")
        if not done:
            todo.append((repo, name, size, oid))
    if "--dry-run" in args or not todo:
        return 0
    if sum(t[2] for t in todo) + h3.FREE_MARGIN > shutil.disk_usage(loras).free:
        sys.exit("not enough disk space (keeps 10 GB spare)")
    key = token()
    if not key:
        sys.exit("No Hugging Face token. Accept the terms on both pages, then: export HF_TOKEN=your_read_token\n  "
                 + "\n  ".join(f"https://huggingface.co/{r}" for r, *_ in todo))
    for repo, name, size, oid in todo:
        part = loras / (name + ".part")
        print(f"\n{name}")
        # the token goes in on stdin, so it never shows in the process list
        r = subprocess.run(["curl", "-fL", "--retry", "5", "-C", "-", "-K", "-", "-o", str(part),
                            f"https://huggingface.co/{repo}/resolve/main/{name}"],
                           input=f'header = "Authorization: Bearer {key}"\n', text=True)
        if r.returncode:
            sys.exit(f"Download failed. If it says 401 or 403, accept the terms at https://huggingface.co/{repo}")
        if part.stat().st_size != size or h3.sha256(part) != oid:
            part.unlink()
            sys.exit(f"{name}: size or sha256 mismatch; deleted, run again")
        part.replace(loras / name)
        print("  ok (sha256 checked)")
    print("\nDone. If `people` or `dub` can't see the files, restart ComfyUI once no job is running.")
    return 0


def main() -> int:
    args = sys.argv[1:]
    trials = {"quality": quality, "length": length, "retake": retake, "people": people, "dub": dub}
    if args and args[0] == "check":
        return check()
    if args and args[0] == "download":
        return download(args[1:])
    if args and args[0] in trials:
        return trials[args[0]](opt(args, "--url", h3.comfy_urls()[0]).rstrip("/"), args[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
