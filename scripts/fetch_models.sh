#!/usr/bin/env bash
# ============================================================
# fetch_models.sh — pre-stage every B1 model + cache under the models root.
# WHAT: stages into $ROOT (models_dir(), see stt/engines.py): vosk small-en-us, sherpa-onnx
#       KWS (gigaspeech 3.3M), parakeet-tdt-0.6b-v3-int8 (25 European langs),
#       parakeet-unified-en-0.6b-int8 (English), whisper large-v3-turbo (HF cache),
#       moonshine streaming small + medium (via the moonshine-voice package),
#       silero-vad v5 (vad.py model, DESIGN.md pipeline 1).
# WHY:  keeps the multi-GB downloads out of the host setup step and out of the
#       bench runs. Path note: $ROOT comes from
#       `python -m linux_voice_access.stt --print-models-dir` — the one resolver
#       ([stt].models_dir in linux-voice-access.toml, else <repo>/models in a
#       checkout, else $XDG_DATA_HOME; $LINUX_VOICE_ACCESS_MODELS overrides all
#       for guests/CI). The script and the daemon can never disagree. Idempotent.
# NETWORK: YES — github.com releases, huggingface.co, download.moonshine.ai
#       (~5 GB total on first run; production-only subset: VS-115)
# CHANGES: $ROOT/models and $ROOT/cache only, plus models/SHA256SUMS when
#       LINUX_VOICE_ACCESS_BLESS_SUMS=1. Nothing else; no system state.
# VERIFY: each download is sha256-checked against models/SHA256SUMS
#       (scripts/model_sums.py) BEFORE the atomic rename: ok -> one "sum ok" line;
#       mismatch -> the .part is deleted, a loud ERROR names the file and both
#       digest prefixes, the run aborts, nothing is published; no pin line -> WARN
#       naming the file, proceed. Re-bless a reviewed download the way the
#       command map is re-audited: LINUX_VOICE_ACCESS_BLESS_SUMS=1 ./scripts/fetch_models.sh
#       (rewrites that target's line in models/SHA256SUMS). NOT pinned here: the
#       whisper (HF hub) and moonshine loads are downloaded by their loader
#       libraries, not by dl(), so they are out of this audit's scope.
#       Prints "FETCH OK" + a per-model size list.
# ROLLBACK: rm -rf "$ROOT"  (weights only; no repo or system state touched)
# RISK: low
# ============================================================
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # the checkout
SYSPY="$(command -v python3.14 || command -v python3)"   # model_sums.py is stdlib-only
# One source of truth for $ROOT: the resolver behind the stt CLI (venv python
# when the repo venv exists — the CLI import chain needs numpy).
PYCLI="$REPO/.venv/bin/python"; [ -x "$PYCLI" ] || PYCLI="$SYSPY"
ROOT="$(PYTHONPATH="$REPO/src" "$PYCLI" -m linux_voice_access.stt --print-models-dir)"
mkdir -p "$ROOT/models" "$ROOT/cache/hf"
export HF_HOME="$ROOT/cache/hf" XDG_CACHE_HOME="$ROOT/cache"
log "root: $ROOT"
SUMS="$REPO/models/SHA256SUMS"   # the download audit file

bless() { # bless FILE — record FILE's sha256 in $SUMS under its published name
  local target="$1" name line tmp
  name="$(basename "$target" .part)"   # the key dl() verifies against
  line="$(sha256sum -- "$target")"
  line="${line%% *}  $name"            # sha256sum prints the path as given
  tmp="$SUMS.tmp.$$"
  awk -v entry="$line" -v name="$name" \
    '/^[[:space:]]*#/ || NF != 2 { print; next }
     $2 == name            { print entry; seen = 1; next }
                           { print }
     END { if (!seen) print entry }' "$SUMS" > "$tmp" && mv "$tmp" "$SUMS"
  log "blessed: $line"
}

dl() { # dl URL DEST — idempotent curl, sha256-verified before the rename
  local url="$1" dest="$2" out rc=0
  [ -s "$dest" ] && { log "skip (exists): $(basename "$dest")"; return 0; }
  log "download: $url"
  curl -fL --retry 3 -o "$dest.part" "$url" || return 1
  if [ "${LINUX_VOICE_ACCESS_BLESS_SUMS:-}" = 1 ]; then
    bless "$dest.part"   # trusted fetch: record the line, no check this run
  else
    out="$("$SYSPY" "$REPO/scripts/model_sums.py" "$SUMS" "$dest.part" 2>&1)" || rc=$?
    case "$rc" in
      0) log "sum ok: $(basename "$dest")" ;;
      3) log "WARN: $out — unverified; bless once reviewed: LINUX_VOICE_ACCESS_BLESS_SUMS=1 $0" ;;
      *) rm -f "$dest.part"
         echo "ERROR: $out — $dest.part deleted, nothing published" >&2
         exit 1 ;;
    esac
  fi
  mv "$dest.part" "$dest"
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
# KWS asset lives under its own tag: upstream moved
# sherpa-onnx-kws-zipformer-gigaspeech-3.3M-* out of asr-models, which now 404s.
K=https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models
log "silero vad v5 -> models/silero_vad.onnx (idempotent)"
# v5 per DESIGN.md pipeline 1; canonical URL from k2-fsa.github.io VAD docs table.
# Saved as silero_vad.onnx — the filename vad.py loads from $ROOT/models/.
dl https://github.com/snakers4/silero-vad/raw/refs/tags/v5.0/files/silero_vad.onnx \
   "$ROOT/models/silero_vad.onnx"
unpacked https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip vosk-model-small-en-us-0.15
unpacked $K/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01
unpacked $M/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2 sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8
unpacked $M/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming.tar.bz2 sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming

# The two HF/CDN models need their loader libraries; use the bench venv if present,
# else a small tooling venv inside the models cache.
PYBIN="$REPO/.venv/bin/python"
[ -x "$PYBIN" ] || PYBIN="$ROOT/cache/tool-venv/bin/python"
if [ ! -x "$PYBIN" ]; then
  log "no bench venv — making tool venv for model preload"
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

log "moonshine streaming small + medium -> models cache (idempotent)"
"$PYBIN" - <<'PY' || log "WARN: moonshine preload failed — re-run this script"
import os
from pathlib import Path
from moonshine_voice import get_model_for_language, ModelArch
root = Path(os.environ["XDG_CACHE_HOME"]) / "moonshine_voice"
for arch in (ModelArch.SMALL_STREAMING, ModelArch.MEDIUM_STREAMING):
    print("staged:", get_model_for_language("en", arch, cache_root=root)[0])
PY

log "parakeet-ctc-1.1b-int8 (English, 1.1B) -> models dir (idempotent)"
# MODELS_DEST, not LINUX_VOICE_ACCESS_MODELS: the latter is the resolver's own
# env override and must not be repurposed here; the target sits under $ROOT/models
# like every other staged model dir.
MODELS_DEST="$ROOT/models" "$PYBIN" - <<'PY' || log "WARN: parakeet-1.1b preload failed — re-run this script"
import os
from huggingface_hub import snapshot_download
p = snapshot_download("runanywhere/sherpa-onnx-nemo-parakeet-ctc-1.1b-int8",
                      local_dir=os.path.join(os.environ["MODELS_DEST"],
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
