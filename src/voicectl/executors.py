"""executors.py — the `keys`, `kde`, `launch`, `atspi`, `move_window` and
`geometry` executors (DESIGN.md pipeline 7): turn a routed command into one
argv-only subprocess call (`geometry` into a fixed chain of them, and the
`atspi` lane into one bus action).

Zero privilege, no shell (AGENTS.md #4): every action maps to a fixed argv
list built per the command-map contract — `keys` is xdotool or the uinput
virtual keyboard (VS-14, chosen by [delivery].backend), `kde` triggers a
configured KDE global shortcut over DBus (qdbus6/qdbus calling
org.kde.kglobalaccel), `launch` is
`systemd-run --user --collect`, which detaches the app from the daemon's
session so a daemon restart never kills the user's windows. Never shell=True;
a launch target is shlex.split back into argv, so shell metacharacters in the
map stay literal words, never syntax.

`atspi` (VS-24) is the one executor that is not a subprocess: `arg` is the
name the speaker gave the element, `target` the sub-command (click / focus /
list, plus the VS-8 hint lane: show_numbers / show_names / hide_numbers), and
all of the AT-SPI mechanics — the tree walk, the name resolver, the
destructive-name blocklist, the hint tagging in hints.py over the overlay
helper — live elsewhere. This module only decides
what to report: every outcome is one stderr line in the house style (a
failure raises, and deliver makes it loud), and it never pastes the
utterance instead.

Headless purity: importing this module touches no X display and probes no
binary. `available()` answers readiness (call it at startup or map load);
`run()` stays honest anyway — a missing or vanished binary raises a
RuntimeError naming the package to dnf install, never a silent no-op.

`cmd` is duck-typed to avoid coupling to grammar.py's loader: any object with
.action (keys|kde|launch|atspi), .target (per the contract) and .in_ (the optional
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
import re
import shlex
import shutil
import subprocess
import sys
import time

from . import atspi, hints, identity
from .overlay_helper import OverlayHelper
from .text import chord_for_app

# One subprocess guard per action: these binaries return immediately (key
# injection, a dbus call, a job handoff), so a wedged one means the session
# is broken — fail loudly at the timeout rather than wedge the daemon.
_RUN_TIMEOUT_S = 10.0

# The seven executors of the command-map contract; grammar.py validates
# against this set, run() re-checks as belt-and-braces. `mode` is the
# exception: daemon-owned router state (VS-4.4), intercepted by deliver()
# before run() — listed here so the map may carry it and the fall-through
# below can refuse it loudly.
ACTIONS = ("keys", "kde", "launch", "atspi", "move_window", "geometry",
           "mode")

# Named activation (VS-24) talks to the accessibility bus through the
# daemon's one AtspiHub — a module singleton set once at startup, because
# `run()`'s signature is the router's contract and every existing caller
# (and test) passes only the keys/kde/launch parameters. Tests inject
# hub= per call instead.
_HUB: object | None = None


def set_hub(hub) -> None:
    """Install the process-wide AtspiHub (src/voicectl/atspi.py). The daemon
    calls this once at startup; the hub is stateless between utterances, so
    there is nothing to tear down."""
    global _HUB
    _HUB = hub


def get_hub():
    """The installed AtspiHub, or None when the daemon never wired one."""
    return _HUB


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
             "systemd-run": "systemd", "kdotool": "kdotool",
             "kscreen-doctor": "libkscreen"}


def _missing(binary: str) -> str:
    return f"{binary} not found — dnf install {_PACKAGES[binary]}"


def _kde_missing() -> str:
    return ("none of " + ", ".join(_KDE_TOOLS) + " found — dnf install "
            + _PACKAGES["qdbus6"])


def _uinput_missing() -> str:
    return (f"{_UINPUT_DEV} is not writable — run "
            "scripts/install-uinput-rule.sh (uaccess tag + module load), "
            "then restart the daemon")

# move_window (VS-31) hands the focused window to a desktop through kdotool's
# set_desktop_for_window — a WINDOW operation, the lane kdotool is valid for
# (see the _KDE_TOOLS note: it stays excluded from shortcut firing only).
# The window id must come from kdotool itself: its id space is KWin's
# internalId (README: NOT an X11 window id), and its window actions match
# `w.internalId == "<id>"` verbatim, so any foreign id is a silent no-op.
# The desktop number is the SPOKEN one (1..10, the ten blessed number
# words): kdotool looks up KWin's x11DesktopNumber, which KWin assigns as
# `position + 1` (src/virtualdesktops.cpp createDesktop), so "desktop one"
# already addresses the first desktop — no xdotool-style 0-based shift.
# MOVE ONLY by owner ruling: the view does not follow the window; going to
# it is the shipped `desktop <number>` verb. A follow-switch later is one
# more argv through the same runner tail.
_DESKTOP_MIN, _DESKTOP_MAX = 1, 10


def _desktop_number(target: str) -> int:
    """The map's target for a move_window entry, validated as a desktop
    number. The spoken range is the whole map (ten number words bless
    1..10), so anything else is a contract break — a ValueError like the
    kde target-shape rule, which map validation should have prevented."""
    try:
        n = int(target)
    except ValueError:
        n = _DESKTOP_MIN - 1
    if not _DESKTOP_MIN <= n <= _DESKTOP_MAX:
        raise ValueError(
            f"move_window target {target!r} must be a desktop number "
            f"{_DESKTOP_MIN}..{_DESKTOP_MAX} — map validation should have "
            "rejected it")
    return n


def active_window_id(runner=subprocess.run) -> str | None:
    """The window a `move_window` or `geometry` command acts on: the active
    window's id in kdotool's own id space, read with `kdotool
    getactivewindow` — one argv-only subprocess through the same runner seam
    as the actions, no X connection and no new dependency. A nonzero exit —
    no active window, or no KWin to ask — is None, and run() turns that
    into the loud raise the router contract demands (consumed utterance,
    never a paste fallback)."""
    try:
        proc = runner(["kdotool", "getactivewindow"], timeout=_RUN_TIMEOUT_S,
                      capture_output=True)
    except FileNotFoundError:
        raise RuntimeError(_missing("kdotool")) from None
    if proc.returncode != 0:
        return None
    first = (proc.stdout or b"").decode("utf-8", "replace").split("\n", 1)[0]
    return first.strip() or None


# --- the geometry lane (VS-16) -------------------------------------------------

# Halves, corners, maximize and window-to-next-screen ride KWin's own
# actions through the `kde` lane. The thirds/two-thirds bands and center
# have no native action on either stack (live 2026-12-10, both VM guests),
# so `geometry` computes the rect itself: reads the window size and the one
# enabled output's rect, does the arithmetic, applies it with kdotool's
# window ops. The screen rect comes from `kscreen-doctor -o` — both stacks
# answer the same "Geometry: x,y WxH" line; kdotool v0.2.3 has no
# getdisplaygeometry (guest-proven: "Unknown command") and an id-less lane
# must never inherit xdotool. The target grammar is this closed set:
# "<side>-third", "<side>-two-thirds", "center". Bands span the full axis
# perpendicular to their edge and pin the far border to the screen edge,
# so a rounding remainder never leaves a gap.
_GEOMETRY_TARGETS = ("left-third", "left-two-thirds",
                     "right-third", "right-two-thirds",
                     "top-third", "top-two-thirds",
                     "bottom-third", "bottom-two-thirds",
                     "center")

# kdotool prints "Window {id}" + Position + "Geometry: WxH"; kscreen-doctor
# prints one block per output with "\tGeometry: x,y WxH". The two Geometry
# lines differ by that origin pair, which is the whole regex difference.
# Under a fractional Wayland scale kdotool answers in LOGICAL units, which
# are decimals — the host's "Geometry: 1846.4x1676" (live 2026-12-11) and
# the wayland guest's "Geometry: 340.79999999999995x640" at scale 1.25 —
# so a number carries an optional fractional part and is rounded (round(),
# so one read always yields one argv) on its way to the window ops; an
# int-truncated read would leave a centered window off center. The
# Position pair is signed, and kdotool prints it as a float too.
_SIZE_PART = r"\d+(?:\.\d+)?"
_ORIGIN_PART = r"-?\d+(?:\.\d+)?"
_WINDOW_GEOMETRY = re.compile(
    rf"^[^\S\n]*Geometry: ({_SIZE_PART})x({_SIZE_PART})$", re.M)
# The window's own Position line: kdotool prints it as a float too, and
# the read-back needs it to prove a placement landed (see the verify note
# on _run_geometry).
_WINDOW_POSITION = re.compile(
    rf"^[^\S\n]*Position: ({_ORIGIN_PART}),({_ORIGIN_PART})$", re.M)
_SCREEN_GEOMETRY = re.compile(
    rf"^[^\S\n]*Geometry: ({_ORIGIN_PART}),({_ORIGIN_PART})"
    rf" ({_SIZE_PART})x({_SIZE_PART})$", re.M)
# kscreen-doctor keeps the output rect integral at every scale measured on
# the guest (2026-12-11: 1.1 -> 1164x728, 1.25 -> 1024x640, 1.5 -> 854x534,
# 1.75 -> 732x458), so the decimals it accepts are readiness for a KWin
# that starts reporting the layout rect unrounded, not a live workaround.
# kscreen-doctor wraps its key words in SGR color codes even when stdout
# is a pipe (guest-proven 2026-12-10, both stacks), so every structural
# anchor of the parse would sit behind an escape — strip first.
_ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")

# Stack gate (mirrors the overlay gate below, AGENTS.md #7): KWin's
# "Window Restore" action is kwin_wayland-only. [kwin] carries it on the
# wayland guest (Meta+Backspace) and not at all on the x11 guest, and a
# live invokeShortcut on kwin_x11 left a maximized AND a quick-tiled
# window exactly where they were — exit 0, no effect: kglobalacceld drops
# unknown names SILENTLY, the VS-31 class of trap. So the `restore` map
# row must name the refusal on X11, never no-op; "Window Maximize" is a
# toggle on both stacks (guest-proven), so the X11 speaker has that word.
# The daemon wires the gate from the same XDG_SESSION_TYPE read as the
# overlay gate; True is the unwired-process default, like the overlay's.
_WAYLAND_ONLY_KDE = frozenset({"kwin/Window Restore"})
_WAYLAND_ONLY_ALLOWED = True


def set_wayland_only_allowed(allowed: bool) -> None:
    """Install the stack gate for map rows whose KDE action exists only on
    kwin_wayland: False makes those phrases raise the named refusal
    instead of firing a shortcut the compositor does not know."""
    global _WAYLAND_ONLY_ALLOWED
    _WAYLAND_ONLY_ALLOWED = bool(allowed)


def get_wayland_only_allowed() -> bool:
    """The gate in force."""
    return _WAYLAND_ONLY_ALLOWED


# kde targets where KWin acts on the ACTIVE window and silently drops the
# action when there is none — kglobalacceld accepts invokeShortcut and exits
# 0 either way, so the drop is a silent no-op. The executor asks
# `kdotool getactivewindow` first (the VS-31 seam: wired focus() when the
# caller passes one, else the live read) and refuses loudly like
# move_window/geometry (VS-76).
_KDE_NEEDS_ACTIVE = frozenset({"kwin/Window to Next Screen",
                               "kwin/Window to Previous Screen"})


def _tool_line(runner, argv, target: str) -> str:
    """One read of the geometry chain: run argv, require exit 0, return
    stdout. The message is the tail's house wording (tool, target, code,
    quoted stderr) so a mid-chain failure reads like every other executor
    failure in the journal."""
    try:
        proc = runner(argv, timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        raise RuntimeError(_missing(argv[0])) from None
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"{argv[0]} {target!r} exited {proc.returncode}"
                           + (f": {detail[:200]}" if detail else ""))
    return (proc.stdout or b"").decode("utf-8", "replace")


def _logical(value: str) -> int:
    """One number off the geometry wire as an int: at a fractional scale
    kdotool answers decimals, and rounding here fixes the rule once, so
    every argv the lane emits carries whole numbers in kdotool's own
    (logical) units — the same units its window ops take."""
    return round(float(value))


def _window_frame(out: str) -> tuple[int, int, int, int]:
    """(x, y, width, height) from kdotool getwindowgeometry output — the
    decimals of a fractional scale included, rounded once here so every
    consumer and every argv works in integers. A missing Geometry or
    Position line is a raise, never a placement built on a guess."""
    m = _WINDOW_GEOMETRY.search(out)
    if not m:
        raise RuntimeError("kdotool getwindowgeometry answered no "
                           f"\"Geometry: WxH\" line: {out[:200]!r}")
    p = _WINDOW_POSITION.search(out)
    if not p:
        raise RuntimeError("kdotool getwindowgeometry answered no "
                           f"\"Position: x,y\" line: {out[:200]!r}")
    return (_logical(p.group(1)), _logical(p.group(2)),
            _logical(m.group(1)), _logical(m.group(2)))


def _screen_rect(out: str) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the one ENABLED output kscreen-doctor -o
    reports. An output block counts when it carries the lone `enabled`
    line; zero or several enabled geometries raise — which screen the
    speaker means is not a thing to guess (moving a window between
    outputs is the separate VS-76 lane, not this arithmetic)."""
    rects: list[tuple[int, int, int, int]] = []
    stripped = _ANSI_SGR.sub("", out)
    for block in re.split(r"(?m)^Output:", "\n" + stripped)[1:]:
        if not re.search(r"(?m)^[^\S\n]*enabled$", block):
            continue
        m = _SCREEN_GEOMETRY.search(block)
        if m:
            rects.append((_logical(m.group(1)), _logical(m.group(2)),
                          _logical(m.group(3)), _logical(m.group(4))))
    if len(rects) != 1:
        raise RuntimeError("the geometry verbs place against one screen — "
                           f"kscreen-doctor -o reported {len(rects)} enabled "
                           "outputs")
    return rects[0]


