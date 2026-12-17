#!/usr/bin/env python3
"""MiniMax H3 trial on the GPU box: will it fit and how long does a clip take on a 20 GB card?

Run as the user that owns ComfyUI (gpu), from the app folder:

    python3 scripts/check-minimax-h3.py check                 # read-only: GPUs, RAM, disk, CUDA, ComfyUI, H3 nodes
    python3 scripts/check-minimax-h3.py download --dry-run    # what it would fetch, and the sizes
    python3 scripts/check-minimax-h3.py download              # start/end (FL2VA) set, ~45-52 GB, resumes, sha256-checked
    python3 scripts/check-minimax-h3.py download --ref        # also the reference (Ref2VA) set, ~+21 GB
    python3 scripts/check-minimax-h3.py time h3_t2v_api.json  # queue an exported workflow, time it, peak VRAM

For `time`: open ComfyUI through the SSH tunnel, load Templates > Video > "MiniMax H3: Text to Video", point its
loaders at the files `download` printed, set 5 s at 768p, then Workflow > Export (API) and copy the JSON here.
Do the same with "MiniMax H3: Image to Video" (or first/last frame) for the second timing. Paste all output back.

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


def time_run(args: list[str]) -> int:
    if not args:
        sys.exit("usage: time <workflow_api.json> [comfy_url]")
    if not Path(args[0]).is_file():
        sys.exit(f"{args[0]} isn't here yet. In ComfyUI: load the H3 template, then Workflow > Export (API), and save "
                 f"the file in {Path.cwd()}")
    graph = json.loads(Path(args[0]).read_text())
    url = (args[1] if len(args) > 1 else comfy_urls()[0]).rstrip("/")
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
        print(f"ComfyUI refused the workflow: {e.read().decode(errors='replace')[:2000]}")
        return 1
    t0 = time.monotonic()
    print(f"Queued on {url} as {pid}")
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
    for node, out in ((hist or {}).get("outputs") or {}).items():
        for kind, items in out.items():
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict) and it.get("filename"):
                    print(f"Output ({kind}): {it.get('subfolder', '')}/{it['filename']}")
    return 0 if status.get("status_str") == "success" else 1


def main() -> int:
    cmd, rest = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("check", [])
    return {"check": lambda: check(), "download": lambda: download(rest), "time": lambda: time_run(rest)}.get(
        cmd, lambda: sys.exit(__doc__))()


if __name__ == "__main__":
    sys.exit(main())
