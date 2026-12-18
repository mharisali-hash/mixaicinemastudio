#!/usr/bin/env python3
"""MiniMax H3 trial on the GPU box: will it fit and how long does a clip take on a 20 GB card?

Run as the user that owns ComfyUI (gpu), from the app folder:

    python3 scripts/check-minimax-h3.py check                 # read-only: GPUs, RAM, disk, CUDA, ComfyUI, H3 nodes
    python3 scripts/check-minimax-h3.py download --dry-run    # what it would fetch, and the sizes
    python3 scripts/check-minimax-h3.py download              # start/end (FL2VA) set, ~45-52 GB, resumes, sha256-checked
    python3 scripts/check-minimax-h3.py download --ref        # also the reference (Ref2VA) set, ~+21 GB
    python3 scripts/check-minimax-h3.py time t2v              # 5 s text-to-video, 4-step turbo, 0.4 MP (~480p)
    python3 scripts/check-minimax-h3.py time t2v --mp 1.0     # the same at ~768p
    python3 scripts/check-minimax-h3.py time t2v --steps 20   # full quality, no turbo LoRA
    python3 scripts/check-minimax-h3.py time i2v --first a.png --last b.png   # start + end picture
    python3 scripts/check-minimax-h3.py time lipsync --first face.png --audio voice.wav        # audio pinned at 0 s
    python3 scripts/check-minimax-h3.py time lipsync --first face.png --audio voice.wav --ref  # reference model
    python3 scripts/check-minimax-h3.py download --lite       # h3lite's W4A8 model (Kijai, Hugging Face), ~12.5 GB
    python3 scripts/check-minimax-h3.py compare [--first a.png]  # same 768p clip: now / sparse attention / W4A8
    python3 scripts/check-minimax-h3.py join --first a.png     # 30 s in two pieces: last frame vs last 22 frames
    python3 scripts/check-minimax-h3.py anchor --first a.png [--seconds 15] [--no-context]  # first frame only vs also as guide

`time` builds the official ComfyUI benchmark workflow (scripts/h3_trial_graph.json, from Comfy-Org/workflow_templates)
with the files that are installed, queues it, and reports wall time, peak VRAM and the output file. Paste it back.

Files come from Comfy-Org/MiniMax-H3 (MiniMax H3 Community License: commercial use under US$20M revenue,
not licensed in the US, EU, UK or South Korea). Sizes and sha256 are read from the Hugging Face API at run time.
COMFY_ROOT and COMFY_URL can be set; otherwise they are found the way the install scripts find them.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = "Comfy-Org/MiniMax-H3"
API = f"https://huggingface.co/api/models/{REPO}/tree/main"
GB = 1024**3
FREE_MARGIN = 10 * GB


# ---------------------------------------------------------------- where things are

def comfy_root() -> Path:
    if os.environ.get("COMFY_ROOT"):
        return Path(os.environ["COMFY_ROOT"])
    for p in (Path("/data/apps/ComfyUI"),):
        if (p / "models").is_dir():
            return p
    wd = subprocess.run(["systemctl", "show", "-p", "WorkingDirectory", "--value", "comfyui.service"],
                        capture_output=True, text=True).stdout.strip()
    if wd and (Path(wd) / "models").is_dir():
        return Path(wd)
    sys.exit("ComfyUI not found; set COMFY_ROOT=/path/to/ComfyUI")


def comfy_urls() -> list[str]:
    if os.environ.get("COMFY_URL"):
        return [os.environ["COMFY_URL"].rstrip("/")]
    env = Path(__file__).resolve().parents[1] / "backend" / ".env"
    vals = {}
    if env.is_file():
        for line in env.read_text(errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip("\"'")
    urls = []
    for key in ("COMFY_VIDEO_URLS", "COMFY_IMAGE_URLS", "COMFY_URLS", "COMFY_URL"):
        urls += [u.strip().rstrip("/") for u in (vals.get(key) or "").split(",") if u.strip()]
    return list(dict.fromkeys(urls)) or ["http://127.0.0.1:8188"]


def comfy_python(root: Path) -> str:
    for cand in (os.environ.get("COMFY_VENV", ""), str(root / "venv"), str(root / ".venv")):
        if cand and Path(cand, "bin", "python").exists():
            return str(Path(cand, "bin", "python"))
    # the service's own interpreter: ExecStart={ path=/x/venv/bin/python ; argv[]=... }
    start = subprocess.run(["systemctl", "show", "-p", "ExecStart", "--value", "comfyui.service"],
                           capture_output=True, text=True).stdout
    for word in start.replace(";", " ").split():
        word = word.removeprefix("path=")
        if "python" in Path(word).name and Path(word).exists():
            return word
    return sys.executable


def get_json(url: str, timeout: float = 60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def torch_cuda(py: str) -> tuple[str, str]:
    out = subprocess.run([py, "-c", "import torch;print(torch.__version__);print(torch.version.cuda)"],
                         capture_output=True, text=True).stdout.split()
    return (out[0], out[1]) if len(out) >= 2 else ("?", "?")


def cu130(cuda: str) -> bool:
    try:
        return tuple(int(x) for x in cuda.split(".")[:2]) >= (13, 0)
    except ValueError:
        return False


# ---------------------------------------------------------------- check

def check() -> int:
    root = comfy_root()
    print(f"ComfyUI folder: {root}")
    print(subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,driver_version",
                          "--format=csv,noheader"], capture_output=True, text=True).stdout.strip() or "nvidia-smi: none")
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        mem[k] = int(v.split()[0]) * 1024
    print(f"System RAM: {mem.get('MemTotal', 0) / GB:.0f} GB total, {mem.get('MemAvailable', 0) / GB:.0f} GB free; "
          f"swap {mem.get('SwapTotal', 0) / GB:.0f} GB")
    print(f"Disk free under models/: {shutil.disk_usage(root / 'models').free / GB:.0f} GB")
    py = comfy_python(root)
    tv, cuda = torch_cuda(py)
    print(f"PyTorch {tv}, CUDA {cuda} ({py}) -> {'int8_convrot files' if cu130(cuda) else 'fp8_scaled / nvfp4 files (no cu130)'}")
    ver = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--always"], capture_output=True, text=True).stdout.strip()
    print(f"ComfyUI version: {ver or '?'} (H3 needs 0.30.0 or later)")
    for url in comfy_urls():
        try:
            info = get_json(f"{url}/object_info", 120)
        except Exception as e:  # noqa: BLE001
            print(f"{url}: can't read /object_info ({e})")
            continue
        h3 = sorted(k for k in info if "minimax" in k.lower() or "h3" in k.lower())
        print(f"{url}: {len(info)} node types; H3 nodes: {', '.join(h3) or 'NONE (update ComfyUI)'}")
    have = [p.name for d in ("diffusion_models", "text_encoders", "vae", "loras")
            for p in (root / "models" / d).glob("*") if "minimax" in p.name.lower() or "qwen3vl_32b" in p.name.lower()]
    print("H3 files already here: " + (", ".join(sorted(have)) or "none"))
    return 0


# ---------------------------------------------------------------- download

def repo_files() -> list[dict]:
    out = []
    for folder in ("diffusion_models", "text_encoders", "vae", "loras"):
        for f in get_json(f"{API}/{folder}?recursive=true"):
            if f.get("type") == "file":
                out.append(f)
    return out


def pick(files: list[dict], ref: bool, int8: bool) -> list[dict]:
    want = ["fl2va_pruned_int8_convrot" if int8 else "fl2va_pruned_fp8_scaled",
            "qwen3vl_32b_minimax_h3_int8_convrot" if int8 else "qwen3vl_32b_minimax_h3_nvfp4_awq",
            "minimax_h3_video_vae_int8_convrot" if int8 else "minimax_h3_video_vae_fp16",
            "minimax_h3_sol_vae_int8_convrot" if int8 else "minimax_h3_sol_vae_fp16",
            "minimax_h3_audio_vae_fp32", "minimax_h3_fl2v_turbo_4step_v1.0_768p"]
    if ref:
        want += ["ref2va_pruned_int8_convrot" if int8 else "ref2va_pruned_fp8_scaled", "minimax_h3_ref2v_turbo_4step"]
    chosen = []
    for w in want:
        hits = [f for f in files if w in Path(f["path"]).name]
        if not hits:
            print(f"  NOT IN REPO: {w} (names may have changed; check {REPO})")
            continue
        chosen.append(min(hits, key=lambda f: len(f["path"])))
    return chosen


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(16 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download(args: list[str]) -> int:
    root = comfy_root()
    if os.geteuid() == 0 and not os.environ.get("ALLOW_ROOT"):
        sys.exit(f"run this as the user that owns {root} (e.g. gpu), not root")
    _, cuda = torch_cuda(comfy_python(root))
    files = pick(repo_files(), "--ref" in args, cu130(cuda))
    todo = []
    for f in files:
        folder = f["path"].split("/", 1)[0]
        dest = root / "models" / folder / Path(f["path"]).name
        size = (f.get("lfs") or {}).get("size") or f.get("size") or 0
        done = dest.exists() and dest.stat().st_size == size
        print(f"  {'have' if done else 'get '}  {size / GB:6.1f} GB  {folder}/{dest.name}")
        if not done:
            todo.append((f, dest, size))
    need = sum(s - (d.stat().st_size if d.exists() else 0) for _, d, s in todo)
    free = shutil.disk_usage(root / "models").free
    print(f"To download: {need / GB:.1f} GB; free {free / GB:.0f} GB")
    if "--dry-run" in args:
        return 0
    if need + FREE_MARGIN > free:
        sys.exit("not enough disk space (keeps 10 GB spare)")
    for f, dest, size in todo:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        url = f"https://huggingface.co/{REPO}/resolve/main/{f['path']}"
        print(f"\n{dest.name}")
        subprocess.run(["curl", "-fL", "--retry", "5", "-C", "-", "-o", str(part), url], check=True)
        oid = (f.get("lfs") or {}).get("oid")
        if part.stat().st_size != size or (oid and sha256(part) != oid):
            part.unlink()
            sys.exit(f"{dest.name}: size or sha256 mismatch; deleted, run again")
        part.replace(dest)
        print("  ok (sha256 checked)" if oid else "  ok")
    print("\nDone. Restart ComfyUI (sudo systemctl restart comfyui comfyui-gpu1) so it sees the files.")
    return 0


# ---------------------------------------------------------------- time

def vram_used() -> list[int]:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.split()
    return [int(x) for x in out if x.isdigit()]


TRIAL_PROMPT = ("Realistic live-action cinematic shot. A woman in a red raincoat walks along a wet city street at dusk, "
                "turns her head towards the camera and smiles, neon reflections on the pavement, light rain. "
                "Slow dolly forward. Audio: rain, distant traffic, footsteps. No text, subtitles or watermarks.")


def opt(args: list[str], name: str, default=None):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


def installed(url: str, node: str, field: str) -> list[str]:
    spec = get_json(f"{url}/object_info/{node}")[node]["input"]
    entry = {**spec.get("required", {}), **spec.get("optional", {})}[field]
    if isinstance(entry[0], list):
        return entry[0]
    # newer ComfyUI: ["COMBO", {"options": [...]}]
    return list((entry[1] if len(entry) > 1 and isinstance(entry[1], dict) else {}).get("options") or [])


def choose(names: list[str], *parts: str) -> str:
    for part in parts:
        hits = [n for n in names if part in n]
        if hits:
            return hits[0]
    sys.exit(f"none of {parts} is installed; run `download` first")


def upload(url: str, path: str) -> str:
    data = Path(path).read_bytes()
    edge = "mixaih3trial"
    body = (f"--{edge}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{Path(path).name}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + \
           f"\r\n--{edge}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{edge}--\r\n".encode()
    req = urllib.request.Request(f"{url}/upload/image", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
    return json.load(urllib.request.urlopen(req, timeout=120))["name"]


def trial_graph(url: str, args: list[str]) -> dict:
    """The official ComfyUI benchmark graph, pointed at the files that are here, with the trial's settings."""
    g = json.loads((Path(__file__).with_name("h3_trial_graph.json")).read_text())
    steps = int(opt(args, "--steps", "4"))
    g["140:127"]["inputs"]["unet_name"] = choose(installed(url, "UNETLoader", "unet_name"),
                                                 "fl2va_pruned_int8", "fl2va_pruned_fp8", "fl2va")
    g["140:128"]["inputs"]["clip_name"] = choose(installed(url, "CLIPLoader", "clip_name"), "qwen3vl_32b_minimax_h3")
    g["140:119"]["inputs"]["vae_name"] = choose(installed(url, "VAELoader", "vae_name"),
                                                "minimax_h3_video_vae_int8", "minimax_h3_video_vae")
    if steps < 20:
        loras = installed(url, "LoraLoaderModelOnly", "lora_name")
        g["140:134"]["inputs"]["lora_name"] = choose(loras, "fl2v_turbo_4step" if steps <= 4 else "fl2v_turbo_8step",
                                                     "fl2v_turbo")
    else:
        # ComfyUI checks every node feeding an output, even the switch's unused side: no LoRA file, no LoRA node
        del g["140:134"]
        g["140:135"]["inputs"]["on_true"] = ["140:127", 0]
    g["140:139"]["inputs"]["value"] = steps < 20
    g["140:138"]["inputs"]["value"] = steps
    g["140:137"]["inputs"]["value"] = steps
    g["115"]["inputs"]["megapixels"] = float(opt(args, "--mp", "0.4"))
    g["140:133"]["inputs"]["value"] = float(opt(args, "--seconds", "5"))
    g["140:129"]["inputs"]["noise_seed"] = int.from_bytes(os.urandom(6), "big")
    g["140:131"]["inputs"]["prompt"] = opt(args, "--prompt", TRIAL_PROMPT)
    g["92"]["inputs"]["filename_prefix"] = "mixai-trial/MiniMax_H3"
    for key, slot in (("--first", "first_frame"), ("--last", "last_frame")):
        if opt(args, key):
            node = f"9{len(g)}"
            g[node] = {"class_type": "LoadImage", "inputs": {"image": upload(url, opt(args, key))}}
            g["140:131"]["inputs"][slot] = [node, 0]
    return g


