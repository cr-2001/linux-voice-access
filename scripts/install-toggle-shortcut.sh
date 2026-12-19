#!/usr/bin/env bash
# scripts/install-toggle-shortcut.sh — register the KDE global shortcut for the
# linux-voice-access dictation toggle (org.linuxvoiceaccess.Activation.Toggle on
# the session bus) in ONE step: the desktop owns the key, the daemon needs no
# pynput listener — the Wayland-proof activation path (README "Bound shortcut
# activation"). The key binds without opening System Settings: the component
# file carries X-KDE-Shortcuts, which the shortcut daemon registers itself.
#
# Mechanism (verified against kglobalacceld master, Plasma 6.5 era):
#   - Component file: ~/.local/share/kglobalaccel/linux-voice-access-toggle.desktop.
#     The daemon scans that directory when it starts (GlobalShortcutsRegistry
#     ::loadSettings); KServiceActionComponent::loadSettings then registers the
#     main launch action ("_launch") with X-KDE-Shortcuts as both default and
#     binding. A user rebind in System Settings -> Shortcuts merely overrides
#     it in [services] of kglobalshortcutsrc; remove below deletes that entry.
#   - Exec-line rule: the runner parses Exec as desktop-entry argv, NOT a
#     shell — no pipes/&&/env vars. A plain qdbus call; we bake in the qdbus
#     binary this machine has (Fedora: qdbus-qt6).
#   - The registry has no config-reload call (loadSettings is startup-only).
#     Plasma >= 6.5 merged the daemon into KWin (Fedora 44: busctl says the
#     bus owner's Comm is kwin_wayland) and KWin cannot be restarted without
#     restarting the desktop, so on those builds the script installs the file
#     and says "live at next login" — the original VS-33 install always
#     carried this one re-login too. Standalone kglobalacceld builds get its
#     unit restarted for a live effect.
#
# Usage:
#   scripts/install-toggle-shortcut.sh                 install/update, bind Pause (idempotent)
#   scripts/install-toggle-shortcut.sh ctrl+alt+v      same, custom key (QKeySequence text)
#   scripts/install-toggle-shortcut.sh remove          remove component + stored override
#
# Verify anytime (the component's D-Bus path replaces the dot with an underscore):
#   qdbus-qt6 org.kde.kglobalaccel /kglobalaccel allMainComponents | grep -i linux-voice-access
#   qdbus-qt6 org.kde.kglobalaccel /component/linux-voice-access-toggle_desktop \
#     org.kde.kglobalaccel.Component.shortcutNames            # -> "_launch"

set -euo pipefail

DESC="linux-voice-access: toggle dictation"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/kglobalaccel"
DESKTOP="$DESKTOP_DIR/linux-voice-access-toggle.desktop"
# The component name from before the voicectl -> linux-voice-access rename. Its
# Exec calls a dead D-Bus name and its stored binding would hold the key
# hostage against the new component, so install/remove clean both up.
LEGACY_DESKTOP="voicectl-toggle.desktop"

_drop_legacy() {
  if [ -e "$DESKTOP_DIR/$LEGACY_DESKTOP" ]; then
    rm -f "$DESKTOP_DIR/$LEGACY_DESKTOP"
    echo "removed the pre-rename component $LEGACY_DESKTOP (its shortcut called a service name nothing answers)"
  fi
  kwriteconfig6 --file kglobalshortcutsrc --group services --group "$LEGACY_DESKTOP" --key _launch --delete 2>/dev/null || true
}

_activate_now() {
  # Who owns org.kde.kglobalaccel right now decides everything (busctl tells
  # us): Plasma >= 6.5 merged the shortcut daemon INTO KWin (Fedora 44 host
  # fact 2026-12-19: Comm=kwin_wayland), and KWin has no registry reload —
  # restarting it restarts the desktop, so on those builds the honest answer
  # is "installed, live at next login". Only a standalone kglobalacceld gets
  # its unit restarted for a live effect.
  local owner unit
  owner="$(busctl --user status org.kde.kglobalaccel 2>/dev/null | sed -n 's/^Comm=//p' | head -1 || true)"
  case "$owner" in
    kwin_wayland|kwin_x11)
      echo "This Plasma build (>=6.5) runs the shortcut registry inside $owner; new components load when it starts."
      echo "The shortcut is installed — log out and back in ONCE, then the key works. (The historical VS-33 install always meant this one re-login.)"
      return 0
      ;;
  esac
  # Standalone daemon: restart the unit that owns the bus name (busctl names
  # it even while inactive; a failed restart must say so, never claim success).
  unit="$(busctl --user status org.kde.kglobalaccel 2>/dev/null \
          | grep -oE '[A-Za-z0-9@:._-]*kglobalaccel[A-Za-z0-9@:._-]*\.service' | head -1 || true)"
  if [ -n "$unit" ] && systemctl --user restart "$unit" 2>/dev/null; then
    echo "restarted $unit — the key is live now"
    "${QB:-qdbus}" org.kde.kglobalaccel /kglobalaccel allMainComponents 2>/dev/null \
      | grep -qi "linux-voice-access" \
      && echo "verified: the daemon lists the linux-voice-access component" || true
    return 0
  fi
  echo "installed, but the running shortcut service could not be reloaded from the script — it loads at next login"
}

if [ "${1:-}" = "remove" ]; then
    rm -f "$DESKTOP"
    _drop_legacy
    kwriteconfig6 --file kglobalshortcutsrc --group services --group "$(basename "$DESKTOP")" --key _launch --delete 2>/dev/null || true
    _activate_now
    echo "removed our shortcut; rebind the key elsewhere only after a re-login if it stays stuck"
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
mkdir -p "$DESKTOP_DIR"
_drop_legacy
    cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=$DESC
Exec=$QB org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle
X-KDE-Shortcuts=$KEY
X-KDE-GlobalAccel-CommandShortcut=true
StartupNotify=false
EOF
    echo "wrote $DESKTOP — key: $KEY, Exec: $QB org.linuxvoiceaccess.Activation ... .Toggle"
    _activate_now
    echo "press $KEY to toggle. Start the daemon first if it is not running;"
    echo "any call should print armed/disarmed:"
    echo "  qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle"
echo "to rebind later: System Settings -> Shortcuts -> search 'linux-voice-access'."
