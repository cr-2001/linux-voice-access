#!/usr/bin/env bash
# scripts/install-toggle-shortcut.sh — register the KDE global shortcut for the
# linux-voice-access dictation toggle (org.linuxvoiceaccess.Activation.Toggle on
# the session bus) in ONE step, live, no logout: the desktop owns the key, the
# daemon needs no key listener of its own — the Wayland-proof activation path (README
# "Bound shortcut activation").
#
# Mechanism (verified against kglobalacceld master — the code Plasma >= 6.5
# runs inside KWin on Fedora 44, host-observed via busctl 2026-12-19):
#   - Component file: ~/.local/share/applications/linux-voice-access-toggle.desktop,
#     NoDisplay so it never appears in the application menu. A desktop file in
#     applications/ with X-KDE-Shortcuts is the SAME route dnf-installed apps
#     use to get a live global shortcut: ksycoca indexes it, and
#     GlobalShortcutsRegistry::detectAppsWithShortcuts() — run at startup and
#     on every ksycoca databaseChanged — creates the component and registers
#     X-KDE-Shortcuts as the live binding ("_launch" action). So the script
#     refreshes ksycoca (kbuildsycoca6) and verifies the registration over the
#     bus; logout is only the last-resort fallback.
#   - Exec-line rule: the launcher parses Exec as desktop-entry argv, NOT a
#     shell — no pipes/&&/env vars. A plain qdbus call; we bake in the qdbus
#     binary this machine has (Fedora: qdbus-qt6).
#   - A user rebind in System Settings -> Shortcuts stores an override in
#     [services] of kglobalshortcutsrc; remove below deletes ours.
#
# Usage:
#   scripts/install-toggle-shortcut.sh                 install/update, bind Pause (idempotent)
#   scripts/install-toggle-shortcut.sh ctrl+alt+v      same, custom key (QKeySequence text)
#   scripts/install-toggle-shortcut.sh remove          remove component + stored override
#
# Verify anytime:
#   qdbus-qt6 org.kde.kglobalaccel /kglobalaccel allMainComponents | grep -i linux-voice-access
#   qdbus-qt6 org.kde.kglobalaccel /component/linux-voice-access-toggle_desktop \
#     org.kde.kglobalaccel.Component.shortcutNames            # -> "_launch"

set -euo pipefail

DESC="linux-voice-access: toggle dictation"
COMP_NAME="linux-voice-access-toggle.desktop"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$APPS_DIR/$COMP_NAME"
# Pre-rename leftovers: the voicectl component (dead D-Bus name — host case
# 2026-12-19) plus our own short-lived kglobalaccel/-directory location, whose
# scan only runs at startup and is now redundant with applications/ + ksycoca.
LEGACY_NAMES=("voicectl-toggle.desktop")
LEGACY_DIRS=("kglobalaccel")

_drop_legacy() {
  local d name dir
  for name in "$COMP_NAME" "${LEGACY_NAMES[@]}"; do
    kwriteconfig6 --file kglobalshortcutsrc --group services --group "$name" --key _launch --delete 2>/dev/null || true
  done
  for name in "${LEGACY_NAMES[@]}"; do
    if [ -e "$APPS_DIR/$name" ]; then
      rm -f "$APPS_DIR/$name"
      echo "removed the pre-rename component $name (its shortcut called a service name nothing answers)"
    fi
  done
  local base="${XDG_DATA_HOME:-$HOME/.local/share}"
  for dir in "${LEGACY_DIRS[@]}"; do
    if [ -e "$base/$dir/$COMP_NAME" ]; then
      rm -f "$base/$dir/$COMP_NAME"
      echo "removed the superseded $dir/ copy of our component"
    fi
  done
}

_register_live() {
  # The registry watches ksycoca; rebuild it, then verify over the bus with a
  # short retry (the rebuild and the databaseChanged callback are async).
  kbuildsycoca6 2>/dev/null || true
  local i
  for i in 1 2 3 4 5; do
    if "${QB:-qdbus}" org.kde.kglobalaccel /kglobalaccel allMainComponents 2>/dev/null | grep -qi "linux-voice-access"; then
      echo "registered live: the shortcut daemon lists the linux-voice-access component"
      return 0
    fi
    sleep 1
  done
  echo "the running session has not picked it up yet — log out and back in once; the files are installed and will load"
}

if [ "${1:-}" = "remove" ]; then
    rm -f "$DESKTOP"
    _drop_legacy
    kbuildsycoca6 2>/dev/null || true
    echo "removed our shortcut component (System Settings still lists the key until the session reloads it)"
    exit 0
fi

KEY="${1:-Pause}"
[ "$KEY" = "install" ] && KEY="Pause"
[ $# -gt 1 ] && { echo "usage: $0 [key|remove]" >&2; exit 2; }

QB="$(command -v qdbus-qt6 || command -v qdbus || true)"
if [[ -z "$QB" ]]; then
  echo "no qdbus found — on Fedora: sudo dnf install qt6-qttools" >&2
  exit 1
fi
mkdir -p "$APPS_DIR"
_drop_legacy
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=$DESC
GenericName=dictation toggle
Comment=Arms or disarms linux-voice-access dictation
Exec=$QB org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
X-KDE-Shortcuts=$KEY
X-KDE-GlobalAccel-CommandShortcut=true
StartupNotify=false
Terminal=false
NoDisplay=true
EOF
echo "wrote $DESKTOP — key: $KEY, Exec: $QB org.linuxvoiceaccess.Activation ... .Toggle"
_register_live
echo "press $KEY to toggle. Start the voice daemon first if it is not running;"
echo "each press should print armed/disarmed:"
echo "  qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle"
echo "to rebind later: System Settings -> Shortcuts -> search 'linux-voice-access'."