def _placement_rect(target: str, screen: tuple[int, int, int, int],
                    size: tuple[int, int]) -> tuple[int, int, int, int]:
    """(x, y, w, h) for one geometry target: the band of the screen rect
    the target names, or the window's own size centered in it. The
    placement's coordinate space is the output's own origin, so the
    arithmetic holds even if a single output starts at an offset."""
    ox, oy, w_screen, h_screen = screen
    if target == "center":
        w, h = size
        return (ox + (w_screen - w) // 2, oy + (h_screen - h) // 2, w, h)
    side, fraction = target.split("-", 1)
    num = 2 if fraction == "two-thirds" else 1
    if side in ("left", "right"):
        band = w_screen * num // 3
        x = ox if side == "left" else ox + w_screen - band
        return x, oy, band, h_screen
    band = h_screen * num // 3
    y = oy if side == "top" else oy + h_screen - band
    return ox, y, w_screen, band


# Two kdotool window ops in a row are not one transaction: KWin re-positions
# a window while it resizes it, and a windowmove issued in the same burst as
# a windowsize is dropped sometimes (guest probe 2026-12-11: 3 of 12
# size-then-move pairs kept the old position, 0 of 12 move-then-size pairs
# did). So the move goes first, and the read-back below decides whether the
# placement landed — two exit codes never proved a window moved.
_GEOMETRY_TOLERANCE_PX = 2  # kdotool answers 340.8 for a 341 request at
                            # scale 1.25 and KWin rounds the other way; one
                            # fractional-scale step either side is the same
                            # placement, a band's px is what the speaker
                            # asked for
_GEOMETRY_SETTLE_TRIES = 6  # a mismatch is polled, never slept through
_GEOMETRY_SETTLE_S = 0.2    # a matching first read costs no sleep at all


def _read_frame(runner, window_id: str, target: str) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the window right now, kdotool's own units."""
    return _window_frame(_tool_line(runner, ["kdotool", "getwindowgeometry",
                                             window_id], target))


def _close(actual: tuple[int, int, int, int],
           want: tuple[int, int, int, int],
           axes: tuple[int, ...] = (0, 1, 2, 3)) -> bool:
    """Every named axis (x, y, w, h = 0..3, all four by default) of
    `actual` within _GEOMETRY_TOLERANCE_PX of `want`."""
    return all(abs(actual[i] - want[i]) <= _GEOMETRY_TOLERANCE_PX
               for i in axes)


def _settled_frame(runner, window_id: str, target: str,
                   want: tuple[int, int, int, int],
                   axes: tuple[int, ...] = (0, 1, 2, 3)
                   ) -> tuple[int, int, int, int]:
    """The window rect once KWin has applied the writes. The first read
    answers when the compositor is done, so the loop only costs time when
    something is off — and then only for the settle window, after which a
    still-wrong rect is reported, not hidden. kdotool can also answer one of
    these reads with NOTHING in the same burst of window ops it drops a move
    in (guest, 2026-12-11: an empty stdout the verb died on after the
    placement had already landed), so an unreadable read is polled through,
    and only a settle window of nothing but bad reads raises the parse's own
    loud message."""
    tries = _GEOMETRY_SETTLE_TRIES + 1
    got: tuple[int, int, int, int] | None = None
    last: RuntimeError | None = None
    for attempt in range(tries):
        try:
            got = _read_frame(runner, window_id, target)
        except RuntimeError as bad:
            last = bad
        else:
            last = None
            if _close(got, want, axes):
                break
        if attempt + 1 < tries:
            time.sleep(_GEOMETRY_SETTLE_S)
    if got is None:
        raise last or RuntimeError(
            f"kdotool getwindowgeometry never answered for {target!r}")
    return got


def _move(runner, window_id: str, target: str,
          want: tuple[int, int, int, int]) -> None:
    _tool_line(runner, ["kdotool", "windowmove", window_id,
                        str(want[0]), str(want[1])], target)


def _resize(runner, window_id: str, target: str,
            want: tuple[int, int, int, int]) -> None:
    _tool_line(runner, ["kdotool", "windowsize", window_id,
                        str(want[2]), str(want[3])], target)


def _verify_placement(runner, window_id: str, target: str,
                      want: tuple[int, int, int, int],
                      before: tuple[int, int, int, int],
                      axes: tuple[int, ...] = (0, 1, 2, 3)) -> None:
    """Prove the placement is on screen: re-read, retry the step KWin
    dropped once, re-read, then fail loudly with the rect it asked for and
    both reads it got. Naming the before/after geometry is the point — a
    dropped move with exit code 0 is otherwise invisible. `axes` is what the
    verb actually commands: a band verb commands position AND size, while
    center commands only a position — its size axes are the window's own,
    and re-asserting them would resize what "center" said to leave alone."""
    got = _settled_frame(runner, window_id, target, want, axes)
    if _close(got, want, axes):
        return
    if 0 in axes and not _close(got, want, (0, 1)):
        _move(runner, window_id, target, want)
    if 2 in axes and not _close(got, want, (2, 3)):
        _resize(runner, window_id, target, want)
    got = _settled_frame(runner, window_id, target, want, axes)
    if not _close(got, want, axes):
        raise RuntimeError(f"kdotool could not hold {target!r} at {want} — the "
                           f"window read {got} after the retry (it was {before} "
                           "before the placement)")


def _run_geometry(target: str, runner, finder, focus) -> None:
    """`geometry` (VS-16): place the active window as a thirds/two-thirds
    band or centered. Fixed read-then-write order, all through the one
    runner seam: the id (the VS-31 rule — kdotool's internalId; a foreign
    id is a silent no-op, so the id must come from kdotool or the wired
    focus seam), the window's frame, the one screen rect, then windowmove +
    windowsize (that order — see the note above _GEOMETRY_TOLERANCE_PX) and
    the read-back that proves it. center keeps the window's size — move
    only, never a resize: rounding the user's own window is not what
    "center" said."""
    if target not in _GEOMETRY_TARGETS:
        raise ValueError(
            f"geometry target {target!r} must be one of "
            f"{', '.join(_GEOMETRY_TARGETS)} — map validation should have "
            "rejected it")
    if not finder("kdotool"):
        raise RuntimeError(_missing("kdotool"))
    if not finder("kscreen-doctor"):
        raise RuntimeError(_missing("kscreen-doctor"))
    window_id = focus() if focus is not None else active_window_id(runner)
    if not window_id:
        raise RuntimeError("no active window to place — kdotool "
                           "getactivewindow answered nothing")
    before = _read_frame(runner, window_id, target)
    screen = _screen_rect(_tool_line(runner, ["kscreen-doctor", "-o"],
                                     target))
    want = _placement_rect(target, screen, before[2:])
    _move(runner, window_id, target, want)
    if target != "center":
        _resize(runner, window_id, target, want)
    # center commands a position only; every other target commands the band
    # itself, size included.
    _verify_placement(runner, window_id, target, want, before,
                      (0, 1) if target == "center" else (0, 1, 2, 3))


def available(action: str, finder=shutil.which, *,
              backend: str = "xdotool", access=os.access,
              hub=None) -> tuple[bool, str]:
    """(ok, why_not) for one action. Called at startup so the daemon can warn
    about an unrunnable map once instead of failing on every utterance.
    `launch` is always ok: systemd-run ships with systemd, and a runtime
    failure (bad binary in the target) surfaces honestly from run().
    For `keys` the backend decides what readiness means: xdotool looks for
    the binary, uinput looks for a writable /dev/uinput — `access` is the
    probe seam for tests. `atspi` asks the wired hub (else the module's own
    probe): enabled in [atspi] and an AT-SPI client importable — probing
    imports only, so answering never needs a bus."""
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
    if action == "move_window":
        # The one tool of this lane is kdotool: it resolves the active
        # window AND applies the desktop, over KWin scripting.
        return (True, "") if finder("kdotool") else (False, _missing("kdotool"))
    if action == "geometry":
        # The VS-16 arithmetic lane needs both of its tools: kdotool for
        # the window ops, kscreen-doctor for the one screen rect the
        # placement is computed against (kdotool v0.2.3 has no
        # getdisplaygeometry — guest-proven).
        if not finder("kdotool"):
            return False, _missing("kdotool")
        if not finder("kscreen-doctor"):
            return False, _missing("kscreen-doctor")
        return True, ""
    if action == "atspi":
        # The wired hub answers (it can, it tried); with none, the module's
        # own probe says whether this interpreter could. `hub=` is the test
        # seam — the AT-SPI client question is not a binary on PATH, so it
        # deliberately does not reuse `finder`.
        wired = hub if hub is not None else _HUB
        why = wired.reason if wired is not None else atspi.readiness()[1]
        return (True, "") if not why else (False, f"atspi: {why}")
    return True, ""


def run(cmd, app_class: str | None,
        runner=subprocess.run, finder=shutil.which, *,
        backend: str = "xdotool", keyboard=None,
        arg: str | None = None, hub=None, trace: dict | None = None,
        focus=None) -> None:
    """Execute one routed command against the focused app's WM_CLASS class
    (lower-cased, or None). Raises RuntimeError when the tool is missing,
    vanished or exits nonzero — naming the tool, the target (config, safe to
    log; transcripts never are) and the exit code — and ValueError for an
    action outside the contract, which map validation should have prevented.
    backend/keyboard steer the `keys` delivery (VS-14): "uinput" sends the
    resolved chord through the daemon's open VirtualKeyboard (no subprocess),
    anything else keeps the xdotool argv path. An unknown backend name fails
    loudly like a config typo, never as a silent fallback.

    arg/hub belong to `atspi` (VS-24): `arg` is the spoken name of the
    element (`click save as` -> "save as"), `hub` the AtspiHub to walk — the
    startup singleton when it is not given, `trace` the debug capture's dict
    for the same lane (debuglog "atspi" event; ignored by every other action).
    `keyboard` reaches the atspi lane too (VS-25.1): it is the same
    VirtualKeyboard the uinput `keys` path uses, and the only way a
    selection click can press Return to open its row — None (the xdotool
    delivery backend) means that lane honestly reports "no keyboard" and
    stays unpressed.
    Every outcome that is not an activation is a raise with the sentence
    to say back to the owner, so the router's loud-and-consumed rule covers
    this lane for free.

    focus belongs to `move_window` and `geometry` (VS-31, VS-16): a
    callable answering the active window's kdotool id (or None when nothing
    is active) — the test seam and daemon override. With it absent the id
    is read live with `kdotool getactivewindow` through `runner` (see
    active_window_id)."""
    action = cmd.action
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = delivery_backend(backend)
    target = chord_for_app(app_class, cmd.target, cmd.in_)

    if action == "atspi":
        _run_atspi(hub if hub is not None else _HUB, target, app_class, arg,
                   trace, keyboard=keyboard)
        return
    if action == "geometry":
        # VS-16: a fixed chain of reads and writes, not one argv — see
        # _run_geometry. Every step through the same runner/finder seams.
        _run_geometry(target, runner, finder, focus)
        return
    if action == "mode":
        # VS-4.4: router-mode switches are daemon-owned state; deliver()
        # intercepts the action before ever calling run(). Reaching here
        # means a router without that intercept — refuse loudly instead of
        # falling through to `launch` and trying to execute a binary named
        # after the mode.
        raise RuntimeError("action 'mode' is daemon-owned (VS-4.4) and must "
                           "be intercepted before executors.run")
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
        if target in _WAYLAND_ONLY_KDE and not _WAYLAND_ONLY_ALLOWED:
            raise RuntimeError(
                f"{shortcut!r} is a kwin_wayland-only action (guest-proven "
                "2026-12-10: kwin_x11 does not register it, and KWin drops "
                "unknown shortcut names silently) — on X11, 'maximize' "
                "toggles a maximized window back")
        if target in _KDE_NEEDS_ACTIVE:
            # Without this the phrase on an empty desktop is a silent no-op
            # with exit 0 (VS-76): refuse before the D-Bus call.
            window_id = focus() if focus is not None else active_window_id(runner)
            if not window_id:
                raise RuntimeError("no active window to move between "
                                   "screens — kdotool getactivewindow "
                                   "answered nothing")
        argv = [tool, _KGA_SERVICE, f"/component/{component}",
                _KGA_IFACE_METHOD, shortcut]
    elif action == "move_window":
        if not finder("kdotool"):
            raise RuntimeError(_missing("kdotool"))
        # Validate the desktop before anything is exec'd or asked (a broken
        # map entry must not spend a KWin round-trip), then the window the
        # move applies to — focus() when wired, else the live kdotool read.
        desktop = _desktop_number(target)
        window_id = focus() if focus is not None else active_window_id(runner)
        if not window_id:
            raise RuntimeError("no active window to move — kdotool "
                               "getactivewindow answered nothing")
        argv = ["kdotool", "set_desktop_for_window", window_id, str(desktop)]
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


# --- the atspi executor (VS-24) -----------------------------------------------

# Log prefix: a named click and an xdotool failure must read alike in the
# journal. `_LIST_LIMIT` is how many elements `what can I click` prints
# before stopping, `_AMBIGUITY_SHOWN` how many candidates an ambiguous name
# names — enough to disambiguate by ear, short enough to stay one utterance.
_PREFIX = "voicectl.executors: "
_LIST_LIMIT = 15
_AMBIGUITY_SHOWN = 3
_ATSPI_SUBS = ("click", "focus", "list",
               "show_numbers", "show_names", "hide_numbers")

# --- hint sessions (VS-8) -------------------------------------------------------
#
# A hint session is the tag list currently drawn on the screen plus the one
# overlay helper that drew it. Module singletons, like `_HUB`: the daemon is
# single-threaded around this lane, and the commands that read it (`show_*`
# build it, `click <number>` spends it, `hide_numbers` and a focus change
# tear it down) all run through this executor. Privacy is the walk's rule
# (AGENTS.md #3): every line logged here carries counts, tag numbers and
# fixed words only — never chip labels, never what the speaker said.

#: walk budget, not a legibility ceiling (decision-22); owner ruling
#: 2026-12-09: the old one-screenful value of 40 cut real web pages and
#: folders mid-list — practical usage must never hit it, so it sits at
#: the spoken-number table's ceiling (MAX_NUMBER): everything taggable is
#: addressable, and the cap remains only a runaway-walk guard.
_HINT_CAP = hints.MAX_NUMBER

#: VS-58: how many candidates a number dialogue will number. Ten is Windows
#: Voice Access's ceiling for its disambiguation list, and the ruling's
#: reason: past ten the speaker cannot read the chips faster than they
#: stack, so the "name it more precisely" refusal is the better answer.
_PICK_MAX = 10

#: The session mode the dialogue sets. It is the daemon's whole branch: only
#: a `pick` session accepts a bare number as an utterance (a `show numbers`
#: session keeps a bare number as prose — decision-22's numbering is a
#: addressing aid there, not a dialogue).
PICK_MODE = "pick"

# What a disambiguation attempt decided (see _disambiguate).
_DISAMBIG_DIALOGUE = "dialogue"   # chips up over the candidates, _SESSION set
_DISAMBIG_FIRE = "fire"           # the fresh walk answered one element
_DISAMBIG_NONE = "none"           # the fresh walk answered nothing
_DISAMBIG_REFUSE = "refuse"       # no dialogue: today's ambiguity refusal


class _HintSession:
    """The tags on screen: the walked UINodes keyed by the number the
    speaker says, plus the mode that labeled the chips (for the report):
    "numbers" / "names" for a `show_*` session, PICK_MODE for the VS-58
    disambiguation dialogue."""

    __slots__ = ("mode", "nodes")

    def __init__(self, mode: str, nodes: dict[int, object]) -> None:
        self.mode = mode
        self.nodes = nodes


_SESSION: _HintSession | None = None
_OVERLAY: OverlayHelper | None = None

# The overlay maps a Wayland layer-shell surface (AGENTS.md #7): the daemon
# calls set_overlay_allowed at startup from the same XDG_SESSION_TYPE read as
# the clipboard decision. True is the unwired-process default — a helper that
# cannot spawn in reality fails show() loudly anyway, and the unit lanes
# exercise the session without daemon startup.
_OVERLAY_ALLOWED = True


def set_overlay_allowed(allowed: bool) -> None:
    """Install the stack gate for the hint overlay: False makes
    `show_numbers`/`show_names` raise the not-available sentence and
    `hide_numbers` a silent no-op, the per-stack pattern of AGENTS.md #7."""
    global _OVERLAY_ALLOWED
    _OVERLAY_ALLOWED = bool(allowed)


def get_overlay_allowed() -> bool:
    """The stack gate in force."""
    return _OVERLAY_ALLOWED


# VS-68 stack-independent safety gate: `[exec] confirm`. True (the default)
# makes a tier-2 destructive action raise `atspi.ConfirmRequired` instead of
# firing — the daemon's confirmation gate shows it and the spoken confirmation
# re-fires the stored element. False is the owner's opt-out: tier 2 fires on
# first contact, which is exactly why the value is read from config at startup
# and never guessed here. The never-permit catalog and the ACTION-name guard do
# not consult this flag.
_CONFIRM_ON = True


def set_confirm_enabled(on: bool) -> None:
    """Install `[exec] confirm` for the `atspi` lane."""
    global _CONFIRM_ON
    _CONFIRM_ON = bool(on)


def get_confirm_enabled() -> bool:
    """The confirmation flag in force."""
    return _CONFIRM_ON


def fire_confirmed(node, *, keyboard=None, trace: dict | None = None) -> str:
    """Fire the STORED element a confirmation was raised for (VS-68): the same
    element the panel named, never a fresh match for the same words.

    The NAME guard is bypassed because this lane has already classified the
    name, shown it and heard the confirmation; the ACTION-name guard inside
    `hub.activate` still applies. Everything after the activation is the named
    click's own reporting, so a confirmed click reads like any other in the log
    and in the trace. Raises what the hub raises (a dead element, an
    action-name refusal) — the caller logs it, and nothing here substitutes a
    second-best element."""
    hub = _HUB
    if hub is None:
        raise RuntimeError("confirm fire but no hub wired — daemon bug "
                           "(executors.set_hub at startup)")
    fired = hub.activate(node, verb="click", tab_qualified=False,
                         bypass_name_guard=True)
    _trace(trace, verdict="FIRED",
           detail=f"confirmed {node.name!r} ({node.role} @ {node.path})",
           action=fired, action_index=_action_index(node, fired))
    line = (f"{_PREFIX}clicked {node.name!r} ({node.role}) via {fired} "
            f"[{node.path}] (confirmed)")
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        line += _return_to_open(hub, node, trace, keyboard)
    print(line, file=sys.stderr)
    return fired


def set_overlay(helper) -> None:
    """Install the process-wide OverlayHelper (daemon configuration, test
    seam); None restores the lazy default instance."""
    global _OVERLAY
    _OVERLAY = helper


def get_overlay() -> OverlayHelper:
    """The helper the hint lane draws to: the installed one, else one built
    on first use — one helper per daemon, started lazily by the show path,
    and a helper that died is restarted there (start() checks alive first)."""
    global _OVERLAY
    if _OVERLAY is None:
        _OVERLAY = OverlayHelper(
            log=lambda m: print(_PREFIX + m, file=sys.stderr))
    return _OVERLAY


def hint_session():
    """The active session (mode + numbered nodes), or None when no chips are
    up — the accessor the click lane, the daemon and the tests share."""
    return _SESSION


def dismiss_hint_session(reason: str) -> bool:
    """Hide the chips and forget the tags: after `reason`, a number must not
    fire the old window's elements again. The reason is one of the fixed
    words ("focus change", "hide numbers", "activated"), never transcript
    content (AGENTS.md #3). Returns whether a session was actually up."""
    global _SESSION
    if _SESSION is None:
        return False
    _SESSION = None
    if _OVERLAY is not None:
        # A dead helper answers False here and has no chips to hide anyway;
        # the reference stays so the next show restarts it.
        _OVERLAY.hide()
    print(f"{_PREFIX}hint session dismissed ({reason})", file=sys.stderr)
    return True


def _no_window_match(trace: dict | None) -> bool:
    """True when the walk REFUSED rather than found nothing: every frame
    row reports VS-85's `no-window-match` (several windows, no state, and
    the caption named none of them) and no window was walked. An empty
    pool then means the refusal, not an empty app — the caller owes the
    speaker a different sentence."""
    rows = (trace or {}).get("frames") or []
    return bool(rows) and all(
        r.get("reason") == "no-window-match" and not r.get("walked")
        for r in rows)


def _run_atspi(hub, sub: str, app_class: str | None,
               arg: str | None, trace: dict | None = None, *,
               keyboard=None) -> None:
    """`click <name>` / `focus on <name>` / `what can I click`, on the focused
    app's accessibility tree.

    The VS-8 hint lane is decided BEFORE the walk, because it does its own
    (with rects) or none: `show_numbers`/`show_names` build a tag session and
    draw chips through `_show_hints`, `hide_numbers` tears the session down
    (both chip styles at once), and a `click <number>` with a session up
    fires the tagged element through `_activate_hint` — which runs the same
    tier decision as a named click (VS-78), so no click path bypasses the
    confirmation lane. The stack gate
    (AGENTS.md #7) refuses the overlay commands on X11 with the sentence the
    owner hears, and lets `hide_numbers` through as the no-op it is there.
    Every other atspi call below behaves exactly as before the lane existed.

    Exactly one outcome activates an element, and it prints what it fired.
    Every other outcome RAISES with the sentence the owner needs to hear —
    unavailable hub, nothing clickable, no match, an ambiguous name — because
    that is what makes a VS-24 failure loud and consumed in deliver
    (daemon.py): a command that matched never becomes dictated prose. The
    blocklist lives in atspi.py and raises DestructiveActionError, which
    propagates through here untouched: refusing is loud too. The one
    exception is an ambiguous `click`: VS-58 turns it into the number
    dialogue (`_disambiguate`) whenever the overlay is available and the
    candidate count is speakable, and only falls back to that refusal when
    the dialogue cannot be had.

    `trace` is the debug capture's dict (daemon.py), filled on the way out of
    EVERY branch, including the raising ones, so events.jsonl alone explains a
    failed click: "verdict" ONE|AMBIG|NONE|FIRED|REFUSED|ERROR, "detail" in
    the app's own words, plus "action"/"action_index" when something fired.
    The hub's walk and the resolver write their halves of the same dict. With
    trace=None nothing is built and every line below behaves byte-identically
    to the non-debug run.

    A click that fired the Selection pseudo-action on a LIST ROW opens its
    row too — but only under `_return_to_open`'s certainty gates (VS-25.1);
    every skipped opening says its reason on this line and in the trace, and
    the verdict stays FIRED because the selection itself fired."""
    if hub is None:
        raise RuntimeError("atspi action but no hub wired — daemon bug "
                           "(executors.set_hub at startup)")
    reason = hub.reason
    if reason:
        _trace(trace, verdict="ERROR", detail=reason)
        raise RuntimeError(f"atspi: {reason}")
    if sub not in _ATSPI_SUBS:
        raise ValueError(f"atspi target {sub!r} must be one of "
                         f"{'|'.join(_ATSPI_SUBS)} — map validation should "
                         "have rejected it")
    app = app_class or "<no focused app>"
    if sub in ("show_numbers", "show_names"):
        if not _OVERLAY_ALLOWED:
            # Stack gate (AGENTS.md #7): the helper maps a Wayland
            # layer-shell surface; on X11 there is nothing to draw on.
            _trace(trace, verdict="ERROR", detail="stack gate: X11")
            raise RuntimeError("hint overlay is not available on X11 yet")
        _show_hints(hub, sub.removeprefix("show_"), app_class, trace)
        return
    if sub == "hide_numbers":
        if not _OVERLAY_ALLOWED:
            _trace(trace, verdict="ONE", detail="stack gate: X11, nothing up")
            return
        # One hide covers both chip styles: the session holds whichever mode
        # was shown, and the chips themselves carry no mode marker.
        gone = dismiss_hint_session("hide numbers")
        _trace(trace, verdict="ONE",
               detail="hint session dismissed" if gone
                      else "no hint session was up")
        return
    if sub == "click" and _SESSION is not None and arg:
        # VS-8: with chips on screen, a decoded number is an address, not a
        # name. This runs BEFORE the walk on purpose: the AT-SPI child keys
        # its node handles to its LAST walk, so activating after a fresh
        # walk could fire whatever reused the tagged id. A refused decode
        # ("click blue"), a number past the tags, or no session falls
        # through to the name path untouched.
        num = hints.spoken_number(arg)
        if num is not None:
            node = _SESSION.nodes.get(num)
            if node is not None:
                _activate_hint(hub, num, node, trace, keyboard)
                return
    if _SESSION is not None:
        # Any walk re-keys the child's handles; the tags on screen address
        # the tree this command is about to discard, so they come down
        # first — a spoken number must never fire an element it was not
        # spoken against.
        dismiss_hint_session("replaced by a new walk")
    # The cached KWin caption rides along: a Gecko frame exposes no focus
    # state, so this is the only thing that says which of the program's
    # windows the speaker is looking at (VS-43).
    nodes = hub.interactive(app_class, trace=trace,
                            active_title=identity.title())
    if not nodes and _no_window_match(trace):
        # VS-85 (owner ruling 2026-12-13): the walk refused to pool a
        # multi-window app it could not identify. The refusal is its own
        # sentence — "nothing matches that name" would be a lie when the
        # walk never looked.
        _trace(trace, verdict="NONE", detail="no window match")
        raise RuntimeError(
            f"atspi: none of {app}'s windows matches the active title "
            f"{identity.title() or '<no caption>'!r} — nothing was walked; "
            'say it again after clicking into the window once')

    if sub == "list":
        lines, total = hub.describe(nodes, limit=_LIST_LIMIT)
        if not lines:
            _trace(trace, verdict="NONE",
                   detail=f"nothing clickable for {app} (tree empty or absent)")
            raise RuntimeError(
                f"atspi: nothing clickable for {app} — either it is not on "
                "the accessibility bus or its tree is empty; if it was "
                "running before the accessibility bus restarted, relaunch "
                "it (bench/ATSPI-PROBE.md §1)")
        # `what can I click` resolves nothing, so its verdict is ONE in the
        # contract's sense: the route ended with an answer and fired nothing.
        _trace(trace, verdict="ONE", detail=f"listed {len(lines)} of {total}")
        shown = str(len(lines)) + (f" of {total}" if total > len(lines) else "")
        print(f"{_PREFIX}{shown} clickable in {app} — say \"click <name>\":",
              file=sys.stderr)
        for line in lines:
            print(f"{_PREFIX}{line}", file=sys.stderr)
        return

    if not arg:
        _trace(trace, verdict="NONE", detail=f"{sub} reached without a name")
        raise RuntimeError(f'atspi {sub} needs a name — say e.g. "{sub} ok"')
    matches = atspi.resolve(nodes, arg, hub.aliases, trace=trace)
    # No message here quotes the spoken name — it is transcript content, and
    # these lines land in the journal (AGENTS.md #3). The candidates, which
    # are the app's own element names, carry the whole diagnostic.
    if not matches:
        _trace(trace, verdict="NONE",
               detail=f"no clickable element in {app} matched")
        raise RuntimeError(f'atspi: nothing clickable in {app} matches that '
                           'name — say "what can I click"')
    if len(matches) > 1 and sub == "click" and _OVERLAY_ALLOWED \
            and len(matches) <= _PICK_MAX:
        # VS-58: a multi-match click is a dialogue, not a dead end — chips on
        # the candidates and a spoken number answers (`_disambiguate`).
        # `focus` keeps the plain refusal: the dialogue fires what it numbers,
        # which is what a click commands and not what a focus asked for. On
        # X11 the whole lane is off (AGENTS.md #7), so an ambiguous name keeps
        # today's sentence there, unchanged.
        outcome, fresh = _disambiguate(hub, app_class, app, arg, trace)
        if outcome == _DISAMBIG_DIALOGUE:
            return
        if outcome == _DISAMBIG_FIRE:
            matches = [fresh]      # the tree settled: today's single-match path
        elif outcome == _DISAMBIG_NONE:
            _trace(trace, verdict="NONE",
                   detail=f"no clickable element in {app} matched")
            raise RuntimeError(f'atspi: nothing clickable in {app} matches that '
                               'name — say "what can I click"')
    if len(matches) > 1:
        options = "; ".join(f"{m.name or '<unnamed>'} ({m.role} @ {m.path})"
                            for m in matches[:_AMBIGUITY_SHOWN])
        _trace(trace, verdict="AMBIG", detail=f"{len(matches)} candidates")
        raise RuntimeError(f"atspi: that name is ambiguous "
                           f"({len(matches)}): {options} — name it more "
                           "precisely")
    node = matches[0]
    if sub == "focus":
        if not hub.focus(node):
            _trace(trace, verdict="ERROR",
                   detail=f"{node.name!r} ({node.role}) exposes no focus path")
            raise RuntimeError(f"atspi: {node.name!r} ({node.role}) exposes no "
                               "way to focus it")
        _trace(trace, verdict="ONE",
               detail=f"focused {node.name!r} ({node.role} @ {node.path})")
        print(f"{_PREFIX}focus -> {node.name!r} ({node.role})",
              file=sys.stderr)
        return
    # VS-68 (decision-23): the NAME guard became a tier decision. The catalog
    # refuses outright, a tier-2 name arms the confirmation lane (raise with
    # the RESOLVED node, so the daemon fires that element and nothing else),
    # and `[exec] confirm = off` fires it on first contact. VS-46's tab
    # exemption is untouched: 'click tab <name>' onto a page tab names the
    # target kind, so it is not confirmation material at all.
    tab_qualified = atspi.names_tab_role(arg)
    tab_exempt = tab_qualified and node.role == atspi.PAGE_TAB_ROLE
    tier, word = hub.name_tier(node.name) if not tab_exempt \
        else (atspi.TIER_SAFE, "")
    if tier == atspi.TIER_NEVER:
        _trace(trace, verdict="REFUSED",
               detail=f"never-permit catalog word {word!r} on {node.name!r}")
        raise atspi.DestructiveActionError(node.name or "<unnamed>",
                                          f"never-permit word {word!r}")
    if tier == atspi.TIER_ARM and _CONFIRM_ON:
        _trace(trace, verdict="ARMED",
               detail=f"blocklist word {word!r} on {node.name!r} "
                      f"({node.role} @ {node.path})")
        raise atspi.ConfirmRequired(node, word)
    try:
        fired = hub.activate(node, verb="click", tab_qualified=tab_qualified,
                             bypass_name_guard=(tier == atspi.TIER_ARM))
    except atspi.DestructiveActionError:
        word = _blocked_word(hub, node)
        _trace(trace, verdict="REFUSED",
               detail=f"blocklist word {word!r} on {node.name!r}"
                      if word else f"destructive name {node.name!r}")
        raise
    _trace(trace, verdict="FIRED",
           detail=f"{node.name!r} ({node.role} @ {node.path})",
           action=fired, action_index=_action_index(node, fired))
    line = (f"{_PREFIX}clicked {node.name!r} ({node.role}) via {fired} "
            f"[{node.path}]")
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        # VS-25.1: a list row that was SELECTED is opened too, once the
        # gates are certain one row — and only one — is selected. Page tabs
        # and table cells never reach this line: switching IS the tab's
        # open, and Enter edits a spreadsheet cell (owner ruling 2026-11-30).
        line += _return_to_open(hub, node, trace, keyboard)
    print(line, file=sys.stderr)


def _disambiguate(hub, app_class: str | None, app: str, arg: str | None,
                  trace: dict | None) -> tuple[str, object | None]:
    """VS-58: turn an ambiguous `click <name>` into a number dialogue.

    The dialogue is built on a SECOND walk, deliberately: the AT-SPI child
    keys its node handles to its LAST walk, so the handles the first walk
    answered with cannot be activated (the same reason `click <number>` is
    decoded before any walk, in `_run_atspi`). The re-walk asks for rects,
    resolves the same words against the FRESH nodes, and numbers exactly the
    candidates through `_draw_hints`.

    Returns (outcome, node), outcome one of the `_DISAMBIG_*` words and node
    the single fresh match for `_DISAMBIG_FIRE`. The tree may have settled
    between the two walks: one element is fired by the caller's ordinary
    single-match path (no chips), zero takes today's no-match sentence, more
    than `_PICK_MAX` candidates or an overlay that will not draw takes
    today's ambiguity refusal. Nothing here is silent: the chips leave
    `verdict AMBIG` with the count and the session state, and an overlay
    that refused leaves its own sentence in `chips_error`, so a capture
    always tells a dialogue from a refusal and a dead helper from a
    crowded screen."""
    frames: list[dict] = []
    fresh = hub.interactive(app_class, trace=trace,
                            active_title=identity.title(), frames=frames,
                            with_rect=True)
    if not fresh and _no_window_match(trace):
        # The windows left the bus between the two walks; the ambiguity
        # refusal the caller falls back to is already the honest sentence.
        return _DISAMBIG_REFUSE, None
    cands = atspi.resolve(fresh, arg, hub.aliases, trace=trace)
    if not cands:
        return _DISAMBIG_NONE, None
    if len(cands) == 1:
        return _DISAMBIG_FIRE, cands[0]
    if len(cands) > _PICK_MAX:
        return _DISAMBIG_REFUSE, None
    try:
        session = _draw_hints(PICK_MODE, "disambiguate", app, cands, frames,
                              trace)
    except RuntimeError as e:
        # Chips that will not come up are worse than the refusal, so the
        # refusal stands and stays the refusal the capture already knows how
        # to read (verdict AMBIG, "<n> candidates"). The reason lives in its
        # own field, like `helper_error`: the overlay's sentence, never the
        # speaker's words (AGENTS.md #3).
        _trace(trace, chips_error=str(e))
        return _DISAMBIG_REFUSE, None
    _trace(trace, verdict="AMBIG",
           detail=f"{len(cands)} candidates, {len(session.nodes)} tagged, "
                  "session up")
    print(f"{_PREFIX}disambiguate: {len(session.nodes)} of {len(cands)} "
          f"elements in {app} match that name — say a number:",
          file=sys.stderr)
    for num in sorted(session.nodes):
        node = session.nodes[num]
        print(f"{_PREFIX}{num} {node.name or '<unnamed>'} ({node.role})",
              file=sys.stderr)
    return _DISAMBIG_DIALOGUE, None


def _hint_rect_delta(frames: list[dict],
                     client: tuple[float, float, float, float] | None
                     ) -> tuple[tuple[float, float], dict]:
    """(delta, provenance) for translating one hint walk's rects into screen
    space: delta = KWin's client-area origin − the walked frame's AT-SPI box
    origin. (0,0) — translate nothing — whenever either side is unknown:
    no frames reported, no walked frame carrying a box, or no SetGeometry
    push yet. `where` always carries both rectangles (None when unknown):
    the capture must be able to tell "no shift needed" from "no geometry
    received" (VS-8, owner host 2026-12-09 — silence hid exactly that)."""
    box = next((f["box"] for f in frames
                if f.get("walked") and f.get("box")), None)
    where = {"frame_box": list(box) if box else None,
             "client": list(client) if client else None}
    if box is None or client is None:
        return (0, 0), where
    return ((client[0] - box[0], client[1] - box[1]), where)


def _show_hints(hub, mode: str, app_class: str | None,
                trace: dict | None) -> None:
    """`show numbers` / `show names`: walk the focused app asking for rects
    and hand the whole walk to `_draw_hints`, which numbers the rows and
    draws them. The VS-58 disambiguation dialogue calls that same helper with
    only the candidates, so one code path owns chip placement everywhere."""
    app = app_class or "<no focused app>"
    frames: list[dict] = []
    nodes = hub.interactive(app_class, trace=trace,
                            active_title=identity.title(), frames=frames,
                            with_rect=True)
    if not nodes and _no_window_match(trace):
        # Chips on an unidentified window are exactly the VS-85 failure, so
        # the refusal stands here too (owner ruling 2026-12-13): no chips,
        # and the sentence names the missing title rather than blaming the
        # app for being empty.
        _trace(trace, verdict="NONE", detail="no window match")
        raise RuntimeError(
            f"atspi: none of {app}'s windows matches the active title "
            f"{identity.title() or '<no caption>'!r} — no chips were drawn")
    session = _draw_hints(mode, f"show_{mode}", app, nodes, frames, trace)
    tagged = len(session.nodes)
    _trace(trace, verdict="ONE", detail=f"tagged {tagged} of {len(nodes)}")
    print(f"{_PREFIX}show_{mode}: tagged {tagged} of {len(nodes)} in {app}",
          file=sys.stderr)


def _draw_hints(mode: str, label: str, app: str, nodes: list,
                frames: list[dict], trace: dict | None) -> _HintSession:
    """Number `nodes` through hints.build_tags, draw the chips, and make the
    result the live session. Shared by `show_*` (VS-8) and the VS-58
    dialogue; the session's `mode` is what the daemon branches on, the
    `label` is which caller's report lines these are.

    The walked UINodes are keyed by the tag number the speaker will say, so
    `click <number>` fires the exact element its chip covered. The row id
    handed to build_tags is the hub's node id when it IS one (the remote
    child's wire handle — hints.Tag stores int(id)); an in-process walk
    hands out live tree handles, which cannot survive the int() build_tags
    does, so those rows key on their walk position instead and the mapping
    back uses the same key.

    `frames` must be the per-window rows of the SAME walk that produced
    `nodes`: the rect translation and the visible-box cull only describe the
    chips they are drawn for when rect, box and delta come from one walk.

    Nothing becomes session state before the chips are actually up: a
    helper that will not start or will not draw raises the consumed
    sentence with the session left exactly as it was — a failed overlay is
    loud like every other failed lane, and never a silent name path."""
    global _SESSION
    delta, where = _hint_rect_delta(frames, identity.geom())
    # One line per draw, always: both origins and the shift, so a capture
    # distinguishes a native window (delta 0 by right) from a lost geometry
    # push (delta 0 by amnesia) — the VS-49 rule that silence must name
    # itself, applied to the VS-8 translation.
    print(f"{_PREFIX}{label}: rects frame-box {where['frame_box']} "
          f"client {where['client'] or 'UNSET (no SetGeometry received)'} "
          f"-> delta {delta}", file=sys.stderr)
    # Why a shift exists at all: Wayland toolkits anchor their AT-SPI rects
    # to an origin they keep internally, and Gecko's copy goes stale when a
    # window is restored — a mid-screen Firefox reports (44,44)-anchored
    # extents wherever KWin put it (owner capture 2026-12-09). KWin's
    # client-area origin says where the frame really is. On kwin_x11 the
    # two origins coincide and delta is (0,0): no-op.
    if trace is not None:
        trace["rect_translation"] = {"delta": list(delta), **where}
    # VS-69: chips only for the window the walk picked. Other windows of
    # the app live in the same screen space, and their elements steal the
    # number tags from the window the speaker is looking at. The picked
    # frame's box is carried by the same walk (no second bus round-trip);
    # it travels into screen space exactly like the rects, so rect and box
    # are always compared in one space. No box → nothing is dropped: an
    # unjudged axis is not an axis, same rule as VS-66.
    picked_row = next((f for f in frames if f.get("picked")), None)
    raw_box = picked_row["box"] if picked_row is not None else None
    visible_box = None
    if raw_box is not None:
        # Rounded with the same rule as the shifted rects: box and rects
        # are compared against each other, so they travel in one space.
        visible_box = [round(raw_box[0] + delta[0]),
                       round(raw_box[1] + delta[1]),
                       raw_box[2], raw_box[3]]
        print(f"{_PREFIX}{label}: visible-box: {picked_row['name']}",
              file=sys.stderr)
    else:
        print(f"{_PREFIX}{label}: visible-box: unknown "
              "(the walk did not single out a frame with a readable box)",
              file=sys.stderr)
    rows: list[dict] = []
    by_key: dict[int, object] = {}
    for i, n in enumerate(nodes):
        try:
            key = int(n.node)          # remote: the child's wire handle
        except (TypeError, ValueError):
            key = i                    # in-process: live handles are not ids
        by_key[key] = n
        rect = list(n.rect) if n.rect else None
        if rect is not None and delta != (0, 0):
            # The last int boundary (VS-8, owner host 2026-12-09): a
            # fractional-scale client origin makes the shifted rect
            # fractional, and the overlay's wire validator takes integers
            # only — a fractional chip made it refuse the WHOLE frame, so
            # nothing drew at all. Round the shift here and the payload
            # stays integral everywhere downstream; the sub-pixel error is
            # under a pixel and the validator keeps rejecting garbage.
            rect[0] = round(rect[0] + delta[0])
            rect[1] = round(rect[1] + delta[1])
        rows.append({"id": key, "role": n.role, "name": n.name,
                     "rect": rect})
    outside = 0
    if visible_box is not None:
        # Same ruler build_tags uses: the box survives only where at least
        # 8 px of the rect overlap it (hints.build_tags clamp-and-drop).
        vx, vy, vw, vh = visible_box

        def _sliver(r: list) -> bool:
            return (min(r[0] + r[2], vx + vw) - max(r[0], vx) < 8
                    or min(r[1] + r[3], vy + vh) - max(r[1], vy) < 8)
        outside = sum(1 for r in rows
                      if r["rect"] is not None and _sliver(r["rect"]))
    _trace(trace, rects={"requested": len(nodes),
                         "with": sum(1 for r in rows if r["rect"]),
                         "outside": outside,
                         "visible_box": visible_box})
    tags = hints.build_tags(rows, mode=mode, cap=_HINT_CAP,
                            visible_box=visible_box)
    if not tags:
        _trace(trace, verdict="NONE",
               detail=f"no visible element to tag in {app}")
        raise RuntimeError(f"atspi: nothing visible to tag in {app} — say "
                           '"what can I click"')
    payload = hints.chips(tags)
    # The chip payload lands in the debug capture (VS-8, 2026-12-09):
    # without the placed coordinates, a capture cannot say WHERE the
    # chips went — both the guest ambiguity and the host "refused" run
    # needed numbers cross-checkable against the screenshot. Recorded
    # before the draw so a refused payload is captured too.
    if trace is not None:
        trace["chips"] = payload
        # VS-78: what each chip numbers, in chip order. Element names and
        # roles are the app's words — the same disclosure the node dump
        # already makes — so the VM scenarios can resolve "which number is
        # my tab" from events.jsonl alone.
        trace["tagged"] = [{"num": t.num,
                            "role": by_key[t.node_id].role,
                            "name": by_key[t.node_id].name,
                            "rect": [t.x, t.y, t.w, t.h]} for t in tags]
    overlay = get_overlay()
    if not overlay.start():
        _trace(trace, verdict="ERROR", detail="overlay helper did not start")
        raise RuntimeError("atspi: the hint overlay helper did not start — "
                           "restart the overlay or say \"hide numbers\"")
    if not overlay.show(payload):
        _trace(trace, verdict="ERROR", detail="overlay helper refused to draw")
        raise RuntimeError("atspi: the hint overlay refused to draw — say "
                           '"hide numbers" and try again')
    _SESSION = _HintSession(mode, {t.num: by_key[t.node_id] for t in tags})
    return _SESSION


def _activate_hint(hub, num: int, node, trace: dict | None,
                   keyboard) -> None:
    """Fire the element a chip numbered, then dismiss the session: the screen
    changed under the chips, so no later number may fire the old tree again.

    VS-78: the numbered path runs the SAME tier decision as the named path
    (`_run_atspi`), on the hub's single `name_tier` ladder — no second
    heuristic. A never-permit catalog name is refused outright (the session
    stays up for a safer number); a dangerous NAME arms the VS-68 lane with
    the real element — the panel names it with its role, and the chips come
    down before the arm: the panel replaces them, and the stored handle
    fires exactly once. `[exec] confirm = off` fires an armable name on
    first contact; the ACTION-name guard inside `hub.activate` applies to
    every outcome alike. The report line matches the name path's shape with
    the tag number in place of a resolved name — element names are the
    app's words and may be quoted, the speaker's number address is never
    re-quoted."""
    tier, word = hub.name_tier(node.name)
    if tier == atspi.TIER_NEVER:
        _trace(trace, verdict="REFUSED",
               detail=f"never-permit catalog word {word!r} on {node.name!r}")
        raise atspi.DestructiveActionError(node.name or "<unnamed>",
                                          f"never-permit word {word!r}")
    if tier == atspi.TIER_ARM and _CONFIRM_ON:
        dismiss_hint_session("armed")
        _trace(trace, verdict="ARMED",
               detail=f"blocklist word {word!r} on {node.name!r} "
                      f"({node.role} @ {node.path})")
        raise atspi.ConfirmRequired(node, word)
    try:
        fired = hub.activate(node, verb="click", tab_qualified=False,
                             bypass_name_guard=(tier == atspi.TIER_ARM))
    except atspi.DestructiveActionError:
        word = _blocked_word(hub, node)
        _trace(trace, verdict="REFUSED",
               detail=f"blocklist word {word!r} on {node.name!r}"
                      if word else f"destructive name {node.name!r}")
        raise
    dismiss_hint_session("activated")
    _trace(trace, verdict="FIRED",
           detail=f"hint {num} -> {node.name!r} ({node.role} @ {node.path})",
           action=fired, action_index=_action_index(node, fired))
    line = (f"{_PREFIX}clicked {num} {node.name!r} ({node.role}) via {fired} "
            f"[{node.path}]")
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        # Same open lane the named click runs: a selected row is opened once
        # the gates are certain (VS-25.1), number or name address aside.
        line += _return_to_open(hub, node, trace, keyboard)
    print(line, file=sys.stderr)


def _return_to_open(hub, node, trace: dict | None, keyboard) -> str:
    """The VS-25.1 open lane, run after a selection click landed on a list
    row: press Return — through the daemon's keyboard — ONLY on certainty
    that exactly one item is selected, read back from the parent list,
    never assumed (selectChild ADDs, so an uncleared or a foreign
    multi-selection must block the key). The gates, in order, each with
    its own reason: an unreadable count (null blocks — never a guessed 1),
    a count that is not one, a row the toolkit will not focus, no keyboard
    wired, a keyboard that raises on the press. Returns the suffix for the
    clicked line — opened, or skipped with the reason — and fills
    "selection_count" (int|null), "key" ("Return"|null) and "open_note"
    (null|reason) in the trace. The caller's verdict stays FIRED: it is
    the selection's verdict, and the selection fired."""
    count = hub.selection_state(node)
    _trace(trace, selection_count=count)
    if count is None:
        return _open_skipped(trace, "selection count unreadable")
    if count != 1:
        return _open_skipped(trace, f"{count} items selected")
    if not hub.focus(node):
        return _open_skipped(trace, "row not focusable")
    if keyboard is None:
        return _open_skipped(trace, "no keyboard")
    try:
        keyboard.send("Return")
    except Exception as e:
        return _open_skipped(
            trace, f"keyboard raised {e.__class__.__name__}: {e}")
    _trace(trace, key="Return", open_note=None)
    return "; opened with Return"


def _open_skipped(trace: dict | None, reason: str) -> str:
    """One open-gate refusal, worded the same on the executor line and in
    the trace: the key did not go, and this says why."""
    _trace(trace, key=None, open_note=reason)
    return f"; open skipped: {reason}"


def _trace(trace: dict | None, **fields) -> None:
    """Fill the debug trace when one is open; with None this is a no-op, which
    is what keeps the production path free of any capture work."""
    if trace is not None:
        trace.update(fields)


def _action_index(node, fired: str) -> int | None:
    """Which of the element's own action names was fired (the index the AT-SPI
    Action interface received), None when the name is not one of them: today
    only the Selection lane (a list-row activation carries no Action name);
    any other None means a hub bug."""
    for i, name in enumerate(node.actions):
        if name.lower() == (fired or "").lower():
            return i
    return None


def _blocked_word(hub, node) -> str:
    """The blocklist word that refused this node, searched in the element name
    first and then in its action names ("" when the hub exposes no pattern,
    which is what a test seam looks like). Element and action names are the
    app's words, never the speaker's, so quoting one is allowed."""
    fn = getattr(hub, "dangerous", None)
    if fn is None:
        return ""
    try:
        pattern = fn()
    except Exception:
        return ""
    if pattern is None:
        return ""
    for text in (node.name or "", *node.actions):
        m = pattern.search(text)
        if m:
            return m.group(0)
    return ""
