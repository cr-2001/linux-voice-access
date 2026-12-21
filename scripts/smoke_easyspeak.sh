#!/usr/bin/env bash
# smoke_easyspeak.sh — B1 side-smoke: what ACTUALLY runs on KDE/X11.
# WHAT: installs easyspeak-linux into an ISOLATED venv in the repo (.venv-easyspeak), starts
#       it, and records observations. Hypothesis (from docs/issues #242, #209,
#       compatibility matrix): clipboard dictation + apps/files/media/wake/toggle work;
#       grid + keystroke commands + browser keypress do NOT (GNOME-only plumbing).
# WHY:  donor decision — how much of EasySpeak runs unmodified on this box.
# NETWORK: yes (pip install easyspeak-linux).
# CHANGES: $REPO/.venv-easyspeak only. No system installs.
# VERIFY: fill results/easyspeak-x11.md matrix (rows: wake, toggle, dictation, apps,
#         media, grid, keystrokes, browser) with WORKS/PARTIAL/BROKEN + notes.
# ROLLBACK: rm -rf $REPO/.venv-easyspeak.
# RISK: low. GUI app — run from a KDE terminal session.
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -d "$REPO/.venv-easyspeak" ] || python3 -m venv "$REPO/.venv-easyspeak"
source "$REPO/.venv-easyspeak/bin/activate"
pip -q install easyspeak-linux || { log "pip failed — try: pip install git+https://github.com/ctsdownloads/easyspeak"; exit 1; }
for b in "$REPO"/.venv-easyspeak/bin/*; do
  case "$(basename "$b")" in python*|pip*|activate*|Activate*|pyvenv*) ;; *) printf '%s\n' "$(basename "$b")";; esac
done
log "probe CLI:"; easyspeak --help 2>&1 | head -15 || python -m easyspeak --help 2>&1 | head -15 || true
read -r -p "Start EasySpeak now (easyspeak, or python -m easyspeak) in this terminal. Enter when the tray icon appears…"
log "live-test checklist (record in results/easyspeak-x11.md):"
cat <<'EOF'
 1 wake word "hey jarvis" -> responds?
 2 toggle key -> record + clipboard paste of dictation into Konsole
 3 "open firefox" (apps)      4 "volume up" (media)
 5 "page down" (keystrokes — expect BROKEN on KDE)
 6 mouse grid (expect BROKEN off GNOME)
 7 browser mode (expect GNOME-only)
EOF
log "quit cleanly, then fill results/easyspeak-x11.md"