LIPSYNC_PROMPT = ("Realistic close shot. The person in the picture talks straight to the camera, saying exactly "
                  "the words of the given speech, lips moving in sync with it, natural blinking and small head "
                  "movements. Keep the face, hair and clothes exactly as in the picture. Audio: only the given "
                  "speech, no music, no other voices. No text, subtitles or watermarks.")


def audio_seconds(path: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        sys.exit(f"ffprobe can't read {path}: {out.stderr.strip()[:300]}")


def picture_aspect(path: str) -> str:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    try:
        w, h = (int(x) for x in out.split(",")[:2])
    except ValueError:
        return "16:9"
    shapes = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:3": 4 / 3, "3:4": 3 / 4}
    return min(shapes, key=lambda k: abs(shapes[k] - w / h))


def lipsync_graph(url: str, args: list[str]) -> dict:
    """guide: the start/end model with the picture as first frame and the audio pinned from frame 0
    (MiniMaxH3AddGuide). --ref: the reference model, picture and audio as <Picture 1> / <Audio 1>, plus the same
    guide. Both follow Comfy-Org's i2v / multiframe_reference templates."""
    pic, wav = opt(args, "--first"), opt(args, "--audio")
    if not pic or not wav or not Path(pic).is_file() or not Path(wav).is_file():
        sys.exit("lipsync needs --first picture.png and --audio speech.wav (both files in this folder)")
    secs = float(opt(args, "--seconds", 0) or min(audio_seconds(wav), 15.0))
    args = [a for a in args if a not in ("--first", pic)] + ["--seconds", str(secs), "--mp", opt(args, "--mp", "1.0")]
    g = trial_graph(url, args)
    # the same 768p sizes the app uses (models_catalog.H3_SIZES), set straight on the node
    w, h = {"16:9": (1344, 768), "9:16": (768, 1344), "1:1": (1024, 1024), "4:3": (1152, 864),
            "3:4": (864, 1152)}[opt(args, "--aspect") or picture_aspect(pic)]
    g["140:131"]["inputs"].update(width=w, height=h)
    g.pop("115")
    g["990"] = {"class_type": "LoadImage", "inputs": {"image": upload(url, pic)}}
    g["991"] = {"class_type": "LoadAudio", "inputs": {"audio": upload(url, wav)}}
    i2v = g["140:131"]["inputs"]
    i2v["prompt"] = opt(args, "--prompt", LIPSYNC_PROMPT)
    if "--ref" in args:
        names = installed(url, "UNETLoader", "unet_name")
        g["140:127"]["inputs"]["unet_name"] = choose(names, "ref2va_pruned_int8", "ref2va_pruned_fp8", "ref2va")
        if "140:134" in g:
            g["140:134"]["inputs"]["lora_name"] = choose(installed(url, "LoraLoaderModelOnly", "lora_name"),
                                                         "ref2v_turbo")
        g["140:131"] = {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {
            "clip": i2v["clip"], "vae": i2v["vae"], "audio_vae": ["140:120", 0],
            "ref_images.ref_image_0": ["990", 0], "ref_audios.ref_audio_0": ["991", 0],
            "prompt": "The video starts from <Picture 1>; the person speaks the words of <Audio 1> in that voice. "
                      + i2v["prompt"],
            "width": i2v["width"], "height": i2v["height"], "length": i2v["length"], "ref_image_size": "match"}}
    else:
        i2v["first_frame"] = ["990", 0]
    g["992"] = {"class_type": "MiniMaxH3AddGuide", "inputs": {
        "positive": ["140:131", 0], "latent": ["140:131", 1], "vae": ["140:119", 0], "audio_vae": ["140:120", 0],
        "image": ["990", 0], "audio": ["991", 0], "frame_idx": 0}}
    g["140:126"]["inputs"]["conditioning"] = ["992", 0]
    g["92"]["inputs"]["filename_prefix"] = "mixai-trial/H3_lipsync_ref" if "--ref" in args else \
        "mixai-trial/H3_lipsync"
    return g


def with_own_audio(video: Path, wav: str) -> None:
    """A copy with the speech file laid over the picture, so the lips can be judged even if H3 changed the sound."""
    out = video.with_name(video.stem + "_your_audio.mp4")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-i", wav, "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)], capture_output=True, text=True)
    print(f"With your audio: {out}" if r.returncode == 0 else f"Couldn't add your audio: {r.stderr[:300]}")


