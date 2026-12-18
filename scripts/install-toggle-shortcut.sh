#!/usr/bin/env bash
# scripts/install-toggle-shortcut.sh — register the KDE global
# shortcut component for the linux-voice-access dictation toggle
# (org.linuxvoiceaccess.Activation.Toggle on the session bus), so the desktop owns
# the key and the daemon needs no pynput listener — the Wayland-proof
# activation path (README "Bound shortcut activation").
#
# Scope, on purpose: this script writes ONLY the component file — our
# command belongs to us. The KEY goes into ~/.config/kglobalshortcutsrc,
# which is kglobalacceld's own property: it is bound once through
# System Settings -> Shortcuts, the supported writer. (A first version
# tried to write that config from the shell — kwriteconfig6 mangled the
# nested group name into a junk group and hand-writing the file is just
# as fragile. Host-observed; not our business.)
#
# The component file: ~/.local/share/kglobalaccel/linux-voice-access-toggle.desktop.
# kglobalacceld scans this directory at its own startup and registers
# every *.desktop that is not NoDisplay (globalshortcutsregistry.cpp
# loadSettings), so: no NoDisplay key, and a session re-login (or a
# plasma-kglobalaccel.service restart where that unit is the live owner)
# is what makes the entry appear.
#
# Exec-line rule: kglobalacceld parses Exec as desktop-entry argv, NOT a
# shell — no pipes/&&/env vars. Hence a plain qdbus call; the script
# bakes in the qdbus binary this machine has (Fedora: qdbus-qt6).
#
# Usage:
#   scripts/install-toggle-shortcut.sh            install/update (idempotent)
#   scripts/install-toggle-shortcut.sh remove     remove our component file
#
# After install: log out and back in (or restart the shortcut service),
# then System Settings -> Shortcuts -> search "linux-voice-access" -> press Pause ->
# Apply. One-time; the KCM stores and owns the binding from then on.
# remove leaves any stored binding in place — unbind it in the same KCM.

set -euo pipefail

DESC="linux-voice-access: toggle dictation"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/kglobalaccel"
DESKTOP="$DESKTOP_DIR/linux-voice-access-toggle.desktop"

case "${1:-install}" in
  remove)
    rm -f "$DESKTOP"
    echo "removed $DESKTOP — unbind any stored key in System Settings -> Shortcuts, then re-login"
    ;;
  install)
    QB="$(command -v qdbus-qt6 || command -v qdbus || true)"
    if [[ -z "$QB" ]]; then
      echo "no qdbus found — on Fedora: sudo dnf install qt6-qttools" >&2
      exit 1
    fi
    mkdir -p "$DESKTOP_DIR"
    cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=$DESC
Exec=$QB org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
StartupNotify=false
X-KDE-GlobalAccel-CommandShortcut=true
EOF
    echo "wrote $DESKTOP (Exec uses $QB)"
    echo "now: log out and back in, then System Settings -> Shortcuts ->" \
         "search 'linux-voice-access' -> press Pause -> Apply, then restart the daemon" \
         "with [ptt] source = \"shortcut\". Verify anytime:"
    echo "  qdbus-qt6 org.kde.kglobalaccel /kglobalaccel allMainComponents | grep -i linux-voice-access"
    ;;
  *)
    echo "usage: $0 [install|remove]" >&2
    exit 2
    ;;
esac
