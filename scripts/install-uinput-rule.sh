#!/usr/bin/env bash
# scripts/install-uinput-rule.sh — grant the active console session permission
# to create virtual input devices (Wayland key delivery).
#
# What it does (uaccess route, NOT the input group):
#   1. /etc/udev/rules.d/99-linux-voice-access-uinput.rules  -> KERNEL=="uinput", TAG+="uaccess"
#      logind then ACLs /dev/uinput to whoever owns the active local seat.
#      No user/group changes; SSH sessions and other users get nothing.
#      Only the WRITE door (key injection) opens; /dev/input/event* is untouched.
#   2. /etc/modules-load.d/linux-voice-access-uinput.conf    -> loads the uinput module
#      at boot, so /dev/uinput exists before the daemon starts.
# Idempotent: re-running just rewrites the same two files and reloads.
#
# Undo:  sudo rm /etc/udev/rules.d/99-linux-voice-access-uinput.rules \
#            /etc/modules-load.d/linux-voice-access-uinput.conf
#        sudo udevadm control --reload-rules && sudo udevadm trigger
set -euo pipefail

RULE=/etc/udev/rules.d/99-linux-voice-access-uinput.rules
MODCONF=/etc/modules-load.d/linux-voice-access-uinput.conf

if [[ $EUID -ne 0 ]]; then
    echo "needs root to write /etc — run: sudo $0" >&2
    exit 1
fi

printf '%s\n' 'KERNEL=="uinput", TAG+="uaccess"' > "$RULE"
printf '%s\n' 'uinput' > "$MODCONF"

modprobe uinput 2>/dev/null || true   # present now, not only after reboot
udevadm control --reload-rules
udevadm trigger --sysname-match=uinput || true

echo "installed:"
echo "  $RULE"
echo "  $MODCONF"
ls -l /dev/uinput || { echo "WARN: /dev/uinput absent — reboot once"; exit 0; }
# The ACL line naming the console user is the proof the tag took effect.
if command -v getfacl >/dev/null; then
    echo "current access:"; getfacl -p /dev/uinput 2>/dev/null | grep -E '^(user|group):' || true
fi