def time_run(args: list[str]) -> int:
    if not args:
        sys.exit("usage: time t2v|i2v|lipsync [--first img] [--audio speech.wav] [--ref] [--last img] [--steps 4|8|20] [--mp 0.4] [--seconds 5] "
                 "[--url http://127.0.0.1:8188]  or  time <workflow_api.json>")
    url = opt(args, "--url", comfy_urls()[0]).rstrip("/")
    if args[0] == "lipsync":
        graph = lipsync_graph(url, args)
        print(f"Trial: lipsync ({'reference model' if '--ref' in args else 'audio guide'}), "
              f"{graph['140:133']['inputs']['value']:.1f} s at {graph['140:131']['inputs']['width']}x"
              f"{graph['140:131']['inputs']['height']}; "
              f"{graph['140:127']['inputs']['unet_name']}")
    elif args[0] in ("t2v", "i2v"):
        if args[0] == "i2v" and not opt(args, "--first"):
            sys.exit("i2v needs --first picture.png (and --last for a start + end clip)")
        graph = trial_graph(url, args)
        print(f"Trial: {args[0]}, {graph['140:138']['inputs']['value']} steps, "
              f"{graph['115']['inputs']['megapixels']} MP, {graph['140:133']['inputs']['value']} s; "
              f"{graph['140:127']['inputs']['unet_name']}")
    elif Path(args[0]).is_file():
        graph = json.loads(Path(args[0]).read_text())
    else:
        sys.exit(f"{args[0]}: no such file (or use `time t2v`)")
    res = run(url, graph)
    for path in res["outputs"]:
        if args[0] == "lipsync" and path.endswith(".mp4"):
            with_own_audio(comfy_root() / "output" / path.lstrip("/"), opt(args, "--audio"))
    return 0 if res["ok"] else 1


