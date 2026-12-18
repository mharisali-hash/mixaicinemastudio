"""Product Shoot try-on trial: FASHN VTON v1.5 on our own test people and garments.

Run with FASHN's venv (scripts/install-fashn-vton.sh sets it up), as gpu:
    /data/venvs/fashn-vton/bin/python scripts/check-tryon.py
    /data/venvs/fashn-vton/bin/python scripts/check-tryon.py --steps 50 --only kameez

Every person x garment pair, one picture each, into mixai-trial/tryon/. The test pictures were made in the app
on 18 Dec (MCP) and are found by generation id under DATA_DIR. The same pairs went through Qwen-Image-Edit 2511
in the app, so the two can be compared side by side.
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from pathlib import Path

DATA_DIR = os.environ.get("DATA_DIR", "/data/outputs/mixai")
SRC = Path(os.environ.get("FASHN_VTON_REPO", "/data/apps/fashn-vton-1.5"))
OUT = Path(os.environ.get("TRIAL_DIR", "/data/apps/ComfyUI/output/mixai-trial")) / "tryon"

PEOPLE = {
    "woman": "6340a8ce-6833-4354-9bd4-23485059f6b4",   # late 20s, white tee and jeans, grey backdrop
    "man": "931e22e2-32bb-4dc6-9825-0e20dec91489",     # early 30s, grey tee and chinos
    "woman40": "056384f7-af96-4ee0-b7a6-47e8ff82dd07", # 40s, black top and trousers, slight angle
}
# name: (generation id, FASHN category, photo type)
GARMENTS = {
    "tshirt": ("282db1e6-4a14-40a8-8e17-23e2072177d9", "tops", "flat-lay"),      # printed LAHORE bicycle tee
    "kameez": ("969e96bc-cebc-417a-8bad-2f2ca3cceab1", "one-pieces", "flat-lay"), # long embroidered tunic
    "dress": ("daec557f-3164-4873-9c11-626d2db03aa5", "one-pieces", "flat-lay"),  # polka-dot midi on a hanger
}
# shoes and the necklace aren't FASHN categories (tops / bottoms / one-pieces only): Qwen-Image-Edit does those


def find(gen_id: str) -> Path:
    hits = glob.glob(f"{DATA_DIR}/workspaces/*/media/{gen_id}.*")
    if not hits:
        sys.exit(f"test picture {gen_id} not found under {DATA_DIR}")
    return Path(hits[0])


def cuda_libs_on_path() -> None:
    # onnxruntime (DWPose) needs the pip CUDA wheels on the loader path before the process starts
    import sysconfig

    libs = sorted(glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "lib")))
    have = os.environ.get("LD_LIBRARY_PATH", "")
    if libs and not all(l in have for l in libs) and not os.environ.get("_TRYON_REEXEC"):
        os.environ["LD_LIBRARY_PATH"] = ":".join(libs + ([have] if have else []))
        os.environ["_TRYON_REEXEC"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])


def free_comfy() -> None:
    # ComfyUI keeps its models on the card (17 GB of 20 on the first try): ask both to let go, as
    # app/venv_runner.py does before Seed-VC. The app loads them again when it next needs them
    import json
    import urllib.request

    for url in os.environ.get("COMFY_FREE_URLS", "http://127.0.0.1:8188,http://127.0.0.1:8189").split(","):
        req = urllib.request.Request(f"{url}/free", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"unload_models": True, "free_memory": True}).encode())
        try:
            urllib.request.urlopen(req, timeout=20).read()
            print(f"asked {url} to free its GPU memory")
        except OSError as e:
            print(f"{url}/free failed ({e}); carrying on")
    time.sleep(3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--steps", type=int, default=30, help="20 fast, 30 balanced, 50 quality")
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--only", help="comma list of garment or person names")
    ap.add_argument("--gpu", default=os.environ.get("GPU", "1"))
    ap.add_argument("--no-free", action="store_true", help="don't ask ComfyUI to unload its models first")
    ap.add_argument("--keep-segmentation", action="store_true", help="segmentation_free=False")
    args = ap.parse_args()

    os.environ.setdefault("CUDA_VISIBLE_DEVICES", str(args.gpu))
    cuda_libs_on_path()
    sys.stdout.reconfigure(line_buffering=True)

    from PIL import Image
    from fashn_vton import TryOnPipeline

    only = set(args.only.split(",")) if args.only else None
    OUT.mkdir(parents=True, exist_ok=True)
    if not args.no_free:
        free_comfy()
    t = time.time()
    pipe = TryOnPipeline(weights_dir=str(SRC / "weights"))
    print(f"loaded in {time.time() - t:.0f} s")

    rows = []
    for pname, pid in PEOPLE.items():
        person = Image.open(find(pid)).convert("RGB")
        for gname, (gid, category, kind) in GARMENTS.items():
            if only and pname not in only and gname not in only:
                continue
            garment = Image.open(find(gid)).convert("RGB")
            t = time.time()
            try:
                res = pipe(person_image=person, garment_image=garment, category=category,
                           garment_photo_type=kind, num_samples=args.samples, num_timesteps=args.steps,
                           seed=args.seed, segmentation_free=not args.keep_segmentation)
            except Exception as e:  # keep going: one bad pair shouldn't stop the table
                print(f"{pname} + {gname}: FAILED {type(e).__name__}: {e}")
                rows.append((pname, gname, "FAILED", ""))
                continue
            secs = time.time() - t
            for i, img in enumerate(res.images):
                name = f"fashn_{pname}_{gname}_s{args.steps}_{i}.png"
                img.save(OUT / name)
            print(f"{pname} + {gname} ({category}): {secs:.1f} s -> {name} {res.images[0].size}")
            rows.append((pname, gname, f"{secs:.1f} s", name))

    print("\nperson    garment  time      file")
    for r in rows:
        print(f"{r[0]:<9} {r[1]:<8} {r[2]:<9} {r[3]}")
    print(f"\nall in {OUT}")


if __name__ == "__main__":
    main()
