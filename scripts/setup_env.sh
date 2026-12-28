#!/usr/bin/env bash
# ============================================================
# setup_env.sh — B1 host setup: venv + ASR deps, models NOT downloaded here.
# WHAT: python venv at $REPO/.venv (host interpreter); pip install of the EXACT
#       pinned versions in requirements.txt (validated production venv;
#       optional whisper engine + bench/research stack: requirements-bench.txt),
#       always via "$VP" -m pip with a guard that pip resolves inside the venv.
#       Then verify the models the resolved profile requires (the same resolver
#       list fetch_models.sh stages) are present under the models root and print
#       an engine import report.
# WHY:  the venv must be created ON THE HOST — it binds to the host python and the
#       host path (/home/<user>/...); the multi-GB model weights were pre-staged by
#       fetch_models.sh, so the only network step left
#       is pip (~150 MB of wheels).
# NETWORK: YES — pip only.
# CHANGES: $REPO/.venv only. Idempotent (existing venv kept, pip skips satisfied).
# VERIFY: prints "SETUP OK" + import report + model presence list.
# ROLLBACK: rm -rf "$REPO/.venv"  (staged weights in the models root untouched)
# RISK: low
# ============================================================
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PY="${LINUX_VOICE_ACCESS_PY:-$(command -v python3.14 || command -v python3)}"
log "python:  $PY ($($PY -V 2>&1))"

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
# Guard: NEVER a bare `pip` — every pip call below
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
# "already satisfied in /home/<user>/.local/..." and skip installing the pin INTO
# the venv (13 packages stranded in user-site once, then
# --clean removed it and the venv was missing them). Hidden user-site, the
# venv must carry every pin itself.
export PYTHONNOUSERSITE=1
"$VP" -m pip install -q --upgrade pip

mkdir -p "$REPO/tests/bench/results"
MISS=""
if ! "$VP" -m pip install -r "$REPO/requirements.txt" 2>"$REPO/tests/bench/results/pip_err.log"; then
  log "pip install FAILED (versions are pinned in requirements.txt):"
  tail -5 "$REPO/tests/bench/results/pip_err.log" >&2
  MISS=" packages"
fi
# Test-gate toolchain (pytest, debugpy, radon, vulture): part of setup,
# never installed by a test run.

if ! "$VP" -m pip install -r "$REPO/requirements-test.txt" 2>>"$REPO/tests/bench/results/pip_err.log"; then
  log "pip install FAILED (versions are pinned in requirements-test.txt):"
  tail -5 "$REPO/tests/bench/results/pip_err.log" >&2
  MISS=" packages"
fi

# Models root: the resolver behind the stt CLI, the one source of truth
# ([stt].models_dir, else <repo>/models, else $XDG_DATA_HOME; env overrides).
MODELS="$(PYTHONPATH="$REPO/src" "$VP" -m linux_voice_access.stt --print-models-dir)"
log "models root: $MODELS"
log "model presence ($MODELS):"
# The required set comes from the same resolver call fetch_models.sh stages by,
# so this gate verifies exactly what the configured profile needs.
PLAN="$(PYTHONPATH="$REPO/src" "$VP" -m linux_voice_access.stt --print-required-models \
        | sed 's/^model://' | tr '\n' ' ')" \
  || { echo "ERROR: the model resolver failed (see the lines above)" >&2; exit 1; }
[ -n "$PLAN" ] || { echo "ERROR: the model resolver printed no model keys" >&2; exit 1; }
# fetch key -> path under the models root; mirrors the check_<key> gates in
# scripts/fetch_models.sh — keep the two in sync when a model moves.
model_rel() {
  case "$1" in
    silero-vad) echo "models/silero_vad.onnx" ;;
    vosk-small-en) echo "models/vosk-model-small-en-us-0.15" ;;
    parakeet-unified-en) echo "models/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming" ;;
    whisper-large-v3-turbo) echo "cache/hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" ;;
    parakeet-tdt-v3) echo "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" ;;
    parakeet-ctc-1.1b) echo "models/sherpa-onnx-nemo-parakeet-ctc-1.1b-int8" ;;
    moonshine-streaming) echo "cache/moonshine_voice" ;;
    kws-gigaspeech) echo "models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01" ;;
    *) return 1 ;;
  esac
}
MISSING=""
check() { # check LABEL PATH
  if [ -e "$2" ]; then log "  ok: $1"; else log "  MISSING: $1 ($2)"; MISSING="$MISSING $1"; fi
}
for key in $PLAN; do
  if rel="$(model_rel "$key")"; then
    check "$key" "$MODELS/$rel"
  else
    log "  no presence rule for key $key"; MISSING="$MISSING $key"
  fi
done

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