def run(url: str, graph: dict) -> dict:
    """Queue one graph, wait for it, print wall time, peak VRAM and the files it wrote."""
    peak = vram_used()
    stop = threading.Event()

    def watch():
        nonlocal peak
        while not stop.is_set():
            peak = [max(a, b) for a, b in zip(peak, vram_used())] or peak
            time.sleep(1)
    threading.Thread(target=watch, daemon=True).start()
    body = json.dumps({"prompt": graph, "client_id": "mixai-h3-trial"}).encode()
    req = urllib.request.Request(f"{url}/prompt", data=body, headers={"Content-Type": "application/json"})
    try:
        pid = json.load(urllib.request.urlopen(req, timeout=60))["prompt_id"]
    except urllib.error.HTTPError as e:
        stop.set()
        print(f"ComfyUI refused the workflow: {e.read().decode(errors='replace')[:2000]}")
        return {"ok": False, "took": 0.0, "peak": peak, "outputs": []}
    t0 = time.monotonic()
    print(f"Queued on {url} as {pid}")
    hist = None
    while True:
        time.sleep(3)
        hist = get_json(f"{url}/history/{pid}").get(pid)
        if hist and hist.get("status", {}).get("completed") is not None:
            break
        if time.monotonic() - t0 > 3 * 3600:
            print("Gave up after 3 hours")
            break
    stop.set()
    took = time.monotonic() - t0
    status = (hist or {}).get("status", {})
    print(f"Status: {status.get('status_str')}  wall time {took:.0f} s ({took / 60:.1f} min)")
    for m in status.get("messages", []):
        if m and m[0] == "execution_error":
            print(f"Error: {json.dumps(m[1])[:1500]}")
    print(f"Peak VRAM per GPU (MiB): {peak}")
    outputs = []
    for out in ((hist or {}).get("outputs") or {}).values():
        for kind, items in out.items():
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict) and it.get("filename"):
                    outputs.append(f"{it.get('subfolder', '')}/{it['filename']}")
                    print(f"Output ({kind}): {outputs[-1]}")
    return {"ok": status.get("status_str") == "success", "took": took, "peak": peak, "outputs": outputs}


