#!/usr/bin/env bash
# ============================================================
# fetch_models.sh — pre-stage every B1 model + cache on the offload disk.
# WHAT: stages into $ROOT (offload voicectl dir): vosk small-en-us, sherpa-onnx
#       KWS (gigaspeech 3.3M), parakeet-tdt-0.6b-v3-int8 (25 European langs),
#       parakeet-unified-en-0.6b-int8 (English), whisper large-v3-turbo (HF cache),
#       moonshine streaming small + medium (via the moonshine-voice package),
#       silero-vad v5 (vad.py model, DESIGN.md pipeline 1).
# WHY:  keeps the multi-GB downloads out of the host setup step and out of the
#       bench runs. Path note: host /run/media/<user>/offload/agent-models/voicectl is
#       what the container bind exposes as /offload/voicectl (bind omits
#       agent-models/) — this script resolves $ROOT for either side, so it can run
#       from the host OR the container; both land in the same place. Idempotent.
# NETWORK: YES — github.com releases, huggingface.co, download.moonshine.ai
#       (~3.5 GB total on first run).
# CHANGES: $ROOT/models and $ROOT/cache only. Nothing else; no system state.
# VERIFY: prints "FETCH OK" + a per-model size list.
# ROLLBACK: rm -rf "$ROOT"  (weights only; no repo or system state touched)
# RISK: low
# ============================================================
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

if [ -d /run/media/<user>/offload ]; then ROOT="${VOICECTL_OFFLOAD:-/run/media/<user>/offload/agent-models/voicectl}"
else ROOT="${VOICECTL_OFFLOAD:-/offload/voicectl}"; fi
mkdir -p "$ROOT/models" "$ROOT/cache/hf"
export HF_HOME="$ROOT/cache/hf" XDG_CACHE_HOME="$ROOT/cache"
log "root: $ROOT"

dl() { # dl URL DEST — idempotent curl
  local url="$1" dest="$2"
  [ -s "$dest" ] && { log "skip (exists): $(basename "$dest")"; return 0; }
  log "download: $url"
  curl -fL --retry 3 -o "$dest.part" "$url" && mv "$dest.part" "$dest"
}
unpacked() { # unpack ARCHIVE URL MARKER — tar.bz2|zip idempotent by marker dir
  local url="$1" marker="$2" dest="$ROOT/models"
  [ -d "$dest/$marker" ] && { log "skip (exists): $marker"; return 0; }
  local arc="$dest/$(basename "$url")"
  dl "$url" "$arc"
  case "$arc" in *.zip) unzip -q "$arc" -d "$dest" ;; *) tar -xjf "$arc" -C "$dest" ;; esac
  rm -f "$arc"
}

M=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
log "silero vad v5 -> models/silero_vad.onnx (idempotent)"
# v5 per DESIGN.md pipeline 1; canonical URL from k2-fsa.github.io VAD docs table.
# Saved as silero_vad.onnx — the filename vad.py loads from $ROOT/models/.
dl https://github.com/snakers4/silero-vad/raw/refs/tags/v5.0/files/silero_vad.onnx \
   "$ROOT/models/silero_vad.onnx"
unpacked https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip vosk-model-small-en-us-0.15
unpacked $M/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01
unpacked $M/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2 sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8
unpacked $M/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming.tar.bz2 sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming

# The two HF/CDN models need their loader libraries; use the bench venv if present,
# else a small tooling venv inside the offload cache.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # the repo, not offload
PYBIN="$REPO/.venv/bin/python"
[ -x "$PYBIN" ] || PYBIN="$ROOT/cache/tool-venv/bin/python"
if [ ! -x "$PYBIN" ]; then
  log "no bench venv — making tool venv for model preload"
  SYSPY="$(command -v python3.14 || command -v python3)"
  "$SYSPY" -m venv "$ROOT/cache/tool-venv"
  "$ROOT/cache/tool-venv/bin/pip" -q install faster-whisper moonshine-voice
fi

log "whisper large-v3-turbo -> HF cache (idempotent)"
"$PYBIN" - <<'PY' || log "WARN: whisper preload failed — re-run this script"
from faster_whisper import WhisperModel
WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo", device="cpu",
             compute_type="int8", local_files_only=False)
print("whisper staged")
PY

log "moonshine streaming small + medium -> offload cache (idempotent)"
"$PYBIN" - <<'PY' || log "WARN: moonshine preload failed — re-run this script"
import os
from pathlib import Path
from moonshine_voice import get_model_for_language, ModelArch
root = Path(os.environ["XDG_CACHE_HOME"]) / "moonshine_voice"
for arch in (ModelArch.SMALL_STREAMING, ModelArch.MEDIUM_STREAMING):
    print("staged:", get_model_for_language("en", arch, cache_root=root)[0])
PY

log "parakeet-ctc-1.1b-int8 (English, 1.1B) -> models dir (idempotent)"
VOICECTL_MODELS="$M" "$PYBIN" - <<'PY' || log "WARN: parakeet-1.1b preload failed — re-run this script"
import os
from huggingface_hub import snapshot_download
p = snapshot_download("runanywhere/sherpa-onnx-nemo-parakeet-ctc-1.1b-int8",
                      local_dir=os.path.join(os.environ["VOICECTL_MODELS"],
                                             "sherpa-onnx-nemo-parakeet-ctc-1.1b-int8"))
print("staged:", p)
PY

log "staged sizes:"
du -sh "$ROOT"/models/*/ "$ROOT"/cache/hf "$ROOT"/cache/moonshine_voice 2>/dev/null | sed 's/^/  /'
MISS=""
for d in vosk-model-small-en-us-0.15 sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01 \
         sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8 sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming; do
  [ -d "$ROOT/models/$d" ] || MISS="$MISS $d"
done
[ -f "$ROOT/models/silero_vad.onnx" ] || MISS="$MISS silero_vad"
[ -d "$ROOT/cache/moonshine_voice" ] || MISS="$MISS moonshine"
[ -n "$MISS" ] && { echo "FETCH INCOMPLETE:$MISS"; exit 1; }
echo FETCH OK
