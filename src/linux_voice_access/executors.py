"""executors.py — the `keys`, `kde`, `launch`, `open_app`, `focus_window`,
`atspi`, `move_window` and `geometry` executors: turn a routed command
into one argv-only subprocess call (`geometry` into a fixed chain of
them, `atspi` into one bus action, `focus_window` into KWin's own
window-list calls over the same qdbus transport as `kde`).

Zero privilege, no shell: every action maps to a fixed argv list per the
command-map contract — `keys` is xdotool or the uinput virtual keyboard
(chosen by [delivery].backend), `kde` triggers a configured KDE global
shortcut over DBus, `launch` is `systemd-run --user --collect` so a daemon
restart never kills the user's windows. `open_app` joins that same
systemd-run route: the spoken name is resolved against the installed-app
catalog (src/linux_voice_access/apps.py) and the entry's own `Exec` argv
is what runs — one launch route, never a second spawn mechanism. Never
shell=True; a launch target is shlex.split back into argv, so shell
metacharacters stay literal.

`focus_window` is the raise-and-focus verb: KWin's `/WindowsRunner`
match method lists the open windows for the spoken name, and its run
method activates one by id (the same `/WindowsRunner` KRunner integrates
with, on kwin_wayland and kwin_x11 alike). Several windows answering the
name number a pick card on the overlay and a spoken number raises that
one; nothing fires on ambiguity.

`atspi` is the one executor that is not a subprocess: `arg` is the element
name the speaker gave, `target` the sub-command (click / focus / list, plus
the hint lane's show_numbers / show_names / hide_numbers), and all AT-SPI
mechanics live elsewhere. This module only decides what to report: every
outcome is one stderr line, failures raise, and it never pastes the
utterance instead.

Headless purity: importing this module touches no X display and probes no
binary; `available()` answers readiness, and `run()` raises a RuntimeError
naming the package to install for a missing binary, never a silent no-op.

`cmd` is duck-typed: any object with .action, .target and .in_ works. The
effective target resolves per the focused app like the text executor's paste
chord (per-app override, else global; unknown apps never get a guess).
runner/finder are the headless test seam: with them injected, run() never
execs and tests prove exact argv without an X session. `catalog` is the
same kind of seam for `open_app` — an apps.AppCatalog — and the installed
apps are read from the standard directories when it is not given.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from itertools import count
from typing import NamedTuple

import reactivex as rx
from reactivex import operators as op
from reactivex.abc import DisposableBase, SchedulerBase
from reactivex.subject import Subject

from . import apps, atspi, events, hints, identity
from .lane import named_lane
from .overlay_helper import OverlayHelper
from .text import chord_for_app

# One subprocess guard per action: these binaries return immediately (key
# injection, a dbus call, a job handoff), so a wedged one means the session
# is broken — fail loudly at the timeout rather than wedge the daemon.
_RUN_TIMEOUT_S = 10.0

# Window frame axes: (x, y, w, h) - move touches (0, 1), resize (2, 3).
_WIDTH_AXIS = 2
# A rect travels as four fields (x, y, w, h) — the same shape hints.py's
# rows carry.
_RECT_FIELDS = 4
# Rect overlap thinner than this in either axis is a sliver, not an intersection.
_MIN_INTERSECTION_PX = 8

# The executors of the command-map contract; grammar.py validates against
# this set, run() re-checks as belt-and-braces. `mode`, `hotword` and
# `insert` are the exceptions: daemon-owned state and daemon-owned text
# delivery, intercepted by deliver() before run() — listed here so the map
# may carry them and the fall-through below can refuse them loudly.
ACTIONS = (
    "keys",
    "kde",
    "launch",
    "atspi",
    "move_window",
    "geometry",
    "mode",
    "hotword",
    "insert",
    "open_app",
    "focus_window",
    "grid",
)

# Named activation talks to the accessibility bus through the daemon's one
# AtspiHub — a module singleton set once at startup, because `run()`'s
# signature is the router's contract and every existing caller (and test)
# passes only the keys/kde/launch parameters. Tests inject hub= per call
# instead.
_hub: atspi.AtspiHub | None = None


def set_hub(hub: atspi.AtspiHub | None) -> None:
    """Install the process-wide AtspiHub (src/linux_voice_access/atspi.py). The
    daemon calls this once at startup, before it runs the hub as its state
    producer. The executors read the hub's capture state (PENDING or
    VALID(snapshot)) and hold no tree of their own, so there is nothing here
    to tear down."""
    global _hub
    _hub = hub


def get_hub():
    """The installed AtspiHub, or None when the daemon never wired one."""
    return _hub


# Key delivery backends for `keys`: xdotool injects via XTEST and needs an X
# server; uinput writes to a kernel virtual keyboard (uinput.py) and survives
# Wayland. kde and launch go over the session bus / systemd and are
# backend-independent.
BACKENDS = ("xdotool", "uinput")


def validated_delivery_backend(value: object) -> str:
    """Validate a backend name. Any other value is an error rather than a
    silent fallback — which backend injects keystrokes is a behaviour the
    owner has to spell correctly (same rule as the segmentation readers)."""
    name = str(value)
    if name not in BACKENDS:
        raise ValueError(
            f"delivery backend {name!r} is not supported: known "
            f"{', '.join(BACKENDS)} — config key "
            "[delivery].backend"
        )
    return name


# The uinput device node; not writable means the udev rule or the module
# is missing, and the installer script does both.
_UINPUT_DEV = "/dev/uinput"

# kde fires a configured global shortcut through KGlobalAccel's own DBus API:
# <qdbus> org.kde.kglobalaccel /component/<component>
# org.kde.kglobalaccel.Component invokeShortcut <name>. The binary ships
# under three names: qdbus-qt6 (Fedora), qdbus6 (Arch et al) and qdbus (Qt5).
# kdotool is deliberately NOT in this chain: it has no `shortcut` command.
# Shortcut identity is component + internal name: the path is
# "/component/"+component and invokeShortcut looks the name up by QAction
# objectName, not by display text.
_KDE_TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")
_KGA_SERVICE = "org.kde.kglobalaccel"
_KGA_IFACE_METHOD = "org.kde.kglobalaccel.Component.invokeShortcut"

# Fedora package per binary, so every failure message names what to install.
_PACKAGES = {
    "xdotool": "xdotool",
    "qdbus-qt6": "qdbus-qt6",
    "qdbus6": "qdbus-qt6",
    "qdbus": "qdbus-qt5",
    "systemd-run": "systemd",
    "kdotool": "kdotool",
    "kscreen-doctor": "libkscreen",
}

# The one launch route, shared by `launch` and `open_app`: systemd-run
# --user --collect so the app outlives the daemon, "--" so no app
# argument can be read as a systemd-run option. What differs is only
# where the argv behind "--" comes from: the map's target, or a catalog
# entry's Exec. Never a shell on either side.
_LAUNCH_PREFIX = ["systemd-run", "--user", "--collect", "--"]


def _missing_binary_message(binary: str) -> str:
    package = _PACKAGES.get(binary)
    if package is None:
        return f"{binary} not found"
    return f"{binary} not found — dnf install {package}"


def _kde_tools_missing_message() -> str:
    return "none of " + ", ".join(_KDE_TOOLS) + " found — dnf install " + _PACKAGES["qdbus6"]


def _uinput_device_missing_message() -> str:
    return (
        f"{_UINPUT_DEV} is not writable — run "
        "scripts/install-uinput-rule.sh (uaccess tag + module load), "
        "then restart the daemon"
    )


# move_window hands the focused window to a desktop through kdotool's
# set_desktop_for_window — a WINDOW operation, the lane kdotool is valid for
# (it stays excluded from shortcut firing only). The window id must come from
# kdotool itself: its id space is KWin's internalId, NOT an X11 window id,
# and its window actions match that id verbatim, so any foreign id is a
# silent no-op. The desktop number is the SPOKEN one (1..10, the ten blessed
# number words): kdotool looks up KWin's x11DesktopNumber, which KWin
# assigns as `position + 1`, so "desktop one" already addresses the first
# desktop — no xdotool-style 0-based shift. MOVE ONLY: the view does not
# follow the window; going to it is the shipped `desktop <number>` verb.
_DESKTOP_MIN, _DESKTOP_MAX = 1, 10


def _validated_desktop_number(target: str) -> int:

    try:
        number = int(target)
    except ValueError:
        number = _DESKTOP_MIN - 1
    if not _DESKTOP_MIN <= number <= _DESKTOP_MAX:
        raise ValueError(
            f"move_window target {target!r} must be a desktop number "
            f"{_DESKTOP_MIN}..{_DESKTOP_MAX} — map validation should have "
            "rejected it"
        )
    return number


def active_window_id(runner=subprocess.run) -> str | None:
    """The window a `move_window` or `geometry` command acts on: the active
    window's id in kdotool's own id space, read with `kdotool
    getactivewindow` — one argv-only subprocess through the same runner seam
    as the actions, no X connection and no new dependency. A nonzero exit —
    no active window, or no KWin to ask — is None, and run() turns that
    into the loud raise the router contract demands (consumed utterance,
    never a paste fallback)."""
    try:
        proc = runner(["kdotool", "getactivewindow"], timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        raise RuntimeError(_missing_binary_message("kdotool")) from None
    if proc.returncode != 0:
        return None
    first = (proc.stdout or b"").decode("utf-8", "replace").split("\n", 1)[0]
    return first.strip() or None


# --- the geometry lane -----------------------------------------------------

# Halves, corners, maximize and window-to-next-screen ride KWin's own
# actions through the `kde` lane. The thirds/two-thirds bands and center have
# no native action on either stack, so `geometry` computes the rect itself:
# reads the window size and the one enabled output's rect, does the
# arithmetic, applies it with kdotool's window ops. The screen rect comes
# from `kscreen-doctor -o` — both stacks answer the same "Geometry: x,y WxH"
# line; kdotool v0.2.3 has no getdisplaygeometry and an id-less lane must
# never inherit xdotool. The target grammar is this closed set:
# "<side>-third", "<side>-two-thirds", "center". Bands span the full axis
# perpendicular to their edge and pin the far border to the screen edge, so
# a rounding remainder never leaves a gap.
_GEOMETRY_TARGETS = (
    "left-third",
    "left-two-thirds",
    "right-third",
    "right-two-thirds",
    "top-third",
    "top-two-thirds",
    "bottom-third",
    "bottom-two-thirds",
    "center",
)

# kdotool prints "Window {id}" + Position + "Geometry: WxH"; kscreen-doctor
# prints one block per output with "\tGeometry: x,y WxH". The two Geometry
# lines differ by that origin pair, which is the whole regex difference. At a
# fractional Wayland scale kdotool answers LOGICAL units, which can be
# decimals, so a number carries an optional fractional part and is rounded
# (round(), so one read always yields one argv) on its way to the window
# ops; an int-truncated read would leave a centered window off center. The
# Position pair is signed and also printed as a float.
_SIZE_PART = r"\d+(?:\.\d+)?"
_ORIGIN_PART = r"-?\d+(?:\.\d+)?"
_WINDOW_GEOMETRY = re.compile(rf"^[^\S\n]*Geometry: ({_SIZE_PART})x({_SIZE_PART})$", re.M)
# The window's own Position line: the read-back needs it to prove a
# placement landed (see _verify_placement).
_WINDOW_POSITION = re.compile(rf"^[^\S\n]*Position: ({_ORIGIN_PART}),({_ORIGIN_PART})$", re.M)
_SCREEN_GEOMETRY = re.compile(
    rf"^[^\S\n]*Geometry: ({_ORIGIN_PART}),({_ORIGIN_PART})"
    rf" ({_SIZE_PART})x({_SIZE_PART})$",
    re.M,
)
# kscreen-doctor has kept the output rect integral at every scale measured
# so far; the decimals here are readiness for a KWin that starts reporting
# the layout rect unrounded. kscreen-doctor wraps its key words in SGR color
# codes even when stdout is a pipe, so every structural anchor of the parse
# would sit behind an escape — strip first.
_ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")

# Stack gate (mirrors the overlay gate below): KWin's "Window Restore"
# action is kwin_wayland-only. [kwin] carries it on the wayland guest and not
# at all on the x11 guest, and a live invokeShortcut on kwin_x11 left a
# maximized and a quick-tiled window exactly where they were — exit 0, no
# effect: kglobalacceld drops unknown names SILENTLY. So the `restore` map
# row must name the refusal on X11, never no-op. The daemon wires the gate
# from the same XDG_SESSION_TYPE read as the overlay gate; True is the
# unwired-process default, like the overlay's.
_WAYLAND_ONLY_KDE = frozenset({"kwin/Window Restore"})
_wayland_only_allowed = True


def set_wayland_only_allowed(allowed: bool) -> None:
    """Install the stack gate for map rows whose KDE action exists only on
    kwin_wayland: False makes those phrases raise the named refusal
    instead of firing a shortcut the compositor does not know."""
    global _wayland_only_allowed
    _wayland_only_allowed = bool(allowed)


# kde targets where KWin acts on the ACTIVE window and silently drops the
# action when there is none — kglobalacceld accepts invokeShortcut and exits
# 0 either way. The executor asks `kdotool getactivewindow` first (the wired
# focus() when the caller passes one, else the live read) and refuses loudly
# like move_window/geometry.
_KDE_NEEDS_ACTIVE = frozenset({"kwin/Window to Next Screen", "kwin/Window to Previous Screen"})


def _run_tool_for_stdout(runner, argv, target: str) -> str:

    try:
        proc = runner(argv, timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        raise RuntimeError(_missing_binary_message(argv[0])) from None
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(
            f"{argv[0]} {target!r} exited {proc.returncode}"
            + (f": {detail[:200]}" if detail else "")
        )
    return (proc.stdout or b"").decode("utf-8", "replace")


def _logical_unit_number(value: str) -> int:
    # At a fractional scale kdotool answers decimals; rounding once here means
    # every argv the lane emits carries whole numbers in kdotool's own
    # (logical) units.
    return round(float(value))


def _window_frame_from_geometry_output(out: str) -> tuple[int, int, int, int]:

    geometry_match = _WINDOW_GEOMETRY.search(out)
    if not geometry_match:
        raise RuntimeError(
            f'kdotool getwindowgeometry answered no "Geometry: WxH" line: {out[:200]!r}'
        )
    position_match = _WINDOW_POSITION.search(out)
    if not position_match:
        raise RuntimeError(
            f'kdotool getwindowgeometry answered no "Position: x,y" line: {out[:200]!r}'
        )
    return (
        _logical_unit_number(position_match.group(1)),
        _logical_unit_number(position_match.group(2)),
        _logical_unit_number(geometry_match.group(1)),
        _logical_unit_number(geometry_match.group(2)),
    )


def _enabled_screen_rect_from_output(out: str) -> tuple[int, int, int, int]:
    # Zero or several enabled geometries raise — which screen the speaker
    # means is not a thing to guess.
    rects: list[tuple[int, int, int, int]] = []
    stripped = _ANSI_SGR.sub("", out)
    for block in re.split(r"(?m)^Output:", "\n" + stripped)[1:]:
        if not re.search(r"(?m)^[^\S\n]*enabled$", block):
            continue
        geometry_match = _SCREEN_GEOMETRY.search(block)
        if geometry_match:
            rects.append(
                (
                    _logical_unit_number(geometry_match.group(1)),
                    _logical_unit_number(geometry_match.group(2)),
                    _logical_unit_number(geometry_match.group(3)),
                    _logical_unit_number(geometry_match.group(4)),
                )
            )
    if len(rects) != 1:
        raise RuntimeError(
            "the geometry verbs place against one screen — "
            f"kscreen-doctor -o reported {len(rects)} enabled "
            "outputs"
        )
    return rects[0]


def _placement_rect(
    target: str, screen: tuple[int, int, int, int], size: tuple[int, int]
) -> tuple[int, int, int, int]:

    screen_x, screen_y, w_screen, h_screen = screen
    if target == "center":
        size_w, size_h = size
        return (
            screen_x + (w_screen - size_w) // 2,
            screen_y + (h_screen - size_h) // 2,
            size_w,
            size_h,
        )
    side, fraction = target.split("-", 1)
    num = 2 if fraction == "two-thirds" else 1
    if side in ("left", "right"):
        band = w_screen * num // 3
        edge_x = screen_x if side == "left" else screen_x + w_screen - band
        return edge_x, screen_y, band, h_screen
    band = h_screen * num // 3
    edge_y = screen_y if side == "top" else screen_y + h_screen - band
    return screen_x, edge_y, w_screen, band


# Two kdotool window ops in a row are not one transaction: KWin re-positions
# a window while it resizes it, and a windowmove issued in the same burst as
# a windowsize is dropped sometimes (measured: size-then-move pairs lose the
# move; move-then-size pairs do not). So the move goes first, and the
# read-back below decides whether the placement landed — two exit codes never
# proved a window moved.
_GEOMETRY_TOLERANCE_PX = 2  # kdotool answers 340.8 for a 341 request at
# scale 1.25 and KWin rounds the other way; one
# fractional-scale step either side is the same
# placement
_GEOMETRY_SETTLE_TRIES = 6  # a mismatch is polled, never slept through
_GEOMETRY_SETTLE_S = 0.2  # a matching first read costs no sleep at all


def _read_window_frame(runner, window_id: str, target: str) -> tuple[int, int, int, int]:

    out = _run_tool_for_stdout(runner, ["kdotool", "getwindowgeometry", window_id], target)
    return _window_frame_from_geometry_output(out)


def _all_axes_within_tolerance(
    actual: tuple[int, int, int, int],
    want: tuple[int, int, int, int],
    axes: tuple[int, ...] = (0, 1, 2, 3),
) -> bool:

    return all(abs(actual[axis] - want[axis]) <= _GEOMETRY_TOLERANCE_PX for axis in axes)


def _read_window_frame_until_settled(
    runner,
    window_id: str,
    target: str,
    want: tuple[int, int, int, int],
    axes: tuple[int, ...] = (0, 1, 2, 3),
) -> tuple[int, int, int, int]:
    # kdotool can answer one of these reads with EMPTY stdout during the same
    # burst of window ops in which it drops a move, so an unreadable read is
    # polled through; only a settle window of nothing but bad reads raises.
    tries = _GEOMETRY_SETTLE_TRIES + 1
    got: tuple[int, int, int, int] | None = None
    last: RuntimeError | None = None
    for attempt in range(tries):
        try:
            got = _read_window_frame(runner, window_id, target)
        except RuntimeError as bad:
            last = bad
        else:
            last = None
            if _all_axes_within_tolerance(got, want, axes):
                break
        if attempt + 1 < tries:
            time.sleep(_GEOMETRY_SETTLE_S)
    if got is None:
        raise last or RuntimeError(f"kdotool getwindowgeometry never answered for {target!r}")
    return got


def _move_window(runner, window_id: str, target: str, want: tuple[int, int, int, int]) -> None:
    _run_tool_for_stdout(
        runner, ["kdotool", "windowmove", window_id, str(want[0]), str(want[1])], target
    )


def _resize_window(runner, window_id: str, target: str, want: tuple[int, int, int, int]) -> None:
    _run_tool_for_stdout(
        runner, ["kdotool", "windowsize", window_id, str(want[2]), str(want[3])], target
    )


def _verify_placement(
    runner,
    window_id: str,
    target: str,
    want: tuple[int, int, int, int],
    before: tuple[int, int, int, int],
    axes: tuple[int, ...] = (0, 1, 2, 3),
) -> None:
    # `axes` is what the verb commands: a band verb commands position AND
    # size, center only position — re-asserting center's size axes would
    # resize what "center" said to leave alone. Naming the before/after
    # geometry matters: a dropped move with exit code 0 is otherwise invisible.
    got = _read_window_frame_until_settled(runner, window_id, target, want, axes)
    if _all_axes_within_tolerance(got, want, axes):
        return
    if 0 in axes and not _all_axes_within_tolerance(got, want, (0, 1)):
        _move_window(runner, window_id, target, want)
    if _WIDTH_AXIS in axes and not _all_axes_within_tolerance(got, want, (2, 3)):
        _resize_window(runner, window_id, target, want)
    got = _read_window_frame_until_settled(runner, window_id, target, want, axes)
    if not _all_axes_within_tolerance(got, want, axes):
        raise RuntimeError(
            f"kdotool could not hold {target!r} at {want} — the "
            f"window read {got} after the retry (it was {before} "
            "before the placement)"
        )


def _run_geometry(target: str, runner, finder, focus) -> None:
    # Fixed read-then-write order, all through the one runner seam. The id
    # must be kdotool's internalId — a foreign id is a silent no-op. Writes
    # go windowmove then windowsize (see the note above
    # _GEOMETRY_TOLERANCE_PX); center moves only, never resizes.
    if target not in _GEOMETRY_TARGETS:
        raise ValueError(
            f"geometry target {target!r} must be one of "
            f"{', '.join(_GEOMETRY_TARGETS)} — map validation should have "
            "rejected it"
        )
    if not finder("kdotool"):
        raise RuntimeError(_missing_binary_message("kdotool"))
    if not finder("kscreen-doctor"):
        raise RuntimeError(_missing_binary_message("kscreen-doctor"))
    window_id = focus() if focus is not None else active_window_id(runner)
    if not window_id:
        raise RuntimeError("no active window to place — kdotool getactivewindow answered nothing")
    before = _read_window_frame(runner, window_id, target)
    screen = _enabled_screen_rect_from_output(
        _run_tool_for_stdout(runner, ["kscreen-doctor", "-o"], target)
    )
    want = _placement_rect(target, screen, before[2:])
    _move_window(runner, window_id, target, want)
    if target != "center":
        _resize_window(runner, window_id, target, want)
    # center commands a position only; every other target commands the band
    # itself, size included.
    _verify_placement(
        runner, window_id, target, want, before, (0, 1) if target == "center" else (0, 1, 2, 3)
    )


def available(
    action: str, finder=shutil.which, *, backend: str = "xdotool", access=os.access, hub=None
) -> tuple[bool, str]:
    """(ok, why_not) for one action. Called at startup so the daemon can warn
    about an unrunnable map once instead of failing on every utterance.
    `launch` is always ok: systemd-run ships with systemd, and a runtime
    failure (bad binary in the target) surfaces honestly from run().
    `open_app` is always ok for the same reason — its catalog read can
    only answer with a refusal by name, never with a missing tool.
    For `keys` the backend decides what readiness means: xdotool looks for
    the binary, uinput looks for a writable /dev/uinput — `access` is the
    probe seam for tests. `atspi` asks the wired hub (else the module's own
    probe): enabled in [atspi] and an AT-SPI client importable — probing
    imports only, so answering never needs a bus."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = validated_delivery_backend(backend)
    if action == "keys":
        if backend == "uinput":
            # No binary involved: the kernel device IS the tool, so an
            # xdotool probe would lie about this path's readiness.
            if access(_UINPUT_DEV, os.W_OK):
                return True, ""
            return False, _uinput_device_missing_message()
        return (True, "") if finder("xdotool") else (False, _missing_binary_message("xdotool"))
    if action == "kde":
        if any(finder(tool) for tool in _KDE_TOOLS):
            return True, ""
        return False, _kde_tools_missing_message()
    if action == "move_window":
        # The one tool of this lane is kdotool: it resolves the active
        # window AND applies the desktop, over KWin scripting.
        return (True, "") if finder("kdotool") else (False, _missing_binary_message("kdotool"))
    if action == "geometry":
        # The arithmetic lane needs both of its tools: kdotool for the
        # window ops, kscreen-doctor for the one screen rect the placement
        # is computed against.
        if not finder("kdotool"):
            return False, _missing_binary_message("kdotool")
        if not finder("kscreen-doctor"):
            return False, _missing_binary_message("kscreen-doctor")
        return True, ""
    if action == "atspi":
        # The wired hub answers (it can, it tried); with none, the module's
        # own probe says whether this interpreter could. `hub=` is the test
        # seam — the AT-SPI client question is not a binary on PATH, so it
        # deliberately does not reuse `finder`.
        wired = hub if hub is not None else _hub
        why = wired.reason if wired is not None else atspi.activation_readiness()[1]
        return (True, "") if not why else (False, f"atspi: {why}")
    if action == "focus_window":
        # The lane's one tool is a qdbus client — the same binary chain the
        # `kde` lane probes; the bus call itself can only answer with a
        # refusal, never with a missing tool.
        if any(finder(tool) for tool in _KDE_TOOLS):
            return True, ""
        return False, _kde_tools_missing_message()
    return True, ""