# ---------------------------------------------------------------- h3lite pieces, side by side (owner, 17 Dec)
# h3lite (github.com/Rimagination/h3lite, MIT) runs the same open H3 model faster. Only its parts from trusted
# places are tried here: Kijai's W4A8 build of the model (Hugging Face) and ComfyUI's own BlockSparseAttention.
# Its Sol VAE and "Pika lite" LoRA ship only in a Quark-drive package with no licence named, so they stay out.

LITE_REPO = "Kijai/MiniMax-H3-experimental"
LITE_FILE = "minimax_h3_fl2va_pruned_w4a8_mixed.safetensors"


def download_lite(args: list[str]) -> int:
    root = comfy_root()
    if os.geteuid() == 0 and not os.environ.get("ALLOW_ROOT"):
        sys.exit(f"run this as the user that owns {root} (e.g. gpu), not root")
    tree = get_json(f"https://huggingface.co/api/models/{LITE_REPO}/tree/main?recursive=true")
    hits = [f for f in tree if f.get("type") == "file" and Path(f["path"]).name == LITE_FILE]
    if not hits:
        sys.exit(f"{LITE_FILE} is not in {LITE_REPO} any more; check the repo")
    f = hits[0]
    size = (f.get("lfs") or {}).get("size") or f.get("size") or 0
    dest = root / "models" / "diffusion_models" / LITE_FILE
    if dest.exists() and dest.stat().st_size == size:
        print(f"have  {dest}")
        return 0
    print(f"get   {size / GB:.1f} GB  {LITE_REPO}/{f['path']} -> {dest}")
    if "--dry-run" in args:
        return 0
    if size + FREE_MARGIN > shutil.disk_usage(dest.parent).free:
        sys.exit("not enough disk space (keeps 10 GB spare)")
    part = dest.with_name(dest.name + ".part")
    subprocess.run(["curl", "-fL", "--retry", "5", "-C", "-", "-o", str(part),
                    f"https://huggingface.co/{LITE_REPO}/resolve/main/{f['path']}"], check=True)
    oid = (f.get("lfs") or {}).get("oid")
    if part.stat().st_size != size or (oid and sha256(part) != oid):
        part.unlink()
        sys.exit("size or sha256 mismatch; deleted, run again")
    part.replace(dest)
    print("ok (sha256 checked). Restart ComfyUI (sudo systemctl restart comfyui comfyui-gpu1) so it sees the file.")
    return 0


