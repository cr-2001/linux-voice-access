#!/usr/bin/env bash
# install-deps.sh — the one-time system dependencies (root): distro packages
# + the uinput uaccess rule (scripts/install-uinput-rule.sh, idempotent alone).
# Run once as root:  sudo ./install-deps.sh
# It installs no program — the program is this folder; venv, models, widget
# and trigger key are the user part: ./setup.sh, which needs no root.
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$(id -u)" -ne 0 ]; then
  echo "this script must run as root — run: sudo ./install-deps.sh" >&2
  exit 1
fi
. /etc/os-release
case "${ID:-} ${ID_LIKE:-}" in
  *fedora*)
    dnf install -y python3 python3-pip python3-devel wl-clipboard xclip qt6-qttools \
      python3-pyatspi python3-gobject kdotool pipewire-utils \
      libappindicator-gtk3 python3-pyside6 gcc kernel-headers ;;
  *ubuntu* | *debian*)
    apt-get update
    apt-get install -y python3 python3-pip python3-venv wl-clipboard xclip qdbus-qt6 \
      python3-pyatspi python3-gi cargo rust pipewire-utils \
      gir1.2-ayatanaappindicator3-0.1 python3-pyside6 \
      build-essential python3-dev linux-headers-generic ;;
  *arch*)
    pacman -S --needed --noconfirm python python-pip wl-clipboard xclip qt6-tools \
      python-pyatspi python-gobject rust pipewire libayatana-appindicator \
      python-pyside6 base-devel linux-headers ;;
  *)
    echo "os-release ID=${ID:-unset} is not in the fedora, debian/ubuntu or arch family."
    echo "Install the README prerequisites list (python 3.14+ with pip/venv, PipeWire,"
    echo "wl-clipboard + xclip (X11 stack), qdbus, pyatspi, gi + AppIndicator typelib,"
    echo "PySide6, kdotool or cargo, C compiler + kernel headers) with your own package"
    echo "manager, then run:"
    echo "  sudo ./scripts/install-uinput-rule.sh"
    exit 1 ;;
esac
./scripts/install-uinput-rule.sh
echo
echo "system part done."
echo "next: ./setup.sh   (as your normal user, no sudo)"
