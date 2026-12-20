#!/usr/bin/env bash
# scripts/install-plasmoid.sh — user-level install, upgrade, or removal of
# the Linux Voice Access panel widget. It copies plasmoid/ into
# ~/.local/share/plasma/plasmoids/org.linuxvoiceaccess.status/ and restarts
# plasmashell, which caches compiled QML per widget id: without the restart
# a changed id keeps running the previous code.
#
# Usage:
#   scripts/install-plasmoid.sh            install or upgrade (idempotent)
#   scripts/install-plasmoid.sh --remove   uninstall
#   scripts/install-plasmoid.sh --help     usage + scripted add-to-panel line
#
# After install, add the widget once: right-click the desktop or panel, pick
# "Add Widgets", search "Linux Voice Access".

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PLASMOID_ID="org.linuxvoiceaccess.status"
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/plasma/plasmoids/$PLASMOID_ID"

case "${1:-}" in
    --help | -h)
        echo "usage: scripts/install-plasmoid.sh [--remove | --help]"
        echo "installs plasmoid/ into $DEST and restarts plasmashell;"
        echo "--remove deletes the directory and restarts plasmashell."
        echo "add the widget to the first panel without the mouse:"
        echo "  qdbus-qt6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript"
        echo "    \"panels()[0].addWidget('$PLASMOID_ID')\""
        exit 0
        ;;
    --remove)
        echo "removing $DEST; the panel restarts for a few seconds, the session survives."
        rm -rf "$DEST"
        REMOVED=1
        ;;
    "")
        echo "the panel restarts for a few seconds, the session survives."
        rm -rf "$DEST"
        mkdir -p "$DEST"
        cp -a plasmoid/. "$DEST/"
        ;;
    *)
        echo "usage: scripts/install-plasmoid.sh [--remove | --help]" >&2
        exit 2
        ;;
esac

systemctl --user restart plasma-plasmashell.service
if [ -n "${REMOVED:-}" ]; then
    echo "widget removed; the panel no longer offers it."
else
    echo "plasmashell restarted; the widget is in the Add Widgets list as \"Linux Voice Access\"."
fi