def with_sparse_attention(g: dict) -> dict:
    """h3lite's 1344x768 settings for ComfyUI's BlockSparseAttention, between the model and the sampler."""
    g["300"] = {"class_type": "BlockSparseAttention", "inputs": {
        "selection": "sol-attn", "selection.tau": 1.0, "start_percent": 0.0, "end_percent": 1.0,
        "dense_blocks": "", "min_tokens": 4096, "extra_tokens": 256, "sink_conditioning": "exact_kv_and_rows",
        "verbose": False, "model": ["140:135", 0]}}
    g["140:126"]["inputs"]["model"] = ["300", 0]
    g["140:124"]["inputs"]["model"] = ["300", 0]
    return g


def compare(args: list[str]) -> int:
    """The same clip (same seed and prompt, 768p, 4 steps) as we make it now, with sparse attention, and with
    sparse attention on the W4A8 model. Watch the three files side by side; the times are printed at the end."""
    url = opt(args, "--url", comfy_urls()[0]).rstrip("/")
    mode = "i2v" if opt(args, "--first") else "t2v"
    base = trial_graph(url, [mode, "--mp", "1.0", "--steps", "4", *args])
    seed = base["140:129"]["inputs"]["noise_seed"]
    nodes = get_json(f"{url}/object_info")
    unets = installed(url, "UNETLoader", "unet_name")
    variants = [("now", base)]
    if "BlockSparseAttention" in nodes:
        variants.append(("sparse", with_sparse_attention(json.loads(json.dumps(base)))))
        if LITE_FILE in unets:
            g = with_sparse_attention(json.loads(json.dumps(base)))
            g["140:127"]["inputs"]["unet_name"] = LITE_FILE
            variants.append(("w4a8+sparse", g))
        else:
            print(f"skipping w4a8: {LITE_FILE} not installed (run `download --lite`, then restart ComfyUI)")
    else:
        print("skipping sparse and w4a8: this ComfyUI has no BlockSparseAttention node (update ComfyUI)")
    rows = []
    for name, g in variants:
        g["140:129"]["inputs"]["noise_seed"] = seed
        g["92"]["inputs"]["filename_prefix"] = f"mixai-trial/H3_compare_{name.replace('+', '_')}"
        print(f"\n=== {name}: {g['140:127']['inputs']['unet_name']} ===")
        res = run(url, g)
        rows.append((name, res))
    print(f"\nSame {mode} clip, seed {seed}, 768p, 4 steps:")
    for name, res in rows:
        files = ", ".join(o for o in res["outputs"] if o.endswith(".mp4")) or "-"
        print(f"  {name:12} {'ok' if res['ok'] else 'FAILED':6} {res['took']:6.0f} s  peak {res['peak']} MiB  {files}")
    print(f"Files are in {comfy_root() / 'output' / 'mixai-trial'}")
    return 0 if all(r["ok"] for _, r in rows) else 1


# ---------------------------------------------------------------- joining long clips (owner, 18 Dec)
# LTX keeps people and places across a long take because each piece is handed the last frames of the one before.
# `join` makes a 30 s clip as two 15 s H3 pieces and joins them two ways, from the same first piece:
#   lastframe: the second piece starts on the last frame only (what the app does now)
#   context:   the second piece is handed the last 22 frames and their sound with MiniMaxH3AddGuide, like LTX

KEEP = ("One continuous shot with no cuts and no scene change. The video starts exactly on the given picture "
        "and stays in it: the same person with the same face, hair, age and clothes, the same room, background "
        "and lighting. Only add the movement described next.")