def run(
    cmd,
    app_class: str | None,
    runner=subprocess.run,
    finder=shutil.which,
    *,
    backend: str = "xdotool",
    keyboard=None,
    arg: str | None = None,
    hub: atspi.AtspiHub | None = None,
    catalog: apps.AppCatalog | None = None,
    trace: dict[str, object] | None = None,
    focus=None,
) -> None:
    """Execute one routed command against the focused app's WM_CLASS class
    (lower-cased, or None). Raises RuntimeError when the tool is missing,
    vanished or exits nonzero — naming the tool, the target (config, safe to
    log; transcripts never are) and the exit code — and ValueError for an
    action outside the contract, which map validation should have prevented.
    backend/keyboard steer the `keys` delivery: "uinput" sends the resolved
    chord through the daemon's open VirtualKeyboard (no subprocess), anything
    else keeps the xdotool argv path. An unknown backend name fails loudly
    like a config typo, never as a silent fallback.

    arg/hub belong to `atspi`: `arg` is the spoken name of the element
    (`click save as` -> "save as"), `hub` the AtspiHub to walk — the startup
    singleton when it is not given — and `trace` the debug capture's dict for
    the same lane (ignored by every other action). `keyboard` reaches the
    atspi lane too: it is the same VirtualKeyboard the uinput `keys` path
    uses, and the only way a selection click can press Return to open its
    row; None (the xdotool backend) means that lane honestly reports "no
    keyboard" and stays unpressed. Every outcome that is not an activation is
    a raise with the sentence to say back to the owner, so the router's
    loud-and-consumed rule covers this lane for free.

    focus belongs to `move_window` and `geometry`: a callable answering the
    active window's kdotool id (or None when nothing is active) — the test
    seam and daemon override. With it absent the id is read live with
    `kdotool getactivewindow` through `runner` (see active_window_id).

    `catalog` belongs to `open_app`: a built apps.AppCatalog (the test seam),
    read afresh from the standard desktop directories when it is not given.
    There `arg` is the app name spoken after the verb; the ladder decides —
    exactly one app is launched through the launch route, anything else
    raises the refusal sentence naming what the catalog found.

    For `focus_window` `arg` is the window name spoken after the verb, and
    runner/finder are again the seams (the lane is KWin's `/WindowsRunner`
    over qdbus): exactly one window activates, several number a pick card
    and a later utterance's number word raises that candidate, anything
    else raises the refusal sentence — no window changes on ambiguity or
    a bus that will not answer."""
    action = cmd.action
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = validated_delivery_backend(backend)
    target = chord_for_app(app_class, cmd.target, cmd.in_)

    if action == "atspi":
        _run_atspi(
            hub if hub is not None else _hub, target, app_class, arg, trace, keyboard=keyboard
        )
        return
    if action == "geometry":
        # A fixed chain of reads and writes, not one argv — see
        # _run_geometry. Every step through the same runner/finder seams.
        _run_geometry(target, runner, finder, focus)
        return
    if action == "mode":
        # Router-mode switches are daemon-owned state; deliver() intercepts
        # the action before ever calling run(). Reaching here means a router
        # without that intercept — refuse loudly instead of falling through
        # to `launch` and trying to execute a binary named after the mode.
        raise RuntimeError(
            "action 'mode' is daemon-owned and must be intercepted before executors.run"
        )
    if action == "hotword":
        # Wake/sleep switches are daemon-owned capture state;
        # deliver() intercepts the action before ever calling run(). Same
        # refusal reasoning as `mode`: never fall through to an executor.
        raise RuntimeError(
            "action 'hotword' is daemon-owned and must be intercepted before executors.run"
        )
    if action == "insert":
        # Punctuation insertion is dictation delivery: the paste
        # gate, the overview route and the clipboard config all live in
        # the daemon, so deliver() inserts the payload before run() is
        # ever reached. Same refusal reasoning as `mode`: never fall
        # through to an executor that could bypass the paste gate.
        raise RuntimeError(
            "action 'insert' is daemon-owned and must be intercepted before executors.run"
        )
    if action == "grid":
        # The voice-mouse grid is daemon-owned dialogue state (grid.py):
        # the session lives on the effect lane and its utterances are
        # swallowed before routing, so deliver() intercepts the action
        # before ever calling run(). Same refusal reasoning as `mode`.
        raise RuntimeError(
            "action 'grid' is daemon-owned and must be intercepted before executors.run"
        )
    if action == "keys" and backend == "uinput":
        # The per-app override resolved above applies identically on both
        # backends. No runner/finder here at all: the daemon opened the
        # keyboard at startup, so None can only be a wiring bug — an
        # honest RuntimeError beats a misleading "dnf install" suggestion.
        if keyboard is None:
            raise RuntimeError(
                "uinput backend but no keyboard wired — daemon "
                "bug (executors.run needs keyboard=...)"
            )
        # A space-separated target (e.g. "Return Return" for a paragraph
        # break) is a sequence: one chord per token, in map order.
        for chord in target.split():
            keyboard.send_chord(chord)
        return
    if action == "keys":
        if not finder("xdotool"):
            raise RuntimeError(_missing_binary_message("xdotool"))
        # One argv token per keysym: xdotool presses space-separated
        # keys in order, and a sequence target carries its own spaces.
        argv = ["xdotool", "key", *target.split()]
    elif action == "kde":
        tool = next((tool_name for tool_name in _KDE_TOOLS if finder(tool_name)), None)
        if tool is None:
            raise RuntimeError(_kde_tools_missing_message())
        # target contract: "<component>/<internal shortcut name>", e.g.
        # "kwin/Overview" — the name kglobalacceld matches against, NOT the
        # System Settings display text ("Toggle Overview").
        component, sep, shortcut = target.partition("/")
        if not sep or not component or not shortcut:
            raise ValueError(
                f"kde target {target!r} must be '<component>/<shortcut "
                "name>', e.g. 'kwin/Overview' — map validation should have "
                "rejected it"
            )
        if target in _WAYLAND_ONLY_KDE and not _wayland_only_allowed:
            raise RuntimeError(
                f"{shortcut!r} is a kwin_wayland-only action (kwin_x11 does "
                "not register it, and KWin drops unknown shortcut names "
                "silently) — on X11, 'maximize' toggles a maximized window back"
            )
        if target in _KDE_NEEDS_ACTIVE:
            # Without this the phrase on an empty desktop is a silent no-op
            # with exit 0: refuse before the D-Bus call.
            window_id = focus() if focus is not None else active_window_id(runner)
            if not window_id:
                raise RuntimeError(
                    "no active window to move between "
                    "screens — kdotool getactivewindow "
                    "answered nothing"
                )
        argv = [tool, _KGA_SERVICE, f"/component/{component}", _KGA_IFACE_METHOD, shortcut]
    elif action == "move_window":
        if not finder("kdotool"):
            raise RuntimeError(_missing_binary_message("kdotool"))
        # Validate the desktop before anything is exec'd or asked (a broken
        # map entry must not spend a KWin round-trip), then the window the
        # move applies to — focus() when wired, else the live kdotool read.
        desktop = _validated_desktop_number(target)
        window_id = focus() if focus is not None else active_window_id(runner)
        if not window_id:
            raise RuntimeError(
                "no active window to move — kdotool getactivewindow answered nothing"
            )
        argv = ["kdotool", "set_desktop_for_window", window_id, str(desktop)]
    elif action == "open_app":
        # The one launch route again, argv from the catalog instead of the
        # map: resolve the spoken name, exec the entry's own Exec command.
        resolved = catalog if catalog is not None else apps.build_app_catalog()
        argv = [*_LAUNCH_PREFIX, *_open_app_argv(arg, resolved)]
    elif action == "focus_window":
        # A two-call bus lane (Match, then at most one Run), not one argv,
        # so it ends inside the lane like `geometry` and `atspi` do.
        _run_focus_window(arg, runner, finder)
        return
    else:  # launch: no presence precheck — systemd-run is always there.
        argv = [*_LAUNCH_PREFIX, *shlex.split(target)]

    try:
        proc = runner(argv, timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        # Binary vanished between which() and exec (or launch ran anyway and
        # systemd-run is gone): same honest message as the precheck.
        raise RuntimeError(_missing_binary_message(argv[0])) from None
    if proc.returncode != 0:
        # The tool's own stderr is the only diagnostic that distinguishes a
        # typo'd shortcut name ("No such method ...") from a dead session bus,
        # so it goes into the log line, trimmed and capped.
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(
            f"{argv[0]} {target!r} exited {proc.returncode}"
            + (f": {detail[:200]}" if detail else "")
        )


def _open_app_argv(arg: str | None, catalog: apps.AppCatalog) -> list[str]:
    """The `open <app>` ladder over the catalog: the owner's app aliases
    resolve first (config `[apps].aliases` and the map's launch rows),
    then exactly one catalog name must answer, and its Exec argv goes to
    the launch route. Every other outcome raises the refusal sentence —
    the loud-and-consumed rule of a failed command covers it, and nothing
    fires on ambiguity."""
    if not arg or not arg.strip():
        raise RuntimeError('open needs a name — say e.g. "open firefox"')
    aliased = _app_aliases.get(apps.app_key(arg))
    if aliased is not None:
        arg = aliased
    answer = catalog.resolve(arg)
    if answer.entry is not None:
        return list(answer.entry.exec_argv)
    raise RuntimeError(_open_app_refusal(arg, answer.candidates))


def _open_app_refusal(query: str, candidates: tuple[str, ...]) -> str:
    """The two named refusals: nothing installed answers the name, or too
    many do — the candidate names come from the catalog (the apps' words,
    at most `_AMBIGUITY_SHOWN` of them), so the speaker hears what to say
    differently."""
    if not candidates:
        return f"open: unknown app {query!r} — say the name of an installed program"
    shown = ", ".join(candidates[:_AMBIGUITY_SHOWN])
    extra = len(candidates) - _AMBIGUITY_SHOWN
    return (
        f"open: {query!r} matches more than one app — {shown}"
        + (f" and {extra} more" if extra > 0 else "")
        + "; name it more precisely"
    )


# --- the focus_window executor -------------------------------------------------
#
# KWin exports its window list to KRunner at `org.kde.KWin /WindowsRunner`
# (interface `org.kde.krunner1`) on both stacks; `Match` answers one entry
# per open window whose caption OR app name the term hits, `Run` acts on an
# entry id. The id carries the action: "<action>_<internal uuid>", where 0
# is activate — the only action this lane ever fires. The calls ride the
# same qdbus binary chain as `kde`, through the same runner/finder seams.

_KWIN_SERVICE = "org.kde.KWin"
_WINDOWS_RUNNER_PATH = "/WindowsRunner"
_WINDOWS_RUNNER_MATCH = "org.kde.krunner1.Match"
_WINDOWS_RUNNER_RUN = "org.kde.krunner1.Run"
_WINDOWS_RUNNER_ARRAY = "a(sssida{sv})"

# Placement, for the current-desktop-and-activity filter: the current
# desktop id is the VirtualDesktopManager property, the current activity
# the ActivityManager's answer, and per-window placement
# `getWindowInfo("<uuid>")` — a variant map whose `desktops` key is the
# window's desktop ids and whose `activities` key is the window's activity
# list. KWin stores an all-desktops (sticky) window as the EMPTY desktop
# set (src/window.h isOnAllDesktops), so an empty `desktops` list means
# "every desktop, this one included"; an empty or absent `activities` list
# means "every activity" (the key only exists in activity-enabled builds).
# A vanished window answers the empty map, and the empty map has no
# `desktops` key: placement unknown, which is never "place it".
_GET_CURRENT_DESKTOP = (
    "/VirtualDesktopManager",
    "org.freedesktop.DBus.Properties.Get",
    "org.kde.KWin.VirtualDesktopManager",
    "current",
)
_CURRENT_ACTIVITY = (
    "org.kde.ActivityManager",
    "/ActivityManager/Activities",
    "org.kde.ActivityManager.Activities.CurrentActivity",
)
_GET_WINDOW_INFO = ("org.kde.KWin", "/KWin", "org.kde.KWin.getWindowInfo")
_VARIANT_MAP = "a{sv}"

_WINDOWS_RUNNER_ENTRY = re.compile(
    r'\[Argument:\s*\(sssida{sv\}\)\s+"((?:[^"\\]|\\.)*)",\s*"((?:[^"\\]|\\.)*)"'
)
_VARIANT_STRINGLIST = re.compile(
    r'"(desktops|activities)"\s*=\s*\[Variant\(QStringList\):\s*\{([^}]*)\}'
)
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_QDBUS_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


class _WindowCandidate(NamedTuple):
    """One window the runner listed: the `Run` id and the caption the card
    numbers it under."""

    window_id: str
    caption: str


class _FocusPick:
    """The numbered card currently up. The candidates sit in the order the
    card numbers them, so a spoken number addresses exactly the window the
    card showed at that number — like the atspi pick session, but addressing
    window ids instead of element handles."""

    __slots__ = ("candidates",)

    def __init__(self, candidates: tuple[_WindowCandidate, ...]) -> None:
        self.candidates = candidates


_focus_pick: _FocusPick | None = None
_focus_pick_dismissed = Subject()  # the card's dismiss edge: ending a card
# means firing this, and the armed card's timeout subscription ends with it

#: The lane that owns the focus pick (the daemon passes its effect lane —
#: the utterance that arms the card, answers a number or cancels it runs
#: there). The card's expiry is scheduled on it, so the expiry is one more
#: utterance-shaped transition on the lane, not a foreign thread; until a
#: host wires a lane, an unanswered card only retires on the next search,
#: activation or focus change.
_focus_pick_lane: SchedulerBase | None = None


def set_focus_pick_scheduler(lane: SchedulerBase | None) -> None:
    """Wire the focus-pick owner lane (None clears it — tests and hosts
    without the daemon's schedulers)."""
    global _focus_pick_lane
    _focus_pick_lane = lane


#: How long an unanswered pick card stays up. Like the confirmation lane,
#: the window closes on a timer, not a poll: nobody is waiting on the card,
#: and one that outlives the search it came from only promises numbers
#: nobody asked for any more.
FOCUS_PICK_TIMEOUT_S = 15.0


def _focus_pick_expired(session: _FocusPick) -> None:
    # The armed card's timeout observable answers here, on the owner lane.
    # A card that was answered, replaced, or taken down dismissed itself
    # already — the subscription is gone by then — so this guard only
    # covers the answer racing a dismiss on the same lane.
    if _focus_pick is session:
        dismiss_focus_pick("timeout")


# App aliases: words the owner uses for apps when the desktop's own names
# do not match their vocabulary (`console` for Konsole, say). The table is
# built once at startup from two sources — the loaded map's `open <words>`
# launch rows and the config's `[apps].aliases` — and it serves both
# spoken-name lanes: `open <alias>` resolves it through the catalog to the
# app's Exec, and `switch to <alias>` retries the window query under the
# alias's app name. The keys are app_key-normalized alias words, the
# values app_key-normalized app names. Read-only lookups: a name the owner
# gave an app is a fact about their vocabulary, never a hint to launch.
_app_aliases: dict[str, str] = {}


def set_app_aliases(commands, extra: Mapping[str, str] | None = None) -> None:
    """Build the app-alias table: every `action = "launch"` map row
    phrases its target, so each `open <words>` phrase (`also` included)
    adds `<words> -> app`; the `extra` config aliases are merged on top
    (they win). Re-callable; empty inputs clear it."""
    aliases: dict[str, str] = {}
    for cmd in commands:
        if getattr(cmd, "action", "") != "launch":
            continue
        target = str(getattr(cmd, "target", "") or "").strip()
        if not target:
            continue
        app = target.split()[0].rsplit("/", 1)[-1]
        phrases = [str(cmd.say), *(str(alias) for alias in getattr(cmd, "aliases", ()) or ())]
        for phrase in phrases:
            if not phrase.startswith("open "):
                continue
            alias = apps.app_key(phrase[len("open ") :])
            if alias and app:
                aliases[alias] = apps.app_key(app)
    for alias, name in (extra or {}).items():
        key = apps.app_key(str(alias))
        value = apps.app_key(str(name))
        if key and value:
            aliases[key] = value
    global _app_aliases
    _app_aliases = aliases


def focus_pick_session():
    """The live focus pick (the numbered windows), or None when no card is
    up — the accessor the daemon, decide's probe and the tests share."""
    return _focus_pick


def dismiss_focus_pick(reason: str) -> bool:
    """Take the focus pick card down and forget its candidates: after
    `reason`, a number must not raise a window the card does not show.
    The reason is one of the fixed words ("cancelled", "timeout", "focus
    change", "activated", "replaced by a new search"), never transcript
    content."""
    global _focus_pick
    if _focus_pick is None:
        return False
    _focus_pick = None
    _focus_pick_dismissed.on_next(None)  # ends the armed card's timeout
    # A dead helper answers False and has no card to hide; the next
    # arm restarts it, same as the hint lane.
    overlay_draw(events.OverlayOp.HIDE_PICK)
    sys.stderr.write(f"{_PREFIX}focus pick dismissed ({reason})\n")
    return True


def _focus_bus_call(runner, argv: list[str]) -> tuple[str | None, str]:
    """One qdbus round trip, text mode like kwinscript's calls:
    (stdout, "") or (None, why_not). Nothing here raises — the lane names
    the failure in its own refusal sentence, and no window changes on the
    way out."""
    try:
        proc = runner(argv, capture_output=True, text=True, timeout=_RUN_TIMEOUT_S)
    except FileNotFoundError:
        return None, _missing_binary_message(argv[0])
    except subprocess.TimeoutExpired:
        return None, "the call timed out — KWin did not answer"
    if proc.returncode != 0:
        detail = str(proc.stderr or "").strip()
        return None, (
            f"{argv[0]} exited {proc.returncode}" + (f": {detail[:200]}" if detail else "")
        )
    return str(proc.stdout or ""), ""


def _qdbus_unescape(text: str) -> str:
    """Undo the quoting qdbus prints inside a double-quoted string."""
    return re.sub(r"\\([nrt\"\\])", lambda match: _QDBUS_ESCAPES[match.group(1)], text)


def _focus_parse_ranked(reply: str, query: str) -> list[tuple[int, str, str, str]]:
    """Parse one Match reply into rankable tuples (rank, normalized
    caption, window id, caption) with OUR rules, not the runner's ranking.
    Kept: activate-action ids only (the `0_` prefix — the runner's
    desktop matches and its keyword-chosen destructive actions never
    raise a window here), a non-empty id tail, a caption to show.
    Ordering is fixed: exact normalized caption, then prefix, then
    the rest (KWin's own filter already matched the caption or the app
    name — the reply carries only the caption, so a middle-of-caption or
    app-name hit keeps rank 2); inside a rank by normalized caption, then
    the window id. The normalizer is apps.app_key: NFKC + casefold, spaces
    and punctuation gone, no word dropped — the same match space as
    `open <app>`."""
    key = apps.app_key(query)
    ranked: list[tuple[int, str, str, str]] = []
    for raw_id, raw_caption in _WINDOWS_RUNNER_ENTRY.findall(reply):
        window_id = _qdbus_unescape(raw_id)
        caption = _qdbus_unescape(raw_caption)
        action, sep, window_tail = window_id.partition("_")
        if not sep or action != "0" or not window_tail:
            continue
        caption_key = apps.app_key(caption)
        if not caption_key:
            continue
        if caption_key == key:
            rank = 0
        elif caption_key.startswith(key):
            rank = 1
        else:
            rank = 2
        ranked.append((rank, caption_key, window_id, caption))
    return ranked


def _focus_merge_ranked(ranked: list[tuple[int, str, str, str]]) -> list[_WindowCandidate]:
    """Order and dedupe parsed entries from one or more Match rounds:
    one entry per window id, best rank first."""
    merged: list[_WindowCandidate] = []
    seen: set[str] = set()
    for _, _, window_id, caption in sorted(ranked):
        if window_id in seen:
            continue
        seen.add(window_id)
        merged.append(_WindowCandidate(window_id, caption))
    return merged


def _focus_query_round(
    tool: str, runner, query: str, term: str
) -> tuple[list[_WindowCandidate], str]:
    """One Match round against KWin's runner: (candidates, ""). A dead
    bus or a reply that is not a window list yields ([], fatal message)
    — the caller refuses and changes nothing."""
    reply, why = _focus_bus_call(
        runner,
        [tool, "--literal", _KWIN_SERVICE, _WINDOWS_RUNNER_PATH, _WINDOWS_RUNNER_MATCH, term],
    )
    if reply is None:
        return [], f"switch to: KWin's window list did not answer — {why}; no window was changed"
    if _WINDOWS_RUNNER_ARRAY not in reply:
        return [], (
            "focus: KWin's window list answered something that is not a "
            "window list — no window was changed"
        )
    return _focus_merge_ranked(_focus_parse_ranked(reply, query)), ""


def _focus_stringlists(reply: str) -> dict[str, tuple[str, ...]]:
    """The `desktops` and `activities` string lists of a getWindowInfo
    reply, keyed by name. A key absent from the reply is absent from the
    dict; a key with an empty list is the empty tuple — the two mean
    different things and the caller must not blur them."""
    lists: dict[str, tuple[str, ...]] = {}
    for name, body in _VARIANT_STRINGLIST.findall(reply):
        lists[name] = tuple(_qdbus_unescape(item) for item in _QUOTED.findall(body))
    return lists


def _focus_current_desktop(tool: str, runner) -> tuple[str | None, str]:
    """(desktop id, "") or (None, why): the VirtualDesktopManager's current
    desktop — the ruler the whole filter measures against. Failing this is
    systemic: without it no candidate can be judged, so the focus query
    must refuse, not guess."""
    answered, why = _focus_bus_call(runner, [tool, _KWIN_SERVICE, *_GET_CURRENT_DESKTOP])
    if answered is None:
        return None, f"the current desktop did not answer — {why}"
    desktop_id = answered.strip()
    if not desktop_id:
        return None, "the current desktop answered empty"
    return desktop_id, ""


def _focus_current_activity(tool: str, runner) -> str | None:
    """The current activity id, or None — None means ActivityManager did
    not answer (activities disabled or absent) and the caller then keeps
    only windows no activity restricts. Never fatal: Plasma without
    ActivityManager still has real windows on a real desktop."""
    answered, _ = _focus_bus_call(runner, [tool, *_CURRENT_ACTIVITY])
    return answered.strip() if answered is not None and answered.strip() else None


def _focus_window_placed_here(
    tool: str, runner, candidate: _WindowCandidate, desktop_id: str, activity_id: str | None
) -> tuple[bool, str]:
    """(visible here, "") for one candidate: kept when the window sits on
    the current desktop (sticky windows answer the empty desktop set and
    count as here), or is unrestricted to an activity this is not. A window
    whose placement KWin will not say (a call that failed, a map without
    the desktops key, a window that vanished mid-query) is NOT placed —
    unknown placement never raises a window. Returns (False, why_not) only
    for a systemic call failure, which aborts the whole query."""
    window_tail = candidate.window_id.partition("_")[2]
    # `--literal` or the map arrives in qdbus' compact form with no
    # `a{sv}` marker — the same flag the Match call needs.
    answered, why = _focus_bus_call(runner, [tool, "--literal", *_GET_WINDOW_INFO, window_tail])
    if answered is None:
        return False, f"{candidate.caption!r} placement did not answer — {why}"
    if _VARIANT_MAP not in answered:
        return False, f"{candidate.caption!r} placement is not a window map"
    lists = _focus_stringlists(answered)
    desktops = lists.get("desktops")
    if desktops is None:
        return False, ""  # no placement (vanished window): not placed
    if desktops and desktop_id not in desktops:
        return False, ""  # another desktop, not sticky
    activities = lists.get("activities", ())
    if activities and (activity_id is None or activity_id not in activities):
        return False, ""  # restricted to an activity this is not
    return True, ""


def _focus_here_only(
    tool: str, runner, candidates: list[_WindowCandidate]
) -> tuple[list[_WindowCandidate], str]:
    """The owner's placement rule: candidates the CURRENT desktop and the
    CURRENT activity show, nothing else — a window living on another
    desktop or another activity is never picked, never numbered, even
    though the runner listed it. Sticky (all-desktops) windows stay; a
    minimized window on this desktop stays. (kept, systemic_failure): a
    systemic failure (no current desktop, a placement call that died) is
    the caller's refusal, and no window changes on the way out."""
    if not candidates:
        return [], ""
    desktop_id, why = _focus_current_desktop(tool, runner)
    if desktop_id is None:
        return [], why
    activity_id = _focus_current_activity(tool, runner)
    kept: list[_WindowCandidate] = []
    for candidate in candidates:
        placed, why = _focus_window_placed_here(tool, runner, candidate, desktop_id, activity_id)
        if why:
            return [], why
        if placed:
            kept.append(candidate)
    return kept, ""


def _focus_off_desktop_refusal(query: str) -> str:
    """The refusal that distinguishes the two zeros: windows answering the
    name exist SOMEWHERE, just not where the speaker is — unlike the
    no-match refusal, which says nothing answered the name at all."""
    return (
        f"switch to: {query!r} has no window on this desktop — switch desktops, "
        "or say the name of a window you can see"
    )


def _focus_pick_candidate(query: str) -> _WindowCandidate | None:
    """The candidate a spoken number addresses, or None — None means the
    utterance is not a number the card numbers (out of range included), and
    the caller routes it as a fresh query, exactly as a number past the
    chips falls through to the element-name path."""
    if _focus_pick is None:
        return None
    num = hints.spoken_number(query)
    if num is None or not 1 <= num <= len(_focus_pick.candidates):
        return None
    return _focus_pick.candidates[num - 1]


def _focus_activate(
    candidate: _WindowCandidate, runner, finder, *, tool: str | None = None
) -> None:
    tool = tool or next((name for name in _KDE_TOOLS if finder(name)), None)
    if tool is None:
        raise RuntimeError(_kde_tools_missing_message())
    answered, why = _focus_bus_call(
        runner,
        [tool, _KWIN_SERVICE, _WINDOWS_RUNNER_PATH, _WINDOWS_RUNNER_RUN, candidate.window_id, ""],
    )
    if answered is None:
        raise RuntimeError(
            f"switch to: KWin did not raise {candidate.caption!r} (id {candidate.window_id}) — {why}"
        )
    sys.stderr.write(f"{_PREFIX}focused window {candidate.caption!r} (id {candidate.window_id})\n")
    dismiss_focus_pick("activated")


def _arm_focus_pick(candidates: list[_WindowCandidate]) -> None:
    """Number the candidates on the overlay and arm the pick. The card
    comes before the state: nothing is addressable until it is visible, and
    a card that will not draw leaves the refusal standing with no window
    changed. At most _PICK_MAX are numbered — the same ten the spoken-
    number dialogue stops at for elements."""
    shown = candidates[:_PICK_MAX]
    payload: dict[str, object] = {
        "title": "Focus which window?",
        "rows": [
            {"num": num, "text": candidate.caption} for num, candidate in enumerate(shown, start=1)
        ],
    }
    drawn = overlay_draw(events.OverlayOp.SHOW_PICK, payload)
    if not drawn.accepted:
        raise RuntimeError(
            "switch to: the pick overlay helper did not start — no window was changed"
            if drawn.error == "helper-start-failed"
            else "switch to: the pick overlay refused to draw — no window was changed"
        )
    global _focus_pick
    session = _FocusPick(tuple(shown))
    _focus_pick = session
    if _focus_pick_lane is not None:
        # One observable timeout per armed card: the timer answers once on
        # the owner lane, and take_until the dismiss edge ends the window
        # early — expiry and dismissal are the same single source, and no
        # timer handle is stored. Until a host wires a lane an unanswered
        # card still only retires on the next search, activation or focus
        # change (the documented no-lane behavior).
        rx.timer(FOCUS_PICK_TIMEOUT_S, scheduler=_focus_pick_lane).pipe(
            op.take_until(_focus_pick_dismissed)
        ).subscribe(lambda _tick, _pick=session: _focus_pick_expired(_pick))
    sys.stderr.write(
        f"{_PREFIX}switch to: {len(shown)} of {len(candidates)} windows match — say a number or 'cancel':\n"
    )
    for num, candidate in enumerate(shown, start=1):
        sys.stderr.write(f"{_PREFIX}{num} {candidate.caption}\n")


def _focus_x11_refusal(query: str, candidates: list[_WindowCandidate]) -> str:
    """The X11 branch: no layer-shell surface, no card — so the numbered
    dialogue cannot be shown honestly and the refusal names up to
    _AMBIGUITY_SHOWN captions instead of guessing. Nothing changed."""
    shown = ", ".join(candidate.caption for candidate in candidates[:_AMBIGUITY_SHOWN])
    extra = len(candidates) - _AMBIGUITY_SHOWN
    return (
        f"switch to: {query!r} matches more than one window — {shown}"
        + (f" and {extra} more" if extra > 0 else "")
        + "; name it more precisely (the numbered window list needs Wayland)"
    )


def _run_focus_window(arg: str | None, runner, finder) -> None:
    """The `switch to <name>` ladder over KWin's own window list, run on the
    windows the CURRENT desktop and activity show (see _focus_here_only):
    while a pick card is up a number word raises that candidate; otherwise
    the spoken name is Matched and re-filtered and re-ranked here — exactly
    one window activates, two or more arm the numbered card on Wayland and
    refuse by caption on X11, and none refuse — naming that the windows
    live on another desktop when the name matched somewhere but nowhere
    here (or a bus that will not answer, which changes no window either).
    There is no fallback to launching."""
    if not arg or not arg.strip():
        raise RuntimeError('switch to needs a name — say e.g. "switch to konsole"')
    query = arg.strip()
    candidate = _focus_pick_candidate(query)
    if candidate is not None:
        _focus_activate(candidate, runner, finder)
        return
    if _focus_pick is not None:
        # A number past the card (or any fall-through answer) is a fresh
        # query now, and a stale card must not keep promising numbers:
        # same fall-through the chips lane gives a number past the tags.
        dismiss_focus_pick("replaced by a new search")
    tool = next((name for name in _KDE_TOOLS if finder(name)), None)
    if tool is None:
        raise RuntimeError(_kde_tools_missing_message())
    # The runner matches literal substrings, so the spoken term goes out
    # as said first; only when nothing answers does the lane retry the
    # space-and-punctuation-free form (`libre wolf` -> `librewolf`, the
    # same match space as `open <app>`), then the app name the owner's
    # own `open <alias>` rows give the word (owner calls Konsole
    # "console", so `switch to console` must reach its window).
    matched, fatal = _focus_query_round(tool, runner, query, query)
    if fatal:
        raise RuntimeError(fatal)
    joined = apps.app_key(query)
    if not matched and joined != query:
        matched, fatal = _focus_query_round(tool, runner, query, joined)
        if fatal:
            raise RuntimeError(fatal)
    alias_app = _app_aliases.get(joined) if not matched else None
    if alias_app:
        matched, fatal = _focus_query_round(tool, runner, query, alias_app)
        if fatal:
            raise RuntimeError(fatal)
    if not matched:
        raise RuntimeError(
            f"switch to: no open window matches {query!r} — say the name of a running window"
        )
    candidates, placement_why = _focus_here_only(tool, runner, matched)
    if placement_why:
        raise RuntimeError(
            f"focus: KWin could not confirm which windows are on this "
            f"desktop — {placement_why}; no window was changed"
        )
    if not candidates:
        if matched:
            raise RuntimeError(_focus_off_desktop_refusal(query))
        raise RuntimeError(
            f"switch to: no open window matches {query!r} — say the name of a running window"
        )
    if len(candidates) == 1:
        _focus_activate(candidates[0], runner, finder, tool=tool)
        return
    if not _overlay_allowed:
        raise RuntimeError(_focus_x11_refusal(query, candidates))
    _arm_focus_pick(candidates)


# --- the atspi executor -------------------------------------------------------

# Log prefix: a named click and an xdotool failure must read alike in the
# journal. `_LIST_LIMIT` is how many elements the list route prints
# before stopping, `_AMBIGUITY_SHOWN` how many candidates an ambiguous
# name (atspi) or an ambiguous app name (open_app) names — enough to
# disambiguate by ear, short enough to stay one utterance.
_PREFIX = "linux_voice_access.executors: "
_LIST_LIMIT = 15
_AMBIGUITY_SHOWN = 3
_ATSPI_SUBS = (
    "click",
    "focus",
    "list",
    "show_numbers",
    "show_names",
    "hide_numbers",
    "right_click",
    "middle_click",
)

# The atspi subs that address an element (the click family) and the
# button each delivers with (VS-127): `click` fires the element's own
# action (doAction, app-side, left semantics), the buttoned rows deliver
# a REAL button event at the element's center and never a doAction —
# the ladder resolves the target identically, only delivery differs.
_BUTTON_SUBS = {"right_click": "right", "middle_click": "middle"}
_CLICK_SUBS = ("click", *(_BUTTON_SUBS))

# --- hint sessions -------------------------------------------------------------
#
# A hint session is the tag list currently drawn on the screen plus the one
# overlay helper that drew it. Module singletons, like `_hub`: the daemon is
# single-threaded around this lane, and the commands that read it (`show_*`
# build it, `click <number>` spends it, `hide_numbers` and a focus change
# tear it down) all run through this executor. Privacy is the walk's rule:
# every line logged here carries counts, tag numbers and fixed words only —
# never chip labels, never what the speaker said.

#: walk budget, not a legibility ceiling: the old one-screenful value of 40
#: cut real web pages and folders mid-list, so practical usage must never
#: hit it — it sits at the spoken-number table's ceiling (MAX_NUMBER):
#: everything taggable is addressable, and the cap remains only a
#: runaway-walk guard.
_HINT_CAP = hints.MAX_NUMBER

#: how many candidates a number dialogue will number. Ten is Windows
#: Voice Access's ceiling for its disambiguation list: past ten the speaker
#: cannot read the chips faster than they stack, so the "name it more
#: precisely" refusal is the better answer.
_PICK_MAX = 10

#: The session mode the dialogue sets. It is the daemon's whole branch: only
#: a `pick` session accepts a bare number as an utterance (a `show numbers`
#: session keeps a bare number as prose — its numbering is an addressing
#: aid, not a dialogue).
PICK_MODE = "pick"

# What a disambiguation attempt decided (see
# _disambiguate_spoken_element_name).
_DISAMBIG_DIALOGUE = "dialogue"  # chips up over the candidates, _session set
_DISAMBIG_FIRE = "fire"  # the fresh walk answered one element
_DISAMBIG_NONE = "none"  # the fresh walk answered nothing
_DISAMBIG_REFUSE = "refuse"  # no dialogue: today's ambiguity refusal


class _HintSession:
    mode: str
    nodes: dict[int, atspi.UINode]
    rects: dict[int, tuple[int, int, int, int]]

    __slots__ = ("mode", "nodes", "rects")

    def __init__(
        self,
        mode: str,
        nodes: dict[int, atspi.UINode],
        rects: dict[int, tuple[int, int, int, int]] | None = None,
    ) -> None:
        self.mode = mode
        self.nodes = nodes
        # The screen-space rect behind each tag (the element rect the chip
        # anchored to, already shifted by the walk's delta): the buttoned
        # click lane delivers its button at that center, the point the
        # speaker saw numbered.
        self.rects = rects if rects is not None else {}


_session: _HintSession | None = None
_overlay: OverlayHelper | None = None

# The overlay maps a Wayland layer-shell surface: the daemon calls
# set_overlay_allowed at startup from the same XDG_SESSION_TYPE read as the
# clipboard decision. True is the unwired-process default — a helper that
# cannot spawn in reality fails show() loudly anyway, and the unit lanes
# exercise the session without daemon startup.
_overlay_allowed = True


def set_overlay_allowed(allowed: bool) -> None:
    """Install the stack gate for the hint overlay: False makes
    `show_numbers`/`show_names` raise the not-available sentence and
    `hide_numbers` a silent no-op, the per-stack refusal pattern."""
    global _overlay_allowed
    _overlay_allowed = bool(allowed)


# Stack-independent safety gate: `[exec] confirm`. True (the default) makes
# a tier-2 destructive action raise `atspi.ConfirmRequiredError` instead of
# firing — the daemon's confirmation gate shows it and the spoken
# confirmation re-fires the stored element. False is the owner's opt-out:
# tier 2 fires on first contact, which is exactly why the value is read from
# config at startup and never guessed here. The never-permit catalog and the
# ACTION-name guard do not consult this flag.
_confirm_on = True


def set_confirm_enabled(enabled: bool) -> None:
    """Install `[exec] confirm` for the `atspi` lane."""
    global _confirm_on
    _confirm_on = bool(enabled)


# The pointer backend of the buttoned click lane (VS-127): the daemon
# wires the SAME instance grid.py drives, so the voice's two pointer
# routes (grid zones and named elements) read, move and click through
# one per-stack seam (grid.make_pointer_backend). None means the host
# wired nothing: right/middle click refuses by name and never degrades
# to a doAction or a left click. The grid session state itself stays
# grid.py's — this holder is the delivery seam only. The holder is
# deliberately unannotated: naming the type would mean importing grid.py
# here, and grid.py imports executors (its overlay calls).
_pointer_backend = None  # a grid.PointerBackend, or None (refuse by name)


def set_pointer_backend(backend) -> None:
    """Install the pointer delivery backend for the buttoned click lane
    (daemon startup, test seam); None restores the refusing default.
    `backend` is a grid.PointerBackend or None."""
    global _pointer_backend
    _pointer_backend = backend


def fire_confirmed(
    node: atspi.UINode, *, keyboard=None, trace: dict[str, object] | None = None
) -> str:
    """Fire the STORED element a confirmation was raised for: the same
    element the panel named, never a fresh match for the same words.

    The NAME guard is bypassed because this lane has already classified the
    name, shown it and heard the confirmation; the ACTION-name guard inside
    `hub.activate` still applies. Everything after the activation is the named
    click's own reporting, so a confirmed click reads like any other in the log
    and in the trace. Raises what the hub raises (a dead element, an
    action-name refusal) — the caller logs it, and nothing here substitutes a
    second-best element."""
    hub = _hub
    if hub is None:
        raise RuntimeError(
            "confirm fire but no hub wired — daemon bug (executors.set_hub at startup)"
        )
    fired = hub.activate(node, verb="click", tab_qualified=False, bypass_name_guard=True)
    _record_trace_fields(
        trace,
        verdict="FIRED",
        detail=f"confirmed {node.name!r} ({node.role} @ {node.path})",
        action=fired,
        action_index=_fired_action_index(node, fired),
    )
    line = f"{_PREFIX}clicked {node.name!r} ({node.role}) via {fired} [{node.path}] (confirmed)"
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        line += _press_return_to_open_row(hub, node, trace, keyboard)
    sys.stderr.write((line) + "\n")
    return fired


def set_overlay(helper: OverlayHelper | None) -> None:
    """Install the process-wide OverlayHelper (daemon configuration, test
    seam); None restores the lazy default instance."""
    global _overlay
    _overlay = helper


def get_overlay() -> OverlayHelper:
    """The helper the hint lane draws to: the installed one, else one built
    on first use — one helper per daemon, started lazily by the show path,
    and a helper that died is restarted there (start() checks alive first)."""
    global _overlay
    if _overlay is None:

        def _overlay_log(message: str) -> None:
            sys.stderr.write((_PREFIX + message) + "\n")

        _overlay = OverlayHelper(log=_overlay_log)
    return _overlay


# --- the display pipe: DisplayOp in, helper stdin out, DrawResult back ------
#
# One subscriber feeds the helper; every surface caller goes through
# overlay_draw(). The wire protocol (scripts/overlay_qt.py) is unchanged:
# the pipe calls the same OverlayHelper methods the call sites used to call
# inline, so request/response pairing on the helper's stdin has exactly one
# writer. observe_on moves the helper's blocking round trip onto the pipe's
# own thread, in call order. Both legs of a draw stay off the bus pump: the
# pump parks on a lane whenever a bus subscriber asks a surface for a card,
# and a draw that queued behind that parked pump could only be answered after
# the caller had given up on it.

_OVERLAY_LANE = named_lane("linux-voice-access-overlay")
_overlay_pipe: DisposableBase | None = None
_overlay_pipe_lock = threading.Lock()
_overlay_requests = count(1)


def _ensure_overlay_pipe() -> None:
    # overlay_draw runs on several lanes, so first-use needs a lock: two
    # racing ensures would leave two feeders writing the helper's stdin.
    global _overlay_pipe
    if _overlay_pipe is not None:
        return
    with _overlay_pipe_lock:
        if _overlay_pipe is None:
            _overlay_pipe = events.display_op.pipe(op.observe_on(_OVERLAY_LANE)).subscribe(
                on_next=_draw_display_op
            )


def _submit_overlay_op(display: events.DisplayOp) -> None:
    # Hand the op to the pipe's own subject instead of publishing it: the
    # publish dispatch runs on the bus pump, and a draw asked for by a bus
    # subscriber is asked for while that pump is parked waiting for the very
    # dispatch it would have to run. The lock keeps the handoff one op at a
    # time in call order, which is the order the pipe feeds the helper.
    with _overlay_pipe_lock:
        events.display_op.on_next(display)


def _as_panel(payload: dict[str, object] | list[dict[str, object]] | None) -> dict[str, object]:
    return payload if isinstance(payload, dict) else {}


def _draw_display_op(display: events.DisplayOp) -> None:
    # Runs on the pipe thread. A raising helper answers like a refusing
    # one — ok False, the reason named — and the pipe lives for the next
    # op; the answer goes out synchronously on this thread, never through
    # the pump, so a lane waiting for its draw can answer while the pump
    # waits on that same lane.
    kind = display.kind
    helper = get_overlay()
    painted = False
    error = ""
    try:
        if kind is events.OverlayOp.SHOW_CHIPS:
            chips = display.payload if isinstance(display.payload, list) else []
            painted = helper.start() and helper.show(chips)
        elif kind is events.OverlayOp.SHOW_CONFIRM:
            painted = helper.start() and helper.confirm(_as_panel(display.payload))
        elif kind is events.OverlayOp.SHOW_TOAST:
            painted = helper.start() and helper.show_toast(_as_panel(display.payload))
        elif kind is events.OverlayOp.SHOW_PICK:
            painted = helper.start() and helper.show_pick(_as_panel(display.payload))
        elif kind is events.OverlayOp.SHOW_GRID:
            painted = helper.start() and helper.show_grid(_as_panel(display.payload))
        elif not helper.alive():
            # A surface down needs no request to a dead helper: there is
            # nothing to take down (same answer the call sites gave).
            painted, error = False, "helper-dead"
        elif kind is events.OverlayOp.HIDE_CHIPS:
            painted = helper.hide()
        elif kind is events.OverlayOp.HIDE_CONFIRM:
            painted = helper.confirm_off()
        elif kind is events.OverlayOp.HIDE_TOAST:
            painted = helper.hide_toast()
        elif kind is events.OverlayOp.HIDE_GRID:
            painted = helper.hide_grid()
        else:
            painted = helper.hide_pick()
        if not painted and not error:
            # A show that never reached a helper failed at the start; a
            # show the helper answered False to refused to draw.
            error = "helper-start-failed" if not helper.alive() else "draw-refused"
    except Exception as failure:
        painted, error = False, f"helper-raised {failure.__class__.__name__}"
    events.draw_result.on_next(
        events.DrawResult(request=display.request, kind=kind, accepted=bool(painted), error=error)
    )


def overlay_draw(
    kind: events.OverlayOp, payload: dict[str, object] | list[dict[str, object]] | None = None
) -> events.DrawResult:
    """Hand one DisplayOp to the pipe and wait for its DrawResult — the
    fail-closed shape every surface call site uses. The wait is bounded by
    the helper's own answer timeout (the window a call site used to block on
    the stdin ack for); no answer, or a pipe nobody feeds, answers ok False:
    a panel that cannot be painted is no panel, and a card that cannot be
    drawn is no card."""
    _ensure_overlay_pipe()
    request = next(_overlay_requests)
    answered: list[events.DrawResult] = []
    done = threading.Event()

    def _answer(result: events.DrawResult) -> None:
        answered.append(result)
        done.set()

    subscription = events.draw_result.pipe(
        op.filter(lambda result: result.request == request),
        op.take(1),
    ).subscribe(on_next=_answer)
    try:
        _submit_overlay_op(events.DisplayOp(request=request, kind=kind, payload=payload))
        if done.wait(get_overlay().timeout) and answered:
            return answered[0]
        return events.DrawResult(request=request, kind=kind, accepted=False, error="draw-timeout")
    finally:
        subscription.dispose()


def hint_session():
    """The active session (mode + numbered nodes), or None when no chips are
    up — the accessor the click lane, the daemon and the tests share."""
    return _session


def dismiss_hint_session(reason: str) -> bool:
    """Hide the chips and forget the tags: after `reason`, a number must not
    fire the old window's elements again. The reason is one of the fixed
    words ("focus change", "hide numbers", "activated"), never transcript
    content. Returns whether a session was actually up."""
    global _session
    if _session is None:
        return False
    _session = None
    # A dead helper answers False here and has no chips to hide anyway;
    # the next show starts a fresh one.
    overlay_draw(events.OverlayOp.HIDE_CHIPS)
    sys.stderr.write(f"{_PREFIX}hint session dismissed ({reason})\n")
    return True


def _all_frames_reported_no_window_match(trace: dict[str, object] | None) -> bool:

    raw_frames = (trace or {}).get("frames")
    rows = raw_frames if isinstance(raw_frames, list) else []
    return bool(rows) and all(
        frame_row.get("reason") == "no-window-match" and not frame_row.get("walked")
        for frame_row in rows
    )


def _run_atspi(
    hub: atspi.AtspiHub | None,
    sub: str,
    app_class: str | None,
    arg: str | None,
    trace: dict[str, object] | None = None,
    *,
    keyboard=None,
) -> None:
    # The hint lane is decided BEFORE the walk. Exactly one outcome activates
    # an element; every other outcome RAISES with the sentence the owner needs
    # (a command that matched never becomes dictated prose). `trace` is filled
    # on the way out of EVERY branch, including the raising ones; with
    # trace=None nothing is built and behaviour is identical.
    if hub is None:
        raise RuntimeError(
            "atspi action but no hub wired — daemon bug (executors.set_hub at startup)"
        )
    reason = hub.reason
    if reason:
        _record_trace_fields(trace, verdict="ERROR", detail=reason)
        raise RuntimeError(f"atspi: {reason}")
    if sub not in _ATSPI_SUBS:
        raise ValueError(
            f"atspi target {sub!r} must be one of "
            f"{'|'.join(_ATSPI_SUBS)} — map validation should "
            "have rejected it"
        )
    app = app_class or "<no focused app>"
    if sub in ("show_numbers", "show_names"):
        if not _overlay_allowed:
            # Stack gate: the helper maps a Wayland layer-shell surface; on
            # X11 there is nothing to draw on.
            _record_trace_fields(trace, verdict="ERROR", detail="stack gate: X11")
            raise RuntimeError("hint overlay is not available on X11 yet")
        _show_hints(hub, sub.removeprefix("show_"), app_class, trace)
        return
    if sub == "hide_numbers":
        if not _overlay_allowed:
            _record_trace_fields(trace, verdict="ONE", detail="stack gate: X11, nothing up")
            return
        # One hide covers both chip styles: the session holds whichever mode
        # was shown, and the chips themselves carry no mode marker.
        gone = dismiss_hint_session("hide numbers")
        _record_trace_fields(
            trace,
            verdict="ONE",
            detail="hint session dismissed" if gone else "no hint session was up",
        )
        return
    if sub in _CLICK_SUBS and _session is not None and arg:
        # With chips on screen, a decoded number is an address, not a name.
        # This runs BEFORE the tree is read, straight off the session the chip
        # belongs to: the producer's snapshot may already describe a newer
        # tree, and the number was spoken against this one. A refused decode
        # ("click blue"), a number past the tags, or no session fall through
        # to the name path untouched.
        num = hints.spoken_number(arg)
        if num is not None:
            node = _session.nodes.get(num)
            if node is not None:
                if sub == "click":
                    _activate_hint(hub, num, node, trace, keyboard)
                else:
                    _deliver_hint_button(hub, num, node, _BUTTON_SUBS[sub], trace)
                return
    if _session is not None:
        # The tags on screen address the tree they were drawn from, and a
        # named command below reads the producer's current snapshot, which a
        # coalesced re-walk may have moved on. They come down first: a spoken
        # number must never fire an element it was not spoken against.
        dismiss_hint_session("replaced by a newer tree")
    # The tree is the state producer's, never a walk this command runs: the
    # leg reads the capture state as pure consumption. PENDING — a change
    # with no completed walk after it — cancels the command outright; VALID
    # hands over the snapshot the newest completed walk published.
    snapshot = _read_capture(hub, trace)
    nodes = list(snapshot.nodes)
    if not nodes and _all_frames_reported_no_window_match(trace):
        # The walk refused to pool a multi-window app it could not identify.
        # The refusal is its own sentence — "nothing matches that name" would
        # be a lie when the walk never looked.
        _record_trace_fields(trace, verdict="NONE", detail="no window match")
        raise RuntimeError(
            f"atspi: none of {app}'s windows matches the active title "
            f"{identity.active_window_title() or '<no caption>'!r} — nothing was walked; "
            "say it again after clicking into the window once"
        )

    if sub == "list":
        lines, total = hub.describe_actionable_nodes(nodes, limit=_LIST_LIMIT)
        if not lines:
            _record_trace_fields(
                trace, verdict="NONE", detail=f"nothing clickable for {app} (tree empty or absent)"
            )
            raise RuntimeError(
                f"atspi: nothing clickable for {app} — either it is not on "
                "the accessibility bus or its tree is empty; if it was "
                "running before the accessibility bus restarted, relaunch "
                "it (tests/bench/ATSPI-PROBE.md §1)"
            )
        # The list route resolves nothing, so its verdict is ONE in the
        # contract's sense: the route ended with an answer and fired nothing.
        _record_trace_fields(trace, verdict="ONE", detail=f"listed {len(lines)} of {total}")
        shown = str(len(lines)) + (f" of {total}" if total > len(lines) else "")
        sys.stderr.write(f'{_PREFIX}{shown} clickable in {app} — say "click <name>":\n')
        for line in lines:
            sys.stderr.write(f"{_PREFIX}{line}\n")
        return

    if not arg:
        _record_trace_fields(trace, verdict="NONE", detail=f"{sub} reached without a name")
        raise RuntimeError(f'atspi {sub} needs a name — say e.g. "{sub} ok"')
    matches = atspi.resolve(nodes, arg, hub.aliases, trace=trace)
    # No message here quotes the spoken name — it is transcript content, and
    # these lines land in the journal. The candidates, which are the app's
    # own element names, carry the whole diagnostic.
    if not matches:
        _record_trace_fields(trace, verdict="NONE", detail=f"no clickable element in {app} matched")
        raise RuntimeError(
            f'atspi: nothing clickable in {app} matches that name — say "show numbers"'
        )
    if len(matches) > 1 and sub == "click" and _overlay_allowed and len(matches) <= _PICK_MAX:
        # A multi-match click is a dialogue, not a dead end — chips on the
        # candidates and a spoken number answers
        # (`_disambiguate_spoken_element_name`). `focus`
        # keeps the plain refusal: the dialogue fires what it numbers, which
        # is what a click commands and not what a focus asked for. On X11
        # the whole lane is off, so an ambiguous name keeps today's sentence
        # there, unchanged.
        outcome, fresh = _disambiguate_spoken_element_name(hub, app, arg, trace)
        if outcome == _DISAMBIG_DIALOGUE:
            return
        if outcome == _DISAMBIG_FIRE:
            # _DISAMBIG_FIRE is returned only with the single fresh candidate.
            assert fresh is not None
            matches = [fresh]  # the tree settled: today's single-match path
        elif outcome == _DISAMBIG_NONE:
            _record_trace_fields(
                trace, verdict="NONE", detail=f"no clickable element in {app} matched"
            )
            raise RuntimeError(
                f'atspi: nothing clickable in {app} matches that name — say "show numbers"'
            )
    if len(matches) > 1:
        options = "; ".join(
            f"{match.name or '<unnamed>'} ({match.role} @ {match.path})"
            for match in matches[:_AMBIGUITY_SHOWN]
        )
        _record_trace_fields(trace, verdict="AMBIG", detail=f"{len(matches)} candidates")
        raise RuntimeError(
            f"atspi: that name is ambiguous ({len(matches)}): {options} — name it more precisely"
        )
    node = matches[0]
    if sub == "focus":
        if not hub.focus(node):
            _record_trace_fields(
                trace, verdict="ERROR", detail=f"{node.name!r} ({node.role}) exposes no focus path"
            )
            raise RuntimeError(f"atspi: {node.name!r} ({node.role}) exposes no way to focus it")
        _record_trace_fields(
            trace, verdict="ONE", detail=f"focused {node.name!r} ({node.role} @ {node.path})"
        )
        sys.stderr.write(f"{_PREFIX}focus -> {node.name!r} ({node.role})\n")
        return
    # The NAME guard is a tier decision. The catalog refuses outright, a
    # tier-2 name arms the confirmation lane (raise with the RESOLVED node,
    # so the daemon fires that element and nothing else), and `[exec]
    # confirm = off` fires it on first contact. The tab exemption is
    # untouched: 'click tab <name>' onto a page tab names the target kind, so
    # it is not confirmation material at all.
    tab_qualified = atspi.query_carries_tab_role_word(arg)
    tab_exempt = tab_qualified and node.role == atspi.PAGE_TAB_ROLE
    tier, word = hub.name_tier(node.name) if not tab_exempt else (atspi.TIER_SAFE, "")
    if tier == atspi.TIER_NEVER:
        _record_trace_fields(
            trace, verdict="REFUSED", detail=f"never-permit catalog word {word!r} on {node.name!r}"
        )
        raise atspi.DestructiveActionError(node.name or "<unnamed>", f"never-permit word {word!r}")
    if tier == atspi.TIER_ARM and _confirm_on:
        if sub in _BUTTON_SUBS:
            # The confirmation lane re-fires the STORED element through
            # the click row — a doAction — so arming a buttoned click
            # would deliver exactly the degrade the card bans (a right
            # or middle click confirmed into a left action). Refused by
            # name here, the pointer unmoved, like the never-permit
            # catalog above.
            _record_trace_fields(
                trace,
                verdict="REFUSED",
                detail=(
                    f"blocklist word {word!r} on {node.name!r}: the buttoned "
                    "click lane takes no confirmation"
                ),
            )
            raise atspi.DestructiveActionError(
                node.name or "<unnamed>",
                f"blocklist word {word!r} — a {_BUTTON_SUBS[sub]} click cannot take the confirmation lane",
            )
        _record_trace_fields(
            trace,
            verdict="ARMED",
            detail=f"blocklist word {word!r} on {node.name!r} ({node.role} @ {node.path})",
        )
        raise atspi.ConfirmRequiredError(node, word)
    if sub in _BUTTON_SUBS:
        # VS-127 delivery: the SAME ladder resolved the name and the
        # guards above ran — now the delivery is a real button at the
        # element's center, never this lane's doAction.
        _deliver_named_button(node, _BUTTON_SUBS[sub], snapshot, trace)
        return
    try:
        fired = hub.activate(
            node,
            verb="click",
            tab_qualified=tab_qualified,
            bypass_name_guard=(tier == atspi.TIER_ARM),
        )
    except atspi.DestructiveActionError:
        word = _matching_blocklist_word(hub, node)
        _record_trace_fields(
            trace,
            verdict="REFUSED",
            detail=f"blocklist word {word!r} on {node.name!r}"
            if word
            else f"destructive name {node.name!r}",
        )
        raise
    _record_trace_fields(
        trace,
        verdict="FIRED",
        detail=f"{node.name!r} ({node.role} @ {node.path})",
        action=fired,
        action_index=_fired_action_index(node, fired),
    )
    line = f"{_PREFIX}clicked {node.name!r} ({node.role}) via {fired} [{node.path}]"
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        # A list row that was SELECTED is opened too, once the gates are
        # certain one row — and only one — is selected. Page tabs and table
        # cells never reach this line: switching IS the tab's open, and Enter
        # edits a spreadsheet cell.
        line += _press_return_to_open_row(hub, node, trace, keyboard)
    sys.stderr.write((line) + "\n")


def _disambiguate_spoken_element_name(
    hub: atspi.AtspiHub,
    app: str,
    arg: str,
    trace: dict[str, object] | None,
) -> tuple[str, atspi.UINode | None]:
    # Chips need geometry, and every captured walk carries rects, so the
    # published snapshot answers without a walk of its own. `nodes` and
    # `frames` still come from ONE walk, which is what `_draw_hints`
    # insists on.
    snapshot = _read_capture(hub, trace)
    fresh = list(snapshot.nodes)
    frames = list(snapshot.frames)
    if not fresh and _all_frames_reported_no_window_match(trace):
        # The windows left the bus; the ambiguity refusal the caller falls
        # back to is already the honest sentence.
        return _DISAMBIG_REFUSE, None
    cands = atspi.resolve(fresh, arg, hub.aliases, trace=trace)
    if not cands:
        return _DISAMBIG_NONE, None
    if len(cands) == 1:
        return _DISAMBIG_FIRE, cands[0]
    if len(cands) > _PICK_MAX:
        return _DISAMBIG_REFUSE, None
    try:
        session = _draw_hints(PICK_MODE, "disambiguate", app, cands, frames, trace)
    except RuntimeError as error:
        # Chips that will not come up are worse than the refusal, so the
        # refusal stands and stays the refusal the capture already knows how
        # to read (verdict AMBIG, "<n> candidates"). The reason lives in its
        # own field, like `helper_error`: the overlay's sentence, never the
        # speaker's words.
        _record_trace_fields(trace, chips_error=str(error))
        return _DISAMBIG_REFUSE, None
    _record_trace_fields(
        trace,
        verdict="AMBIG",
        detail=f"{len(cands)} candidates, {len(session.nodes)} tagged, session up",
    )
    sys.stderr.write(
        f"{_PREFIX}disambiguate: {len(session.nodes)} of {len(cands)} elements in {app} match that name — say a number:\n"
    )
    for num in sorted(session.nodes):
        node = session.nodes[num]
        sys.stderr.write(f"{_PREFIX}{num} {node.name or '<unnamed>'} ({node.role})\n")
    return _DISAMBIG_DIALOGUE, None


def _hint_rect_delta(
    frames: list[atspi.FrameRow], client: tuple[float, float, float, float] | None
) -> tuple[tuple[float, float], dict[str, object]]:
    # delta = KWin's client-area origin − the walked frame's AT-SPI box  # noqa: RUF003
    # origin (prose minus, deliberate); (0,0) whenever either side is unknown.
    # `where` carries both rectangles so a capture can tell "no shift needed"
    # from "no geometry received".
    box = next((frame["box"] for frame in frames if frame.get("walked") and frame.get("box")), None)
    where: dict[str, object] = {
        "frame_box": list(box) if box else None,
        "client": list(client) if client else None,
    }
    if box is None or client is None:
        return (0, 0), where
    return ((client[0] - box[0], client[1] - box[1]), where)


def _show_hints(
    hub: atspi.AtspiHub, mode: str, app_class: str | None, trace: dict[str, object] | None
) -> None:

    app = app_class or "<no focused app>"
    # Chips are placed from component rects and from the walked window's own
    # box, and every captured walk carries both; the answer and the geometry
    # come off one walk, which `_draw_hints` insists on.
    snapshot = _read_capture(hub, trace)
    nodes = list(snapshot.nodes)
    frames = list(snapshot.frames)
    if not nodes and _all_frames_reported_no_window_match(trace):
        # Chips on an unidentified window are the multi-window failure the
        # walk refuses: no chips, and the sentence names the missing title
        # rather than blaming the app for being empty.
        _record_trace_fields(trace, verdict="NONE", detail="no window match")
        raise RuntimeError(
            f"atspi: none of {app}'s windows matches the active title "
            f"{identity.active_window_title() or '<no caption>'!r} — no chips were drawn"
        )
    session = _draw_hints(mode, f"show_{mode}", app, nodes, frames, trace)
    tagged = len(session.nodes)
    _record_trace_fields(trace, verdict="ONE", detail=f"tagged {tagged} of {len(nodes)}")
    sys.stderr.write(f"{_PREFIX}show_{mode}: tagged {tagged} of {len(nodes)} in {app}\n")


def _draw_hints(
    mode: str,
    label: str,
    app: str,
    nodes: list[atspi.UINode],
    frames: list[atspi.FrameRow],
    trace: dict[str, object] | None,
) -> _HintSession:
    # Rows are keyed by the tag number the speaker says, so `click <number>`
    # fires the exact element its chip covered; `frames` must come from the
    # SAME walk as `nodes` (rect, box and delta describe one walk together).
    # Nothing becomes session state before the chips are actually up.
    global _session
    delta, where = _hint_rect_delta(frames, identity.active_window_geometry())
    # One line per draw, always: both origins and the shift, so a capture
    # distinguishes a native window (delta 0 by right) from a lost geometry
    # push (delta 0 by amnesia) — silence must name itself.
    sys.stderr.write(
        f"{_PREFIX}{label}: rects frame-box {where['frame_box']} client {where['client'] or 'UNSET (no SetGeometry received)'} -> delta {delta}\n"
    )
    # Why a shift exists at all: Wayland toolkits anchor their AT-SPI rects
    # to an origin they keep internally, and Gecko's copy goes stale when a
    # window is restored — a mid-screen Firefox reports (44,44)-anchored
    # extents wherever KWin put it. KWin's client-area origin says where the
    # frame really is. On kwin_x11 the two origins coincide and delta is
    # (0,0): no-op.
    if trace is not None:
        trace["rect_translation"] = {"delta": list(delta), **where}
    # Chips only for the window the walk picked. Other windows of the app
    # live in the same screen space, and their elements steal the number
    # tags from the window the speaker is looking at. The picked frame's box
    # is carried by the same walk (no second bus round-trip); it travels
    # into screen space exactly like the rects, so rect and box are always
    # compared in one space. No box → nothing is dropped: an unjudged axis
    # is not an axis.
    picked_row = next((frame for frame in frames if frame.get("picked")), None)
    visible_box: tuple[int, int, int, int] | None = None
    if picked_row is not None and picked_row["box"] is not None:
        raw_box = picked_row["box"]
        # Rounded with the same rule as the shifted rects: box and rects
        # are compared against each other, so they travel in one space.
        visible_box = (
            round(raw_box[0] + delta[0]),
            round(raw_box[1] + delta[1]),
            raw_box[2],
            raw_box[3],
        )
        sys.stderr.write(f"{_PREFIX}{label}: visible-box: {picked_row['name']}\n")
    else:
        sys.stderr.write(
            f"{_PREFIX}{label}: visible-box: unknown (the walk did not single out a frame with a readable box)\n"
        )
    rows: list[hints.HintRow] = []
    by_key: dict[int, atspi.UINode] = {}
    for node_index, node in enumerate(nodes):
        handle = node.node
        # remote: the child's wire handle is an int; in-process: live handles are not ids
        key = handle if isinstance(handle, int) else node_index
        by_key[key] = node
        rect = list(node.rect) if node.rect else None
        if rect is not None and delta != (0, 0):
            # The last int boundary: a fractional-scale client origin makes
            # the shifted rect fractional, and the overlay's wire validator
            # takes integers only — a fractional chip made it refuse the
            # WHOLE frame, so nothing drew at all. Round the shift here and
            # the payload stays integral everywhere downstream; the
            # sub-pixel error is under a pixel and the validator keeps
            # rejecting garbage.
            rect[0] = round(rect[0] + delta[0])
            rect[1] = round(rect[1] + delta[1])
        rows.append({"id": key, "role": node.role, "name": node.name, "rect": rect})
    outside = 0
    if visible_box is not None:
        # Same ruler build_tags uses: the box survives only where at least
        # 8 px of the rect overlap it (hints.build_tags clamp-and-drop).
        box_x, box_y, box_w, box_h = visible_box

        def _rect_is_sliver(candidate_rect: list[int]) -> bool:
            return (
                min(candidate_rect[0] + candidate_rect[2], box_x + box_w)
                - max(candidate_rect[0], box_x)
                < _MIN_INTERSECTION_PX
                or min(candidate_rect[1] + candidate_rect[3], box_y + box_h)
                - max(candidate_rect[1], box_y)
                < _MIN_INTERSECTION_PX
            )

        outside = sum(1 for row in rows if row["rect"] is not None and _rect_is_sliver(row["rect"]))
    _record_trace_fields(
        trace,
        rects={
            "requested": len(nodes),
            "with": sum(1 for row in rows if row["rect"]),
            "outside": outside,
            "visible_box": list(visible_box) if visible_box is not None else None,
        },
    )
    tags = hints.build_tags(rows, mode=mode, cap=_HINT_CAP, visible_box=visible_box)
    if not tags:
        _record_trace_fields(trace, verdict="NONE", detail=f"no visible element to tag in {app}")
        raise RuntimeError(f"atspi: nothing visible to tag in {app}")
    payload = hints.chips(tags)
    # The chip payload lands in the debug capture: without the placed
    # coordinates, a capture cannot say WHERE the chips went — a refusal and
    # a misplaced draw are otherwise indistinguishable. Recorded before the
    # draw so a refused payload is captured too.
    if trace is not None:
        trace["chips"] = payload
        # What each chip numbers, in chip order. Element names and roles are
        # the app's words — the same disclosure the node dump already makes —
        # so a capture can resolve "which number is my tab" from
        # events.jsonl alone.
        trace["tagged"] = [
            {
                "num": tag.num,
                "role": by_key[tag.node_id].role,
                "name": by_key[tag.node_id].name,
                "rect": [tag.rect_x, tag.rect_y, tag.rect_w, tag.rect_h],
            }
            for tag in tags
        ]
    drawn = overlay_draw(events.OverlayOp.SHOW_CHIPS, payload)
    if not drawn.accepted:
        started = drawn.error != "helper-start-failed"
        detail = "overlay helper refused to draw" if started else "overlay helper did not start"
        _record_trace_fields(trace, verdict="ERROR", detail=detail)
        raise RuntimeError(
            "atspi: the hint overlay helper did not start — "
            'restart the overlay or say "hide numbers"'
            if not started
            else 'atspi: the hint overlay refused to draw — say "hide numbers" and try again'
        )
    _session = _HintSession(
        mode,
        {tag.num: by_key[tag.node_id] for tag in tags},
        {tag.num: (tag.rect_x, tag.rect_y, tag.rect_w, tag.rect_h) for tag in tags},
    )
    return _session


def _activate_hint(
    hub: atspi.AtspiHub, num: int, node: atspi.UINode, trace: dict[str, object] | None, keyboard
) -> None:
    # Same tier decision as the named path — no second heuristic. The chips
    # come down BEFORE a confirmation arm: the panel replaces them, and the
    # stored handle fires exactly once.
    tier, word = hub.name_tier(node.name)
    if tier == atspi.TIER_NEVER:
        _record_trace_fields(
            trace, verdict="REFUSED", detail=f"never-permit catalog word {word!r} on {node.name!r}"
        )
        raise atspi.DestructiveActionError(node.name or "<unnamed>", f"never-permit word {word!r}")
    if tier == atspi.TIER_ARM and _confirm_on:
        dismiss_hint_session("armed")
        _record_trace_fields(
            trace,
            verdict="ARMED",
            detail=f"blocklist word {word!r} on {node.name!r} ({node.role} @ {node.path})",
        )
        raise atspi.ConfirmRequiredError(node, word)
    try:
        fired = hub.activate(
            node, verb="click", tab_qualified=False, bypass_name_guard=(tier == atspi.TIER_ARM)
        )
    except atspi.DestructiveActionError:
        word = _matching_blocklist_word(hub, node)
        _record_trace_fields(
            trace,
            verdict="REFUSED",
            detail=f"blocklist word {word!r} on {node.name!r}"
            if word
            else f"destructive name {node.name!r}",
        )
        raise
    dismiss_hint_session("activated")
    _record_trace_fields(
        trace,
        verdict="FIRED",
        detail=f"hint {num} -> {node.name!r} ({node.role} @ {node.path})",
        action=fired,
        action_index=_fired_action_index(node, fired),
    )
    line = f"{_PREFIX}clicked {num} {node.name!r} ({node.role}) via {fired} [{node.path}]"
    if fired == atspi.SELECTION_ACTION and node.role == "list item":
        # Same open lane the named click runs: a selected row is opened once
        # the gates are certain, number or name address aside.
        line += _press_return_to_open_row(hub, node, trace, keyboard)
    sys.stderr.write((line) + "\n")


def _fire_button(
    node: atspi.UINode,
    button: str,
    center: tuple[int, int],
    address: str,
    trace: dict[str, object] | None,
) -> None:
    """The VS-127 delivery, identical for every address shape (a name or
    a tag number): read the pointer's start, warp to the target's center,
    fire the REAL button event, and warp back to the start. Nothing here
    degrades: a missing backend, a refused read, warp or button raises
    with the named problem — the read and the warp's landing proof gate
    the button exactly like the grid's — and a fired or refused button
    alike is followed by the pointer return. `address` is the tag number
    for a tagged delivery, empty for a named one; it only shapes the log
    line. Raises what the atspi lane raises; every raise leaves zero
    button events behind."""
    backend = _pointer_backend
    if backend is None:
        _record_trace_fields(
            trace,
            verdict="ERROR",
            detail=f"no pointer backend wired — the {button} click is unavailable",
        )
        raise RuntimeError(
            f"atspi: the {button} click needs the pointer backend and none is wired"
        )
    center_x, center_y = center
    start = backend.read_cursor()
    if isinstance(start, str):
        _record_trace_fields(trace, verdict="ERROR", detail=f"cursor read refused: {start}")
        raise RuntimeError(f"atspi: {start} — nothing was clicked")
    why = backend.warp(center_x, center_y)
    if why is not None:
        _record_trace_fields(trace, verdict="ERROR", detail=f"warp refused: {why}")
        raise RuntimeError(f"atspi: {why} — nothing was clicked")
    button_why = backend.click(button)
    restored = backend.warp(round(start.x), round(start.y))
    if restored is not None:
        sys.stderr.write(
            f"{_PREFIX}pointer restore refused after the {button} click: {restored}\n"
        )
    if button_why is not None:
        _record_trace_fields(trace, verdict="ERROR", detail=f"button refused: {button_why}")
        raise RuntimeError(f"atspi: the {button} button event failed: {button_why}")
    _record_trace_fields(
        trace,
        verdict="FIRED",
        detail=f"{button} click on {node.name!r} ({node.role} @ {node.path}) at {center_x},{center_y}",
        button=button,
        click_point=[center_x, center_y],
    )
    sys.stderr.write(
        f"{_PREFIX}{button}-clicked {address}{node.name!r} ({node.role}) "
        f"at {center_x},{center_y} [{node.path}]\n"
    )


def _deliver_hint_button(
    hub: atspi.AtspiHub, num: int, node: atspi.UINode, button: str, trace: dict[str, object] | None
) -> None:
    """`right/middle click <num>` with chips on screen: the tag's own
    screen rect (the point its chip numbered) is the center, and the
    element never passes through doAction. Same tier decision as the
    named buttoned path — and the confirmation lane is closed to this
    one: a re-fired confirmation is the click row's doAction, which
    would degrade the button, so a tier-2 name is refused outright."""
    tier, word = hub.name_tier(node.name)
    if tier == atspi.TIER_NEVER:
        _record_trace_fields(
            trace, verdict="REFUSED", detail=f"never-permit catalog word {word!r} on {node.name!r}"
        )
        raise atspi.DestructiveActionError(node.name or "<unnamed>", f"never-permit word {word!r}")
    if tier == atspi.TIER_ARM and _confirm_on:
        _record_trace_fields(
            trace,
            verdict="REFUSED",
            detail=(
                f"blocklist word {word!r} on {node.name!r}: the buttoned "
                "click lane takes no confirmation"
            ),
        )
        raise atspi.DestructiveActionError(
            node.name or "<unnamed>",
            f"blocklist word {word!r} — a {button} click cannot take the confirmation lane",
        )
    rect = _session.rects.get(num) if _session is not None else None
    if rect is None:
        _record_trace_fields(trace, verdict="ERROR", detail=f"tag {num} carries no screen rect")
        raise RuntimeError(
            f"atspi: tag {num} carries no on-screen position — nothing was clicked"
        )
    center_x, center_y = round(rect[0] + rect[2] / 2), round(rect[1] + rect[3] / 2)
    _fire_button(node, button, (center_x, center_y), f"{num} ", trace)
    # The button acted on the screen the chips address, and the screen
    # may have answered (a menu opened, a tab appeared): the tags come
    # down, a later number must not fire the old tree.
    dismiss_hint_session("activated")


def _deliver_named_button(
    node: atspi.UINode,
    button: str,
    snapshot: atspi.AtspiSnapshot,
    trace: dict[str, object] | None,
) -> None:
    """`right/middle click <name>`: the ladder resolved the node from the
    captured walk, so its rect needs the SAME frame delta the chips get —
    one walk's rects, translated one way. No rect is a refusal by name
    with the pointer unmoved: this lane warps to the element or does
    nothing, never to a guess."""
    if not node.rect or len(node.rect) != _RECT_FIELDS:
        _record_trace_fields(
            trace,
            verdict="ERROR",
            detail=f"{node.name!r} ({node.role}) reports no rect — no point to click",
        )
        raise RuntimeError(
            f"atspi: {node.name!r} ({node.role}) reports no screen position — "
            f"the {button} click has nowhere to go and nothing was clicked"
        )
    delta, _where = _hint_rect_delta(list(snapshot.frames), identity.active_window_geometry())
    rect = node.rect
    center_x = round(rect[0] + delta[0] + rect[2] / 2)
    center_y = round(rect[1] + delta[1] + rect[3] / 2)
    _fire_button(node, button, (center_x, center_y), "", trace)


def _press_return_to_open_row(
    hub: atspi.AtspiHub, node: atspi.UINode, trace: dict[str, object] | None, keyboard
) -> str:
    # Return is pressed ONLY on certainty that exactly one item is selected,
    # read back from the parent list: selectChild ADDs, so an uncleared or
    # foreign multi-selection must block the key. An unreadable count (null)
    # blocks — never a guessed 1.
    count = hub.selection_state(node)
    _record_trace_fields(trace, selection_count=count)
    if count is None:
        return _open_skipped_log_suffix(trace, "selection count unreadable")
    if count != 1:
        return _open_skipped_log_suffix(trace, f"{count} items selected")
    if not hub.focus(node):
        return _open_skipped_log_suffix(trace, "row not focusable")
    if keyboard is None:
        return _open_skipped_log_suffix(trace, "no keyboard")
    try:
        keyboard.send_chord("Return")
    except Exception as error:
        return _open_skipped_log_suffix(
            trace, f"keyboard raised {error.__class__.__name__}: {error}"
        )
    _record_trace_fields(trace, key="Return", open_note=None)
    return "; opened with Return"


def _open_skipped_log_suffix(trace: dict[str, object] | None, reason: str) -> str:

    _record_trace_fields(trace, key=None, open_note=reason)
    return f"; open skipped: {reason}"


def _record_trace_fields(trace: dict[str, object] | None, **fields: object) -> None:

    if trace is not None:
        trace.update(fields)


#: The spoken sentence when a command arrives while the capture is PENDING.
_ATSPI_PENDING_REFUSAL = "the screen is still changing — say it again"


def _read_capture(hub: atspi.AtspiHub, trace: dict[str, object] | None) -> atspi.AtspiSnapshot:
    # The ATSPI legs' one read of the tree (atspi.py `AtspiHub`): a pure
    # look at `capture_state.value` — no request, no wait, no walk, ever.
    # VALID hands over the published snapshot, its walk capture, and the
    # age of that walk. PENDING means a change has no completed walk after
    # it: the command is cancelled outright, because firing from the tree
    # the producer holds would be clicking a screen that already moved.
    state = hub.capture_state.value
    if isinstance(state, atspi.AtspiPending):
        _record_trace_fields(trace, verdict="ERROR", detail="capture pending", capture_valid=False)
        raise RuntimeError(f"atspi: {_ATSPI_PENDING_REFUSAL}")
    snapshot = state.snapshot
    if trace is not None:
        trace.update(snapshot.trace)
        trace["capture_valid"] = True
        trace["capture_age_ms"] = int((time.monotonic() - snapshot.walked_at) * 1000)
    return snapshot


def _fired_action_index(node: atspi.UINode, fired: str) -> int | None:

    for action_index, name in enumerate(node.actions):
        if name.lower() == (fired or "").lower():
            return action_index
    return None


def _matching_blocklist_word(hub, node) -> str:

    dangerous_getter = getattr(hub, "dangerous", None)
    if dangerous_getter is None:
        return ""
    try:
        pattern = dangerous_getter()
    except Exception:
        return ""
    if pattern is None:
        return ""
    for text in (node.name or "", *node.actions):
        match = pattern.search(text)
        if match:
            return match.group(0)
    return ""
