#!/usr/bin/env bash
# setup_env.sh — create the B1 venv + download models on the OFFLOAD disk.
# WHAT: python3.14 venv at $ROOT/venv; models into $ROOT/models; pip installs:
#       vosk faster-whisper sherpa-onnx onnxruntime moonshine-voice.
# WHY:  B1 benchmark runs fully on the offload disk: NO system installs, NO root,
#       Strata (GPU server) untouched; ASR threads pinned by the bench scripts.
# NETWORK: YES — pip + model downloads (this header is the disclosure).
# CHANGES: $ROOT only. Idempotent (skips existing venv/downloads).
# VERIFY: ends with "SETUP OK" + engine import report.
# ROLLBACK: rm -rf $ROOT (offload-only; nothing outside it is touched).
# RISK: low. ~1.5–3 GB downloads depending on selections.
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }
ROOT="${VOICECTL_OFFLOAD:-/run/media/<user>/offload/voicectl}"
mkdir -p "$ROOT/models" "$ROOT/cache"
export HF_HOME="$ROOT/cache/hf" XDG_CACHE_HOME="$ROOT/cache"

PY="$(command -v python3.14 || command -v python3)"
log "python: $PY ($($PY -V 2>&1))"
[ -d "$ROOT/venv" ] || "$PY" -m venv "$ROOT/venv"
source "$ROOT/venv/bin/activate"
pip -q install --upgrade pip >/dev/null

PKGS="vosk faster-whisper sherpa-onnx onnxruntime moonshine-voice"
FAILED=""
for p in $PKGS; do
  log "pip install $p"
  pip -q install "$p" || FAILED="$FAILED $p"
done

dl() { # dl URL DEST — idempotent curl to file
  local url="$1" dest="$2"
  [ -s "$dest" ] && { log "skip (exists): $(basename "$dest")"; return 0; }
  log "download: $url"
  curl -fL --retry 3 -o "$dest.part" "$url" && mv "$dest.part" "$dest"
}

# Vosk small-en-us (Apache-2.0)
VOSK_URL="${VOSK_URL:-https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip}"
dl "$VOSK_URL" "$ROOT/models/vosk-small-en-us.zip"
[ -d "$ROOT/models/vosk-model-small-en-us-0.15" ] || unzip -q "$ROOT/models/vosk-small-en-us.zip" -d "$ROOT/models"


# (override with KWS_URL if the asset moves)
KWS_URL="${KWS_URL:-https://github.com/k2-fsa/sherpa-onnx/releases/download/keyword-spotting-models/sherpa-onnx-kws-zipformer-wenetsmall-123M-2023-01-01.tar.bz2}"
KWS_DIR="$ROOT/models/sherpa-onnx-kws-zipformer-wenetsmall-123M-2023-01-01"
if [ ! -d "$KWS_DIR" ]; then
  dl "$KWS_URL" "$ROOT/models/kws-zipformer.tar.bz2" && \
    tar -xjf "$ROOT/models/kws-zipformer.tar.bz2" -C "$ROOT/models" || \
    log "WARN: KWS model fetch/extract failed — set KWS_URL from the sherpa-onnx model zoo and re-run"
fi

# Parakeet TDT 0.6B v3 int8 (sherpa-onnx export) — model zoo asset names move; set PARAKEET_URL.
PARAKEET_URL="${PARAKEET_URL:-https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-parakeet-tdt-0.6b-v3-int8-2025-06-11.tar.bz2}"
PARAKEET_DIR="$(ls -d "$ROOT"/models/sherpa-onnx-parakeet* 2>/dev/null | head -1 || true)"
if [ -z "$PARAKEET_DIR" ]; then
  dl "$PARAKEET_URL" "$ROOT/models/parakeet-tdt-v3-int8.tar.bz2" && \
    tar -xjf "$ROOT/models/parakeet-tdt-v3-int8.tar.bz2" -C "$ROOT/models" || \
    log "WARN: Parakeet download failed — set PARAKEET_URL from the sherpa-onnx model zoo and re-run"
fi
log "preloading whisper large-v3-turbo (CTranslate2 int8) via HF…"
python - <<'PYEOF' || log "WARN: whisper preload failed — first bench run will retry"
from faster_whisper import WhisperModel
WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo", device="cpu", compute_type="int8")
print("whisper preload OK")
PYEOF

log "engine import report:"
python - <<'PYEOF'
import importlib
for m in ("vosk","faster_whisper","sherpa_onnx","onnxruntime","moonshine_voice"):
    try:
        importlib.import_module(m); print(f"  {m}: OK")
    except Exception as e:
        print(f"  {m}: MISSING ({e.__class__.__name__})")
PYEOF
[ -z "$FAILED" ] && echo "SETUP OK" || { echo "SETUP OK (with failures:$FAILED)"; exit 1; }
