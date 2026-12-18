#!/usr/bin/env bash
# Product Shoot try-on, stage 0 (a server trial, no app UI yet): FASHN VTON v1.5 in its own venv, its weights
# (try-on model about 2 GB, DWPose, the human parser) and one test run on FASHN's own example pictures.
# Run as the user the workers run as (gpu). Safe to re-run.
#   ./scripts/install-fashn-vton.sh
# Then: /data/venvs/fashn-vton/bin/python scripts/check-tryon.py   (see its --help)
#
# Licence: Apache-2.0 (code and weights); the human parser has its own terms. Test mode only for now, like
# FaceFusion and Seed-VC: a separate program, not part of the app.
set -euo pipefail

VENVS="${AUDIO_VENVS_DIR:-/data/venvs}"
VENV="$VENVS/fashn-vton"
SRC="${FASHN_VTON_REPO:-/data/apps/fashn-vton-1.5}"
# no tags upstream yet; pin a commit with FASHN_VTON_REF once we keep it
REF="${FASHN_VTON_REF:-main}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# sudo resets PATH, and install-server.sh puts uv in ~/.local/bin
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
command -v uv >/dev/null || { echo "uv is missing (scripts/install-server.sh installs it)"; exit 1; }
command -v git >/dev/null || { echo "git is missing"; exit 1; }

if [[ ! -d $SRC/.git ]]; then
  echo "==> cloning FASHN VTON v1.5"
  mkdir -p "$(dirname "$SRC")"
  git clone https://github.com/fashn-AI/fashn-vton-1.5.git "$SRC"
fi
git -C "$SRC" fetch --quiet origin
git -C "$SRC" checkout --quiet "$REF"
[[ $REF == main ]] && git -C "$SRC" pull --quiet --ff-only origin main
echo "    fashn-vton at $(git -C "$SRC" rev-parse --short HEAD)"

if [[ ! -x $VENV/bin/python ]]; then
  echo "==> venv (Python 3.12)"
  uv venv --python 3.12 "$VENV"
fi
PY="$VENV/bin/python"

echo "==> package and requirements (torch + CUDA wheels, a few GB the first time)"
uv pip install --python "$PY" -e "$SRC"
# onnxruntime-gpu runs DWPose; the extras bring CUDA/cuDNN as wheels so the box's own CUDA doesn't matter
ort=$("$PY" -c 'import importlib.metadata as m; print(m.version("onnxruntime-gpu"))')
uv pip install --python "$PY" "onnxruntime-gpu[cuda,cudnn]==$ort"
nv_libs=$("$PY" -c 'import glob, os, sysconfig; print(":".join(sorted(glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "lib")))))')
export LD_LIBRARY_PATH="$nv_libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
"$PY" -c 'import torch, onnxruntime as o; print("    torch", torch.__version__, "cuda", torch.cuda.is_available(), "| onnxruntime", o.__version__, o.get_available_providers())'

echo "==> weights"
if [[ ! -f $SRC/weights/model.safetensors ]]; then
  (cd "$SRC" && "$PY" scripts/download_weights.py --weights-dir ./weights)
fi
ls -la "$SRC/weights" "$SRC/weights/dwpose"

env_file="$ROOT/.env"
envval() { grep -E "^$1=" "$env_file" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"'"'" || true; }
gpu="${GPU:-$(envval AUDIO_GPU_VIDEO)}"
gpu="${gpu:-1}"

echo "==> test try-on on GPU $gpu (FASHN's example pictures)"
# ComfyUI keeps its models on the card; ask both to let go first (the app reloads them when needed)
for url in http://127.0.0.1:8188 http://127.0.0.1:8189; do
  curl -fsS -m 20 -X POST -H 'Content-Type: application/json' -d '{"unload_models":true,"free_memory":true}' "$url/free" >/dev/null \
    && echo "    asked $url to free its GPU memory" || echo "    $url/free failed; carrying on"
done
sleep 3
out="${TRIAL_DIR:-/data/apps/ComfyUI/output/mixai-trial}/tryon/fashn-example"
mkdir -p "$out"
start=$(date +%s)
(cd "$SRC" && CUDA_VISIBLE_DEVICES="$gpu" "$PY" examples/basic_inference.py --weights-dir ./weights \
  --person-image examples/data/model.webp --garment-image examples/data/garment.webp --category tops \
  --output-dir "$out")
echo "    done in $(( $(date +%s) - start )) s (first run includes loading): $out"
ls -la "$out"
