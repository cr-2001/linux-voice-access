#!/usr/bin/env bash
# b0_hostfacts.sh — B0 read-only host fact collection for linux_voice_access.
# WHAT: one-shot read-only probe of everything B1 assumptions depend on:
#       session type, injection tooling presence, PipeWire mic sources, AT-SPI
#       registry, Qt a11y env, uinput state, python versions.
# WHY:  design invariants must be measured on the real box, not assumed.
# CHANGES: nothing. Pure read.
# VERIFY: stdout is the result; paste it into the repo (tests/bench/results/hostfacts.md).
# RISK: none (read-only).
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

echo "== session =="
echo "XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-unset}"
SID=$(loginctl 2>/dev/null | awk -v u="$(whoami)" '$2==u {print $1; exit}')
[ -n "${SID:-}" ] && loginctl show-session "$SID" -p Type -p Display || echo "loginctl: session not found"

echo "== desktop =="
hostnamectl --static 2>/dev/null || true
echo "KDE: $(qdbus org.kde.KWin /KWin supportInformation 2>/dev/null | head -3 || echo 'qdbus KWin unavailable')"

echo "== injection tooling (dnf presence only) =="
for p in xdotool xclip kdotool wtype ydotool; do
  printf '%-10s %s\n' "$p" "$(command -v "$p" || echo 'NOT INSTALLED')"
done

echo "== pipewire / mic =="
if command -v wpctl >/dev/null; then
  wpctl status 2>/dev/null | sed -n '/Sources/,/^$/p' | head -20 || true
else echo "wpctl NOT INSTALLED"; fi

echo "== kde global shortcuts file =="
ls -l "$HOME/.config/kglobalshortcutsrc" 2>/dev/null || echo "kglobalshortcutsrc missing"

echo "== AT-SPI =="
busctl --user status org.a11y.atspi.Registry 2>/dev/null | head -3 || echo "atspi registry: not running"
echo "QT_ACCESSIBILITY=${QT_ACCESSIBILITY:-unset} QT_LINUX_ACCESSIBILITY_ALWAYS_ON=${QT_LINUX_ACCESSIBILITY_ALWAYS_ON:-unset}"
python3 -c 'import pyatspi; print("pyatspi: OK (system python3)")' 2>/dev/null || echo "pyatspi: NOT INSTALLED (dnf install python3-pyatspi to enable AT-SPI smoke)"

echo "== uinput (Wayland appendix / ydotool readiness) =="
ls -l /dev/uinput 2>/dev/null || echo "/dev/uinput: absent"
echo "groups: $(id -nG)"

echo "== python =="
for p in python3 python3.14; do command -v "$p" >/dev/null && echo "$p -> $($p -V 2>&1)"; done

echo "== models dir =="
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
B0PY="$REPO/.venv/bin/python"; [ -x "$B0PY" ] || B0PY=python3
MODELS_DIR="$(PYTHONPATH="$REPO/src" "$B0PY" -m linux_voice_access.stt --print-models-dir 2>/dev/null)" || MODELS_DIR=""
echo "resolved: ${MODELS_DIR:-<resolver unavailable>}  (LINUX_VOICE_ACCESS_MODELS=${LINUX_VOICE_ACCESS_MODELS:-unset})"
if [ -n "$MODELS_DIR" ]; then
  df -h "$MODELS_DIR" 2>/dev/null || echo "models dir missing: $MODELS_DIR (run scripts/fetch_models.sh)"
fi

log "done — save this output to tests/bench/results/hostfacts.md"
