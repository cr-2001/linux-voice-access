"""executors.py — the `keys`, `kde` and `launch` executors (DESIGN.md
pipeline 7): turn a routed command into one argv-only subprocess call.

Zero privilege, no shell (AGENTS.md #4): every action maps to a fixed argv
list built per the command-map contract — `keys` is xdotool or the uinput
virtual keyboard (VS-14, chosen by [delivery].backend), `kde` triggers a
configured KDE global shortcut over DBus (qdbus6/qdbus calling
org.kde.kglobalaccel), `launch` is
`systemd-run --user --collect`, which detaches the app from the daemon's
session so a daemon restart never kills the user's windows. Never shell=True;
a launch target is shlex.split back into argv, so shell metacharacters in the
map stay literal words, never syntax.

Headless purity: importing this module touches no X display and probes no
binary. `available()` answers readiness (call it at startup or map load);
`run()` stays honest anyway — a missing or vanished binary raises a
RuntimeError naming the package to dnf install, never a silent no-op.

`cmd` is duck-typed to avoid coupling to grammar.py's loader: any object with
.action (keys|kde|launch), .target (per the contract) and .in_ (the optional
per-app override table, keys = WM_CLASS class lower-cased) works. The
effective target resolves per the focused app the same way the text executor
resolves its paste chord (override if the class is in the table, else the
global target; unknown or unknown-class apps never get a guess).

runner/finder are the headless test seam: run() never execs and never calls
the real which() when they are injected, which is what lets
tests/test_executors.py prove exact argv without an X session.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess

from .text import chord_for_app

# One subprocess guard per action: these binaries return immediately (key
# injection, a dbus call, a job handoff), so a wedged one means the session
# is broken — fail loudly at the timeout rather than wedge the daemon.
_RUN_TIMEOUT_S = 10.0

# The three executors of the command-map contract; grammar.py validates
# against this set, run() re-checks as belt-and-braces.
ACTIONS = ("keys", "kde", "launch")

# Key delivery backends for `keys` (VS-14): xdotool injects via XTEST and
# needs an X server; uinput writes to a kernel virtual keyboard (uinput.py)
# and survives Wayland. kde and launch go over the session bus / systemd
# and are backend-independent.
BACKENDS = ("xdotool", "uinput")


def delivery_backend(value: object) -> str:
    """Validate a backend name. Any other value is an error rather than a
    silent fallback — which backend injects keystrokes is a behaviour the
    owner has to spell correctly (same rule as [ptt].mode)."""
    name = str(value)
    if name not in BACKENDS:
        raise ValueError(f"delivery backend {name!r} is not supported: known "
                         f"{', '.join(BACKENDS)} — config key "
                         "[delivery].backend")
    return name


# The uinput device node; not writable means the udev rule or the module
# is missing, and the installer script does both.
_UINPUT_DEV = "/dev/uinput"

# kde fires a configured global shortcut through KGlobalAccel's own DBus API:
# <qdbus> org.kde.kglobalaccel /component/<component>
# org.kde.kglobalaccel.Component invokeShortcut <name>. The binary ships
# under three names: qdbus-qt6 (what Fedora's qdbus-qt6 package installs),
# qdbus6 (Arch et al) and qdbus (Qt5). kdotool is deliberately NOT in this chain:
# it has no `shortcut` command at all (its `--shortcut` option registers NEW
# shortcuts for generated KWin scripts), so `kdotool shortcut overview` could
# only ever exit 1. Shortcut identity is component + internal name, per
# kglobalacceld src/component.cpp (path "/component/"+component, invokeShortcut
# looks the name up by QAction objectName, not by display text).
_KDE_TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")
_KGA_SERVICE = "org.kde.kglobalaccel"
_KGA_IFACE_METHOD = "org.kde.kglobalaccel.Component.invokeShortcut"

# Fedora package per binary, so every failure message names what to install.
_PACKAGES = {"xdotool": "xdotool", "qdbus-qt6": "qdbus-qt6",
             "qdbus6": "qdbus-qt6", "qdbus": "qdbus-qt5",
             "systemd-run": "systemd"}


def _missing(binary: str) -> str:
    return f"{binary} not found — dnf install {_PACKAGES[binary]}"


def _kde_missing() -> str:
    return ("none of " + ", ".join(_KDE_TOOLS) + " found — dnf install "
            + _PACKAGES["qdbus6"])


def _uinput_missing() -> str:
    return (f"{_UINPUT_DEV} is not writable — run "
            "scripts/install-uinput-rule.sh (uaccess tag + module load), "
            "then restart the daemon")


def available(action: str, finder=shutil.which, *,
              backend: str = "xdotool", access=os.access) -> tuple[bool, str]:
    """(ok, why_not) for one action. Called at startup so the daemon can warn
    about an unrunnable map once instead of failing on every utterance.
    `launch` is always ok: systemd-run ships with systemd, and a runtime
    failure (bad binary in the target) surfaces honestly from run().
    For `keys` the backend decides what readiness means: xdotool looks for
    the binary, uinput looks for a writable /dev/uinput — `access` is the
    probe seam for tests."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = delivery_backend(backend)
    if action == "keys":
        if backend == "uinput":
            # No binary involved: the kernel device IS the tool, so an
            # xdotool probe would lie about this path's readiness.
            if access(_UINPUT_DEV, os.W_OK):
                return True, ""
            return False, _uinput_missing()
        return (True, "") if finder("xdotool") else (False, _missing("xdotool"))
    if action == "kde":
        if any(finder(tool) for tool in _KDE_TOOLS):
            return True, ""
        return False, _kde_missing()
    return True, ""


