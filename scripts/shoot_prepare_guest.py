#!/usr/bin/env python3
"""Prepare the Wayland guest for a VS-118 demo shoot; run from the container.

The guest must already be booted ON THE HOST with the audio flag:

    VM_AUDIO=1 ./scripts/vm.sh up wayland

What this does, idempotently: the runtime state a reboot wipes (clock, 9p
models mount, uinput ACL — the e2e lane's own ensure_runtime), a repo
re-sync, the PySide6 overlay dependency, the Pause toggle shortcut, an
unlocked seat0 session, the 1920x1080 shoot mode, and the REAL daemon
(systemd-run unit vc-shoot, real microphone — no fake-audio env) with a
readiness poll. The e2e unit vc-e2e is left alone.

    .venv/bin/python scripts/shoot_prepare_guest.py
"""

import base64
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from e2e.lib import guest as guest_mod

SESSION_ENV = (
    "export XDG_RUNTIME_DIR=/run/user/1000 "
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
    "WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland; "
)


def check_sound_card(guest: guest_mod.Guest) -> None:
    guest.sh_try("sudo modprobe snd-hda-intel 2>/dev/null; sleep 2")  # inert on audio-free boots
    sources = guest.sh("pactl list short sources")
    if "alsa_input" not in sources:
        raise RuntimeError(
            "no sound card in the guest — this boot has no audio device.\n"
            "Boot on the host with:  VM_AUDIO=1 ./scripts/vm.sh up wayland\n"
            f"guest sources:\n{sources}"
        )
    guest.sh(
        'pactl set-default-source "$(pactl list short sources | '
        "awk '/alsa_input/{print $2; exit}')\"; "
        'pactl set-default-sink "$(pactl list short sinks | '
        "awk '/alsa_output/{print $2; exit}')\" || true"
    )
    print(f"sound card OK: default source {guest.sh('pactl get-default-source').strip()}")


def install_toggle(guest: guest_mod.Guest) -> None:
    out = guest.sh(SESSION_ENV + "bash ~/linux_voice_access/scripts/install-toggle-shortcut.sh")
    print("toggle shortcut:", out.strip().splitlines()[-1])


def unlock_session(guest: guest_mod.Guest) -> None:
    guest.sh_try(
        "sid=$(loginctl list-sessions --no-legend | awk '$4==\"seat0\"{print $1}'); "
        "sudo loginctl unlock-session $sid; true"
    )


def set_1080p(guest: guest_mod.Guest) -> None:
    guest.sh(SESSION_ENV + "kscreen-doctor output.1.mode.1920x1080@60")
    print("display set to 1920x1080@60")


def install_widget(guest: guest_mod.Guest) -> None:
    # Installing restarts plasmashell; the daemon (and its tray) starts after.
    # addWidget persists into the tester panel config — an e2e `revert` to a
    # pre-shoot snapshot rolls it back; the widget is a read-only status-bus
    # consumer either way.
    guest.sh(SESSION_ENV + "bash ~/linux_voice_access/scripts/install-plasmoid.sh")
    guest.sh_try("sleep 8")  # let the restarted plasmashell re-register its D-Bus name
    # p.applets()/p.widgets() are absent in this Plasma's scripting API; the
    # panel config file is the reliable duplicate guard for the idempotent run.
    guest.sh(
        SESSION_ENV
        + "grep -q org.linuxvoiceaccess.status ~/.config/plasma-org.kde.plasma.desktop-appletsrc || "
        "qdbus-qt6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "
        "\"panels()[0].addWidget('org.linuxvoiceaccess.status')\""
    )
    print("panel widget installed and on the panel")


DEMO_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Voice Access Demo</title>
</head>
<body style="font-family:sans-serif; font-size:18px; max-width:46em; margin:3em auto">
<h1>Voice Access Demo</h1>
<p>Try one of these:</p>
<ul>
<li><a href="demo-target.html">Contact support</a></li>
<li><a href="demo-target.html">Read the notes</a></li>
<li><a href="demo-target.html">Open settings</a></li>
<li><a href="demo-target.html">Download the manual</a></li>
</ul>
<p>Or pick a topic:
<a href="demo-target.html">Getting started</a>,
<a href="demo-target.html">Keyboard shortcuts</a>,
<a href="demo-target.html">Privacy</a>.</p>
</body>
</html>
"""

DEMO_TARGET_HTML = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Demo Target</title></head>
<body style="font-family:sans-serif; font-size:18px; max-width:46em; margin:3em auto">
<h1>Target page</h1>
<p>This page proves the click landed. Nothing here is real.</p>
</body>
</html>
"""

