#!/usr/bin/env bash
# setup.sh — prepares this checkout to run (user part, never sudo). The
# daemon itself stays in this folder, never copied elsewhere. Three things do
# land outside it: the panel widget (~/.local/share/plasma/plasmoids/), the
# Pause shortcut entry (~/.local/share/applications/), and the model weights
# — in models/ inside this checkout by default; see [stt].models_dir and
# $LINUX_VOICE_ACCESS_MODELS for other locations.
# System part first (distro packages + uinput rule): sudo ./install-deps.sh
# Safe to rerun: every step reports its own state; reruns finish what is left.
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$(id -u)" -eq 0 ]; then echo "run ./setup.sh as your normal user (no sudo)." >&2; exit 1; fi

MISSING=""
command -v pw-record >/dev/null || MISSING="$MISSING pw-record"
command -v qdbus >/dev/null || command -v qdbus-qt6 >/dev/null || MISSING="$MISSING qdbus"
command -v wl-copy >/dev/null || MISSING="$MISSING wl-clipboard"
[ -w /dev/uinput ] || MISSING="$MISSING /dev/uinput"
if [ -n "$MISSING" ]; then
  echo "missing:$MISSING"
  echo "nothing was changed."
  echo "fix: sudo ./install-deps.sh    then    ./setup.sh"
  exit 1
fi

PY="${LINUX_VOICE_ACCESS_PY:-$(command -v python3.14 || command -v python3)}"
if ! "$PY" -c 'import sys; raise SystemExit(sys.version_info[:2] < (3, 14))' 2>/dev/null; then
  echo "python 3.14 or newer is required (found: $("$PY" -V 2>&1))."
  . /etc/os-release
  case "${ID:-} ${ID_LIKE:-}" in
    *ubuntu* | *debian*)
      echo "No apt package ships 3.14: get it from the deadsnakes PPA (Ubuntu) or with"
      echo "uv, pyenv or conda, then rerun:  LINUX_VOICE_ACCESS_PY=python3.14 ./setup.sh" ;;
    *)
      echo "install python 3.14 (README prerequisites), then rerun ./setup.sh." ;;
  esac
  exit 1
fi

# The first pass builds the venv + pinned deps — fetch_models.sh needs them for
# its resolver. Its model gate reports the not-yet-fetched weights; the second
# pass after fetch_models.sh is the real check.
./scripts/setup_env.sh || true
./scripts/fetch_models.sh
./scripts/setup_env.sh

if ! command -v kdotool >/dev/null; then
  command -v cargo >/dev/null || {
    echo "kdotool missing and no cargo: install rust (see README) or the distro"
    echo "package (sudo ./install-deps.sh), then rerun ./setup.sh."
    exit 1
  }
  cargo install kdotool
fi

diff -rq plasmoid "${XDG_DATA_HOME:-$HOME/.local/share}/plasma/plasmoids/org.linuxvoiceaccess.status" >/dev/null 2>&1 \
  || ./scripts/install-plasmoid.sh
./scripts/install-toggle-shortcut.sh

echo
echo "setup done."
echo "start the daemon:  ./run"
echo 'add the widget: right-click the panel -> Add Widgets -> "Linux Voice Access"'
echo "Pause key pauses and resumes listening."
