#!/usr/bin/env bash
# ============================================================
# setup_env.sh — B1 host setup: venv + ASR deps, models NOT downloaded here.
# WHAT: python venv at $REPO/.venv (host interpreter); pip install of the EXACT
#       pinned versions in scripts/requirements.txt (validated 2026-11-23 venv),
#       always via "$VP" -m pip with a guard that pip resolves inside the venv.
#       Then verify every B1 model is pre-staged on offload and print an engine
#       import report.
# WHY:  the venv must be created ON THE HOST — it binds to the host python and the
#       host path (/home/user/...); the multi-GB model weights were pre-staged by
#       fetch_models.sh (2026-11-22 container run), so the only network step left
#       is pip (~150 MB of wheels).
# NETWORK: YES — pip only.
# CHANGES: $REPO/.venv only. Idempotent (existing venv kept, pip skips satisfied).
# VERIFY: prints "SETUP OK" + import report + model presence list.
# ROLLBACK: rm -rf "$REPO/.venv"  (models live outside the repo, untouched)
# RISK: low
# ============================================================
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Offload root. Host path is under agent-models; the container bind shows the same
# dir as /offload/voicectl (the bind omits the agent-models/ segment).
OFFLOAD="${VOICECTL_OFFLOAD:-/run/media/<user>/offload/agent-models/voicectl}"
[ -d /offload/voicectl ] && [ ! -d /run/media/<user>/offload ] && OFFLOAD=/offload/voicectl

PY="${VOICECTL_PY:-$(command -v python3.14 || command -v python3)}"
log "python:  $PY ($($PY -V 2>&1))"
log "offload: $OFFLOAD"

# The tray backend needs the SYSTEM gi/AppIndicator typelibs (python3-gobject,
# libappindicator-gtk3 on the host), which a plain venv cannot see. Create with
# --system-site-packages; an existing plain venv is renamed aside (never deleted)
# and rebuilt.
if [ -d "$REPO/.venv" ] && ! grep -q "include-system-site-packages = true" "$REPO/.venv/pyvenv.cfg" 2>/dev/null; then
  log "existing venv lacks system-site-packages (tray needs gi) — renaming aside + rebuilding"
  mv "$REPO/.venv" "$REPO/.venv.bak-$(date +%Y%m%d-%H%M%S)"
fi
[ -d "$REPO/.venv" ] || "$PY" -m venv --system-site-packages "$REPO/.venv"
VP="$REPO/.venv/bin/python"
# Guard, and the lesson of 2026-11-22: NEVER a bare `pip` — every pip call below
# is "$VP" -m pip, and we assert pip would install INSIDE this venv before the
# first install. (The old loop ran bare `pip` after `source activate`; on the
# host it produced ~/.local pollution and pulled UNPINNED latest versions —
# sherpa-onnx 2.0.3 where the bench validated 2.0.1.)
PIPLOC="$("$VP" -m pip --version 2>/dev/null | sed -E 's#.* from (.*) \(python .*#\1#')"
case "$PIPLOC" in
  "$REPO/.venv"*) : ;;
  *) log "FATAL: venv pip resolves to '$PIPLOC', not '$REPO/.venv' — refusing to install"; exit 1 ;;
esac
log "pip target: $PIPLOC"
# PYTHONNOUSERSITE=1 for EVERY pip call in this script. Python docs
# (library/site.html, ENABLE_USER_SITE): "True means that it is enabled and
# was added to sys.path. False means that it was disabled by user request
# (with -s or PYTHONNOUSERSITE)". A --system-site-packages venv keeps
# ~/.local/.../site-packages on sys.path, and pip's "Requirement already
# satisfied" check consults sys.path — so without this pip can answer
# "already satisfied in /home/user/.local/..." and skip installing the pin INTO
# the venv (host incident 2026-11-23: 13 packages stranded in user-site, then
# --clean removed it and the venv was missing them). Hidden user-site, the
# venv must carry every pin itself.
export PYTHONNOUSERSITE=1
"$VP" -m pip install -q --upgrade pip

mkdir -p "$REPO/tests/bench/results"
MISS=""
if ! "$VP" -m pip install -r "$REPO/scripts/requirements.txt" 2>"$REPO/tests/bench/results/pip_err.log"; then
  log "pip install FAILED (versions are pinned in scripts/requirements.txt):"
  tail -5 "$REPO/tests/bench/results/pip_err.log" >&2
  MISS=" packages"
fi

log "model presence ($OFFLOAD):"
MISSING=""
check() { # check LABEL PATH
  if [ -e "$2" ]; then log "  ok: $1"; else log "  MISSING: $1 ($2)"; MISSING="$MISSING $1"; fi
}
check "vosk small en"            "$OFFLOAD/models/vosk-model-small-en-us-0.15"
check "kws gigaspeech"           "$OFFLOAD/models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
check "parakeet tdt v3 (multi)"  "$OFFLOAD/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
check "parakeet unified en"      "$OFFLOAD/models/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming"
check "whisper turbo (hf cache)" "$OFFLOAD/cache/hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"
check "moonshine cache"          "$OFFLOAD/cache/moonshine_voice/download.moonshine.ai/model/small-streaming-en/quantized_26_11_02"

log "engine import report:"
"$VP" - <<'PYEOF'
import importlib
for m in ("vosk","faster_whisper","sherpa_onnx","onnxruntime","moonshine_voice"):
    try:
        importlib.import_module(m); print(f"  {m}: OK")
    except Exception as e:
        print(f"  {m}: MISSING ({e.__class__.__name__})")
PYEOF

if [ -z "$MISS$MISSING" ]; then echo "SETUP OK";
else echo "SETUP INCOMPLETE — run fetch_models.sh first, then re-run this. Missing:$MISS$MISSING"; exit 1; fi