def run(cmd, app_class: str | None,
        runner=subprocess.run, finder=shutil.which, *,
        backend: str = "xdotool", keyboard=None) -> None:
    """Execute one routed command against the focused app's WM_CLASS class
    (lower-cased, or None). Raises RuntimeError when the tool is missing,
    vanished or exits nonzero — naming the tool, the target (config, safe to
    log; transcripts never are) and the exit code — and ValueError for an
    action outside the contract, which map validation should have prevented.
    backend/keyboard steer the `keys` delivery (VS-14): "uinput" sends the
    resolved chord through the daemon's open VirtualKeyboard (no subprocess),
    anything else keeps the xdotool argv path. An unknown backend name fails
    loudly like a config typo, never as a silent fallback."""
    action = cmd.action
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = delivery_backend(backend)
    target = chord_for_app(app_class, cmd.target, cmd.in_)

    if action == "keys" and backend == "uinput":
        # The per-app override resolved above applies identically on both
        # backends. No runner/finder here at all: the daemon opened the
        # keyboard at startup, so None can only be a wiring bug — an honest
        # RuntimeError beats a misleading "dnf install" suggestion.
        if keyboard is None:
            raise RuntimeError("uinput backend but no keyboard wired — daemon "
                               "bug (executors.run needs keyboard=...)")
        keyboard.send(target)
        return
    if action == "keys":
        if not finder("xdotool"):
            raise RuntimeError(_missing("xdotool"))
        argv = ["xdotool", "key", target]
    elif action == "kde":
        tool = next((t for t in _KDE_TOOLS if finder(t)), None)
        if tool is None:
            raise RuntimeError(_kde_missing())
        # target contract: "<component>/<internal shortcut name>", e.g.
        # "kwin/Overview" — the name kglobalacceld matches against, NOT the
        # System Settings display text ("Toggle Overview").
        component, sep, shortcut = target.partition("/")
        if not sep or not component or not shortcut:
            raise ValueError(
                f"kde target {target!r} must be '<component>/<shortcut "
                "name>', e.g. 'kwin/Overview' — map validation should have "
                "rejected it")
        argv = [tool, _KGA_SERVICE, f"/component/{component}",
                _KGA_IFACE_METHOD, shortcut]
    else:  # launch: no presence precheck — systemd-run is always there.
        argv = ["systemd-run", "--user", "--collect", "--", *shlex.split(target)]

    try:
        proc = runner(argv, timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        # Binary vanished between which() and exec (or launch ran anyway and
        # systemd-run is gone): same honest message as the precheck.
        raise RuntimeError(_missing(argv[0])) from None
    if proc.returncode != 0:
        # The tool's own stderr is the only diagnostic that distinguishes a
        # typo'd shortcut name ("No such method ...") from a dead session bus,
        # so it goes into the log line, trimmed and capped.
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"{argv[0]} {target!r} exited {proc.returncode}"
                           + (f": {detail[:200]}" if detail else ""))