TAIL = 22  # 17 + 5, a length H3 takes


def piece(url: str, base: dict, prompt: str, first: str | None = None, tail: str | None = None) -> dict:
    g = json.loads(json.dumps(base))
    i2v = g["140:131"]["inputs"]
    i2v["prompt"] = prompt
    i2v.pop("first_frame", None)
    if first:
        g["990"] = {"class_type": "LoadImage", "inputs": {"image": upload(url, first)}}
        i2v["first_frame"] = ["990", 0]
    if tail:
        g["993"] = {"class_type": "VHS_LoadVideo", "inputs": {
            "video": upload(url, tail), "force_rate": 24, "custom_width": 0, "custom_height": 0,
            "frame_load_cap": 0, "skip_first_frames": 0, "select_every_nth": 1, "format": "None"}}
        g["994"] = {"class_type": "ImageScale", "inputs": {"image": ["993", 0], "upscale_method": "lanczos",
                    "width": i2v["width"], "height": i2v["height"], "crop": "center"}}
        g["992"] = {"class_type": "MiniMaxH3AddGuide", "inputs": {
            "positive": ["140:131", 0], "latent": ["140:131", 1], "vae": ["140:119", 0], "audio_vae": ["140:120", 0],
            "image": ["994", 0], "audio": ["993", 2], "frame_idx": 0}}
        g["140:126"]["inputs"]["conditioning"] = ["992", 0]
    return g


def ffmpeg(*a: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)


def join(args: list[str]) -> int:
    url = opt(args, "--url", comfy_urls()[0]).rstrip("/")
    pic = opt(args, "--first")
    if not pic or not Path(pic).is_file():
        sys.exit("join needs --first picture.png")
    prompt = opt(args, "--prompt", "The person talks warmly to the camera, small natural head movements, "
                                   "then smiles and looks around the room. Audio: their voice, soft room tone.")
    base = trial_graph(url, ["i2v", "--mp", "1.0", "--steps", "4", "--seconds", "15"])
    w, h = {"16:9": (1344, 768), "9:16": (768, 1344), "1:1": (1024, 1024), "4:3": (1152, 864),
            "3:4": (864, 1152)}[opt(args, "--aspect") or picture_aspect(pic)]
    base["140:131"]["inputs"].update(width=w, height=h)
    base.pop("115")
    out = comfy_root() / "output"
    work = out / "mixai-trial"
    work.mkdir(parents=True, exist_ok=True)

    print("\n=== piece 1 (15 s from your picture) ===")
    g = piece(url, base, f"{KEEP} {prompt}", first=pic)
    g["92"]["inputs"]["filename_prefix"] = "mixai-trial/H3_join_piece1"
    r1 = run(url, g)
    if not r1["ok"]:
        return 1
    p1 = out / next(o for o in r1["outputs"] if o.endswith(".mp4")).lstrip("/")
    last = work / "H3_join_last.png"
    tail = work / "H3_join_tail.mp4"
    ffmpeg("-sseof", "-0.1", "-i", str(p1), "-frames:v", "1", "-update", "1", str(last))
    ffmpeg("-sseof", f"-{TAIL / 24:.4f}", "-i", str(p1), "-frames:v", str(TAIL), "-c:v", "libx264", "-crf", "10",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(tail))

    rows = [("piece 1", r1)]
    for name, kw, skip in (("lastframe", {"first": str(last)}, 1), ("context", {"tail": str(tail)}, TAIL)):
        print(f"\n=== piece 2, {name} ===")
        g = piece(url, base, f"{KEEP} {prompt}" if name == "lastframe" else
                  f"One continuous shot that carries straight on from the given frames: same person, same place, "
                  f"same light, no cuts. {prompt}", **kw)
        g["140:129"]["inputs"]["noise_seed"] = base["140:129"]["inputs"]["noise_seed"] + 1
        g["92"]["inputs"]["filename_prefix"] = f"mixai-trial/H3_join_piece2_{name}"
        r = run(url, g)
        rows.append((f"piece 2 {name}", r))
        if not r["ok"]:
            continue
        p2 = out / next(o for o in r["outputs"] if o.endswith(".mp4")).lstrip("/")
        # drop the frames piece 2 repeats, then one 30 s file with a straight cut at the join
        joined = work / f"H3_join_{name}.mp4"
        ffmpeg("-i", str(p1), "-i", str(p2), "-filter_complex",
               f"[1:v]trim=start_frame={skip},setpts=PTS-STARTPTS[v2];[1:a]atrim=start={skip / 24:.4f},"
               f"asetpts=PTS-STARTPTS[a2];[0:v][0:a][v2][a2]concat=n=2:v=1:a=1[v][a]",
               "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
               "-c:a", "aac", str(joined))
        print(f"Joined: {joined}  (the join is at about 15 s)")
    print("\nSummary:")
    for name, r in rows:
        print(f"  {name:18} {'ok' if r['ok'] else 'FAILED':6} {r['took']:6.0f} s")
    print(f"Watch {work}/H3_join_lastframe.mp4 and H3_join_context.mp4 around the 15 s mark.")
    return 0

