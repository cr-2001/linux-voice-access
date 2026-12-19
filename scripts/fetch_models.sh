#!/usr/bin/env bash
# ============================================================
# fetch_models.sh — stage the models the CONFIGURED profile needs under the
# models root; --all stages the full research corpus too (VS-115).
# WHAT: default plan = the keys `python -m linux_voice_access.stt
#       --print-required-models` prints for the resolved [stt] config (incl.
#       the .local overlay / $LINUX_VOICE_ACCESS_CONFIG — the loader chain,
#       never re-implemented here): silero-vad (vad.py, every pipeline),
#       vosk-small-en (the command gate decodes with vosk under EVERY engine,
#       daemon.make_command_gate), plus the dictation engine's own asset —
#       parakeet-unified-en (default), whisper-large-v3-turbo, or the same
#       vosk asset when engine=vosk.
#       --all stages every asset: the default set plus parakeet-tdt-v3,
#       parakeet-ctc-1.1b, moonshine-streaming, kws-gigaspeech.
#       --dry-run prints the plan ("stage: X" / "skip (bench-only): X") and
#       exits before any mkdir or download. Paths stage into $ROOT
#       (models_dir(), see stt/engines.py); $ROOT comes from
#       `python -m linux_voice_access.stt --print-models-dir` — the one
#       resolver ([stt].models_dir in linux-voice-access.toml, else <repo>/models
#       in a checkout, else $XDG_DATA_HOME; $LINUX_VOICE_ACCESS_MODELS overrides
#       all for guests/CI). The script and the daemon can never disagree.
#       Idempotent.
# WHY:  keeps the multi-GB downloads out of the host setup step and out of the
#       bench runs; the default fetch no longer drags the bench-only and
#       rejected models along.
# NETWORK: YES — github.com releases, huggingface.co, download.moonshine.ai,
#       alphacephei.com. Default plan ~700 MB on the shipped parakeet config,
#       ~70 MB on engine=vosk, ~1.7 GB on engine=whisper; --all ~5 GB.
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

ALL=0 DRY=0
for arg in "$@"; do
  case "$arg" in
    --all) ALL=1 ;;
    --dry-run) DRY=1 ;;
    *) echo "usage: $0 [--all] [--dry-run]" >&2; exit 2 ;;
  esac
done

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # the checkout
SYSPY="$(command -v python3.14 || command -v python3)"   # model_sums.py is stdlib-only
# One source of truth for $ROOT: the resolver behind the stt CLI (venv python
# when the repo venv exists — the CLI import chain needs numpy).
PYCLI="$REPO/.venv/bin/python"; [ -x "$PYCLI" ] || PYCLI="$SYSPY"
ROOT="$(PYTHONPATH="$REPO/src" "$PYCLI" -m linux_voice_access.stt --print-models-dir)"
log "root: $ROOT"
SUMS="$REPO/models/SHA256SUMS"   # the download audit file

# Every asset the script can stage, in stage order. The names are the fetch
# keys of stt/engines.py (EngineSpec.fetch_key + VAD_FETCH_KEY); the bench
# keys (tdt, ctc, moonshine, kws) have no registry row — rejected or
# out-of-scope models staged for bench use only.
ALL_KEYS="silero-vad vosk-small-en parakeet-unified-en whisper-large-v3-turbo parakeet-tdt-v3 parakeet-ctc-1.1b moonshine-streaming kws-gigaspeech"

if [ "$ALL" = 1 ]; then
  PLAN="$ALL_KEYS"
else
  # The config chain (LINUX_VOICE_ACCESS_CONFIG, repo TOML, .local overlay) is
  # resolved by the resolver above — bash passes the env through, nothing else.
  PLAN="$(PYTHONPATH="$REPO/src" "$PYCLI" -m linux_voice_access.stt --print-required-models \
          | sed 's/^model://' | tr '\n' ' ')" \
    || { echo "ERROR: the model resolver failed (see the lines above) — nothing staged" >&2; exit 1; }
  [ -n "$PLAN" ] || { echo "ERROR: the model resolver printed no model keys — nothing staged" >&2; exit 1; }
fi
for key in $PLAN; do
  case " $ALL_KEYS " in
    *" $key "*) ;;
    *) echo "ERROR: resolver key $key is not a known asset ($ALL_KEYS) — fix stt/engines.py or this script" >&2; exit 1 ;;
  esac
done

in_plan() { local k; for k in $PLAN; do [ "$k" = "$1" ] && return 0; done; return 1; }

if [ "$DRY" = 1 ]; then
  for key in $ALL_KEYS; do
    if in_plan "$key"; then echo "stage: $key"; else echo "skip (bench-only): $key"; fi
  done
  exit 0
fi

