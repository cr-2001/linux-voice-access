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
#   - The daemon has no config-reload D-Bus call (loadSettings is
#     startup-only), so the script restarts the session's kglobalaccel unit —
#     every shortcut reloads from the same files and clients re-activate by
#     bus name, so nothing else needs to restart.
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

_restart_daemon() {
  local unit pid
  # Primary: ask the bus who owns the shortcut service — busctl status names
  # the owning unit even when it is sitting inactive (plain list-units hides
  # inactive units, which is how the first version missed the live daemon).
  unit="$(busctl --user status org.kde.kglobalaccel 2>/dev/null \
          | grep -oE '[A-Za-z0-9@:._-]*kglobalaccel[A-Za-z0-9@:._-]*\.service' | head -1 || true)"
  if [ -z "$unit" ]; then
    unit="$(systemctl --user list-units --all 2>/dev/null \
            | grep -oE '[A-Za-z0-9:@._-]*kglobalaccel[A-Za-z0-9:@._-]*\.service' | sort -u | head -1 || true)"
  fi
  if [ -n "$unit" ]; then
    systemctl --user restart "$unit"
    echo "restarted $unit — the key is live now"
    return 0
  fi
  # No unit at all: a bare process. Restart it only if dbus can respawn it
  # (activation file present), otherwise leave it alone and defer to re-login.
  pid="$(pgrep -f '/(libexec|lib|bin)/[a-z-]*kglobalaccel' 2>/dev/null | grep -vw "$$" | head -1 || true)"
  if [ -n "$pid" ] && ls /usr/share/dbus-1/services/*kglobalaccel* 2>/dev/null | grep -q .; then
    kill "$pid"
    sleep 1
    if "${QB:-qdbus}" org.kde.kglobalaccel /kglobalaccel org.freedesktop.DBus.Introspectable.Introspect >/dev/null 2>&1; then
      echo "respawned the shortcut daemon (pid $pid) — the key is live now"
      return 0
    fi
  fi
  echo "could not reload the shortcut daemon from the script — log out and back in once to load the shortcut"
  return 1
}

_verify_registered() {
  # The bus call also wakes a dbus-activated daemon; grep proves the scan saw us.
  if "${QB:-qdbus}" org.kde.kglobalaccel /kglobalaccel allMainComponents 2>/dev/null | grep -qi "linux-voice-access"; then
    echo "registered: the daemon lists the linux-voice-access shortcut component"
  else
    echo "NOT registered yet — log out and back in once, then the key works (the files are in place)"
  fi
}

if [ "${1:-}" = "remove" ]; then
    rm -f "$DESKTOP"
    _drop_legacy
    kwriteconfig6 --file kglobalshortcutsrc --group services --group "$(basename "$DESKTOP")" --key _launch --delete 2>/dev/null || true
    _restart_daemon || true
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
    _restart_daemon || true
    _verify_registered
    echo "press $KEY to toggle. Start the daemon first if it is not running;"
    echo "any call should print armed/disarmed:"
    echo "  qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle"
echo "to rebind later: System Settings -> Shortcuts -> search 'linux-voice-access'."