OPEN_DEMO_SH = """#!/usr/bin/env bash
# Chromium with the e2e fixture flags (own profile dir so a second launch
# opens a tab instead of ignoring us; native Wayland surface for the a11y
# tree). See tests/e2e/lib/fixture.py chromium_page.
exec chromium-browser --user-data-dir=/tmp/shoot-chrome --no-first-run \\
  --no-default-browser-check --ozone-platform-hint=auto \\
  file:///home/tester/shoot/demo.html
"""

DOWNLOAD_FILES = {
    "quarterly-report.txt": "Quarterly report (fabricated demo data). "
    "Nothing in this file is real.\n",
    "release-notes.txt": "Release 2.0: voice control for the desktop. Demo text only.\n",
    "todo.txt": "Record the demo.\nCut the video.\nShip it.\n",
}


def _write_b64(guest: guest_mod.Guest, path: str, content: str) -> None:
    blob = base64.b64encode(content.encode()).decode()
    guest.sh(f'mkdir -p "$(dirname {path})"; echo {blob} | base64 -d > {path}')


def stage_fixtures(guest: guest_mod.Guest) -> None:
    # One-time disk content for the click-by-name / show-numbers / media
    # beats; every check makes the pass idempotent and rollback-cheap.
    _write_b64(guest, "~/shoot/demo.html", DEMO_HTML)
    _write_b64(guest, "~/shoot/demo-target.html", DEMO_TARGET_HTML)
    _write_b64(guest, "~/shoot/open-demo.sh", OPEN_DEMO_SH)
    guest.sh("chmod +x ~/shoot/open-demo.sh; mkdir -p ~/Downloads")
    for name, text in DOWNLOAD_FILES.items():
        _write_b64(guest, f"~/Downloads/{name}", text)
    guest.sh_try(
        "[ -f ~/Downloads/team-photo.jpg ] || ffmpeg -y -loglevel error "
        "-f lavfi -i color=c=seagreen:s=1280x720:d=1 -frames:v 1 "
        "~/Downloads/team-photo.jpg"
    )
    guest.sh_try(
        "[ -f ~/shoot/demo-clip.webm ] || ffmpeg -y -loglevel error "
        "-f lavfi -i testsrc2=size=1280x720:rate=30:duration=20 "
        "-f lavfi -i sine=frequency=440:duration=20 "
        "-c:v libvpx -b:v 1M -c:a libopus ~/shoot/demo-clip.webm"
    )
    print("fixtures staged: demo page, Downloads files, media clip")


def start_daemon(guest: guest_mod.Guest) -> None:
    guest.sh_try("systemctl --user stop vc-shoot; true")
    guest.sh("mkdir -p ~/shoot; rm -f ~/shoot/daemon.log")
    env = " ".join(
        f"--setenv={key}={value}"
        for key, value in [
            ("XDG_RUNTIME_DIR", "/run/user/1000"),
            ("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus"),
            ("WAYLAND_DISPLAY", "wayland-0"),
            ("XDG_SESSION_TYPE", "wayland"),
            ("HOME", "/home/tester"),
            ("LINUX_VOICE_ACCESS_MODELS", "/mnt/models"),
        ]
    )
    guest.sh(
        "systemd-run --user --unit=vc-shoot --collect "
        + env
        + " --working-directory=/home/tester/linux_voice_access"
        " /bin/sh -c 'exec ./run >> /home/tester/shoot/daemon.log 2>&1'"
    )
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        out = guest.sh_try("tail -c 6000 ~/shoot/daemon.log 2>/dev/null")
        if "activation: Toggle ready" in out:
            print("daemon ready (activation Toggle registered)")
            return
        if "cannot start engine" in out or "engine parakeet: unavailable" in out:
            raise RuntimeError("daemon engine failed:\n" + out[-1500:])
        time.sleep(4)
    raise RuntimeError("daemon did not report ready within 240 s")


def main() -> None:
    guest = guest_mod.connect("wayland")
    guest_mod.ensure_runtime(guest)
    print("runtime OK (models mounted, uinput ACL, policy asserted)")
    guest_mod.sync_repo(guest)
    print("repo synced")
    guest.sh(
        "rpm -q python3-pyside6 > /dev/null || sudo dnf install -y python3-pyside6 > /dev/null"
    )
    check_sound_card(guest)
    install_toggle(guest)
    unlock_session(guest)
    set_1080p(guest)
    install_widget(guest)
    stage_fixtures(guest)
    start_daemon(guest)
    print(
        "\nshoot guest ready. Warm-up: in the viewer press Pause, say "
        "'page down' once (throwaway), then start takes."
    )


if __name__ == "__main__":
    main()