mkdir -p "$ROOT/models" "$ROOT/cache/hf"
export HF_HOME="$ROOT/cache/hf" XDG_CACHE_HOME="$ROOT/cache"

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
ensure_pybin() { # ensure_pybin MODULE — interpreter for loader-managed preloads; a venv only counts
  # if it can import MODULE (a production-only .venv must fall through to the tool venv)
  local need="$1" cand
  for cand in "$REPO/.venv/bin/python" "$PYBIN"; do
    [ -n "$cand" ] && [ -x "$cand" ] || continue
    if "$cand" -c "import $need" 2>/dev/null; then PYBIN="$cand"; return 0; fi
  done
  PYBIN="$ROOT/cache/tool-venv/bin/python"
  if [ ! -x "$PYBIN" ]; then
    log "no venv can import $need — making tool venv for model preload"
    "$SYSPY" -m venv "$ROOT/cache/tool-venv"
    "$ROOT/cache/tool-venv/bin/pip" -q install faster-whisper moonshine-voice
  fi
  "$PYBIN" -c "import $need" 2>/dev/null || { log "ERROR: tool venv cannot import $need"; return 1; }
}

M=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
# KWS asset lives under its own tag: upstream moved
# sherpa-onnx-kws-zipformer-gigaspeech-3.3M-* out of asr-models, which now 404s.
K=https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models

# One stage_<key> per fetch key; the names are the keys with - and . -> _.

stage_silero_vad() {
  # v5 per DESIGN.md pipeline 1; canonical URL from k2-fsa.github.io VAD docs table.
  # Saved as silero_vad.onnx — the filename vad.py loads from $ROOT/models/.
  dl https://github.com/snakers4/silero-vad/raw/refs/tags/v5.0/files/silero_vad.onnx \
     "$ROOT/models/silero_vad.onnx"
}
stage_vosk_small_en() {
  unpacked https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip vosk-model-small-en-us-0.15
}
stage_parakeet_unified_en() {
  unpacked $M/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming.tar.bz2 sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming
}
stage_whisper_large_v3_turbo() {
  log "whisper large-v3-turbo -> HF cache (idempotent)"
  ensure_pybin faster_whisper
  "$PYBIN" - <<'PY' || log "WARN: whisper preload failed — re-run this script"
from faster_whisper import WhisperModel
WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo", device="cpu",
             compute_type="int8", local_files_only=False)
print("whisper staged")
PY
}
stage_parakeet_tdt_v3() {
  unpacked $M/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2 sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8
}
stage_parakeet_ctc_1_1b() {
  log "parakeet-ctc-1.1b-int8 (English, 1.1B) -> models dir (idempotent)"
  ensure_pybin huggingface_hub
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
}
stage_moonshine_streaming() {
  log "moonshine streaming small + medium -> models cache (idempotent)"
  ensure_pybin moonshine_voice
  "$PYBIN" - <<'PY' || log "WARN: moonshine preload failed — re-run this script"
import os
from pathlib import Path
from moonshine_voice import get_model_for_language, ModelArch
root = Path(os.environ["XDG_CACHE_HOME"]) / "moonshine_voice"
for arch in (ModelArch.SMALL_STREAMING, ModelArch.MEDIUM_STREAMING):
    print("staged:", get_model_for_language("en", arch, cache_root=root)[0])
PY
}
stage_kws_gigaspeech() {
  unpacked $K/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01
}

for key in $ALL_KEYS; do
  in_plan "$key" || continue
  log "stage: $key"
  "stage_${key//[-.]/_}"
done

log "staged sizes:"
# || true: a partial plan has no moonshine/tool-venv cache dirs, and du's
# exit status on absent arguments is not this list's business.
du -sh "$ROOT"/models/*/ "$ROOT"/cache/hf "$ROOT"/cache/moonshine_voice 2>/dev/null | sed 's/^/  /' || true

# One check_<key> per fetch key: the completeness gate judges exactly the
# staged plan — a bench-only asset that was never planned is not missing.
check_silero_vad() { [ -f "$ROOT/models/silero_vad.onnx" ]; }
check_vosk_small_en() { [ -d "$ROOT/models/vosk-model-small-en-us-0.15" ]; }
check_parakeet_unified_en() { [ -d "$ROOT/models/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming" ]; }
check_whisper_large_v3_turbo() { [ -d "$ROOT/cache/hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" ]; }
check_parakeet_tdt_v3() { [ -d "$ROOT/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" ]; }
check_parakeet_ctc_1_1b() { [ -d "$ROOT/models/sherpa-onnx-nemo-parakeet-ctc-1.1b-int8" ]; }
check_moonshine_streaming() { [ -d "$ROOT/cache/moonshine_voice" ]; }
check_kws_gigaspeech() { [ -d "$ROOT/models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01" ]; }

MISS=""
for key in $PLAN; do
  "check_${key//[-.]/_}" || MISS="$MISS $key"
done
[ -n "$MISS" ] && { echo "FETCH INCOMPLETE:$MISS"; exit 1; }
echo FETCH OK