# `anchor` checks the two problems piece 1 of `join` showed:
#   plain / guide: 10 s from the picture, same seed, with the picture only as first frame (what the app does for
#   image-to-video now) and with the picture also pinned as a guide (what the app already does for lip sync)
#   context: piece 2 handed piece 1's last 22 frames again, 13.5 s long so the extra frames fit in 20 GB

def sizes(args: list[str], pic: str) -> tuple[int, int]:
    return {"16:9": (1344, 768), "9:16": (768, 1344), "1:1": (1024, 1024), "4:3": (1152, 864),
            "3:4": (864, 1152)}[opt(args, "--aspect") or picture_aspect(pic)]


def anchor(args: list[str]) -> int:
    url = opt(args, "--url", comfy_urls()[0]).rstrip("/")
    pic = opt(args, "--first")
    if not pic or not Path(pic).is_file():
        sys.exit("anchor needs --first picture.png")
    prompt = opt(args, "--prompt", "The person talks warmly to the camera, small natural head movements, "
                                   "then smiles and looks around the room. Audio: their voice, soft room tone.")
    w, h = sizes(args, pic)
    work = comfy_root() / "output" / "mixai-trial"
    secs = opt(args, "--seconds", "10")
    base = trial_graph(url, ["i2v", "--mp", "1.0", "--steps", "4", "--seconds", secs])
    base["140:131"]["inputs"].update(width=w, height=h)
    base.pop("115")
    rows = []
    for name in ("plain", "guide"):
        print(f"\n=== {name}: {secs} s from your picture ===")
        g = piece(url, base, f"{KEEP} {prompt}", first=pic)
        if name == "guide":
            g["992"] = {"class_type": "MiniMaxH3AddGuide", "inputs": {
                "positive": ["140:131", 0], "latent": ["140:131", 1], "vae": ["140:119", 0],
                "audio_vae": ["140:120", 0], "image": ["990", 0], "frame_idx": 0}}
            g["140:126"]["inputs"]["conditioning"] = ["992", 0]
        g["92"]["inputs"]["filename_prefix"] = f"mixai-trial/H3_anchor{secs}_{name}"
        rows.append((name, run(url, g)))

    p1, tail = work / "H3_join_piece1_00001_.mp4", work / "H3_join_tail.mp4"
    if "--no-context" in args:
        pass
    elif p1.is_file() and tail.is_file():
        print("\n=== context again, piece 2 at 13.5 s ===")
        b2 = trial_graph(url, ["i2v", "--mp", "1.0", "--steps", "4", "--seconds", "13.5"])
        b2["140:131"]["inputs"].update(width=w, height=h)
        b2.pop("115")
        g = piece(url, b2, "One continuous shot that carries straight on from the given frames: same person, "
                           f"same place, same light, no cuts. {prompt}", tail=str(tail))
        g["92"]["inputs"]["filename_prefix"] = "mixai-trial/H3_join_piece2_context"
        r = run(url, g)
        rows.append(("context", r))
        if r["ok"]:
            p2 = comfy_root() / "output" / next(o for o in r["outputs"] if o.endswith(".mp4")).lstrip("/")
            joined = work / "H3_join_context.mp4"
            ffmpeg("-i", str(p1), "-i", str(p2), "-filter_complex",
                   f"[1:v]trim=start_frame={TAIL},setpts=PTS-STARTPTS[v2];[1:a]atrim=start={TAIL / 24:.4f},"
                   f"asetpts=PTS-STARTPTS[a2];[0:v][0:a][v2][a2]concat=n=2:v=1:a=1[v][a]",
                   "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", str(joined))
            print(f"Joined: {joined}  (the join is at about 15 s)")
    else:
        print(f"\nSkipping context: {p1.name} or {tail.name} isn't in {work}")
    print("\nSummary:")
    for name, r in rows:
        print(f"  {name:8} {'ok' if r['ok'] else 'FAILED':6} {r['took']:6.0f} s")
    return 0


def main() -> int:
    cmd, rest = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("check", [])
    return {"check": lambda: check(),
            "download": lambda: download_lite(rest) if "--lite" in rest else download(rest),
            "time": lambda: time_run(rest), "compare": lambda: compare(rest), "join": lambda: join(rest),
            "anchor": lambda: anchor(rest)}.get(
        cmd, lambda: sys.exit(__doc__))()


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # so a log file fills as it goes
    sys.exit(main())
