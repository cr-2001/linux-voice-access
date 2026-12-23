"""executors.py — the `keys`, `kde`, `launch`, `open_app`, `atspi`,
`move_window` and `geometry` executors: turn a routed command into one
argv-only subprocess call (`geometry` into a fixed chain of them, `atspi`
into one bus action).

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
import time

from . import apps, atspi, hints, identity
from .overlay_helper import OverlayHelper
from .text import chord_for_app

# One subprocess guard per action: these binaries return immediately (key
# injection, a dbus call, a job handoff), so a wedged one means the session
# is broken — fail loudly at the timeout rather than wedge the daemon.
_RUN_TIMEOUT_S = 10.0

# Window frame axes: (x, y, w, h) - move touches (0, 1), resize (2, 3).
_WIDTH_AXIS = 2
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
)

# Named activation talks to the accessibility bus through the daemon's one
# AtspiHub — a module singleton set once at startup, because `run()`'s
# signature is the router's contract and every existing caller (and test)
# passes only the keys/kde/launch parameters. Tests inject hub= per call
# instead.
_hub: atspi.AtspiHub | None = None


def set_hub(hub: atspi.AtspiHub | None) -> None:
    """Install the process-wide AtspiHub (src/linux_voice_access/atspi.py). The daemon
    calls this once at startup; the hub is stateless between utterances, so
    there is nothing to tear down."""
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
    return f"{binary} not found — dnf install {_PACKAGES[binary]}"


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


def get_wayland_only_allowed() -> bool:
    """The gate in force."""
    return _wayland_only_allowed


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
    raises the refusal sentence naming what the catalog found."""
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
            "action 'mode' is daemon-owned (VS-4.4) and must be intercepted before executors.run"
        )
    if action == "hotword":
        # Wake/sleep switches are daemon-owned capture state (VS-35);
        # deliver() intercepts the action before ever calling run(). Same
        # refusal reasoning as `mode`: never fall through to an executor.
        raise RuntimeError(
            "action 'hotword' is daemon-owned (VS-35) and must be intercepted before executors.run"
        )
    if action == "insert":
        # Punctuation insertion is dictation delivery (VS-19): the paste
        # gate, the overview route and the clipboard config all live in
        # the daemon, so deliver() inserts the payload before run() is
        # ever reached. Same refusal reasoning as `mode`: never fall
        # through to an executor that could bypass the paste gate.
        raise RuntimeError(
            "action 'insert' is daemon-owned (VS-19) and must be intercepted before executors.run"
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
                f"{shortcut!r} is a kwin_wayland-only action (guest-proven "
                "2026-12-10: kwin_x11 does not register it, and KWin drops "
                "unknown shortcut names silently) — on X11, 'maximize' "
                "toggles a maximized window back"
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
    """The `open <app>` ladder over the catalog: exactly one app answers,
    its Exec argv goes to the launch route. Every other outcome raises the
    refusal sentence — the loud-and-consumed rule of a failed command
    covers it, and nothing fires on ambiguity."""
    if not arg or not arg.strip():
        raise RuntimeError('open needs a name — say e.g. "open firefox"')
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


# --- the atspi executor -------------------------------------------------------

# Log prefix: a named click and an xdotool failure must read alike in the
# journal. `_LIST_LIMIT` is how many elements the list route prints
# before stopping, `_AMBIGUITY_SHOWN` how many candidates an ambiguous
# name (atspi) or an ambiguous app name (open_app) names — enough to
# disambiguate by ear, short enough to stay one utterance.
_PREFIX = "linux_voice_access.executors: "
_LIST_LIMIT = 15
_AMBIGUITY_SHOWN = 3
_ATSPI_SUBS = ("click", "focus", "list", "show_numbers", "show_names", "hide_numbers")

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

    __slots__ = ("mode", "nodes")

    def __init__(self, mode: str, nodes: dict[int, atspi.UINode]) -> None:
        self.mode = mode
        self.nodes = nodes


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
    if _overlay is not None:
        # A dead helper answers False here and has no chips to hide anyway;
        # the reference stays so the next show restarts it.
        _overlay.hide()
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
    if sub == "click" and _session is not None and arg:
        # With chips on screen, a decoded number is an address, not a name.
        # This runs BEFORE the walk on purpose: the AT-SPI child keys its node
        # handles to its LAST walk, so activating after a fresh walk could
        # fire whatever reused the tagged id. A refused decode ("click
        # blue"), a number past the tags, or no session fall through to the
        # name path untouched.
        num = hints.spoken_number(arg)
        if num is not None:
            node = _session.nodes.get(num)
            if node is not None:
                _activate_hint(hub, num, node, trace, keyboard)
                return
    if _session is not None:
        # Any walk re-keys the child's handles; the tags on screen address
        # the tree this command is about to discard, so they come down
        # first — a spoken number must never fire an element it was not
        # spoken against.
        dismiss_hint_session("replaced by a new walk")
    # The cached KWin caption rides along: a Gecko frame exposes no focus
    # state, so this is the only thing that says which of the program's
    # windows the speaker is looking at.
    nodes = hub.interactive(app_class, trace=trace, active_title=identity.active_window_title())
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
        outcome, fresh = _disambiguate_spoken_element_name(hub, app_class, app, arg, trace)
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
        _record_trace_fields(
            trace,
            verdict="ARMED",
            detail=f"blocklist word {word!r} on {node.name!r} ({node.role} @ {node.path})",
        )
        raise atspi.ConfirmRequiredError(node, word)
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
    app_class: str | None,
    app: str,
    arg: str,
    trace: dict[str, object] | None,
) -> tuple[str, atspi.UINode | None]:
    # Built on a SECOND walk, deliberately: the AT-SPI child keys its node
    # handles to its LAST walk, so handles from the first walk cannot be
    # activated (same reason `click <number>` decodes before any walk).
    frames: list[atspi.FrameRow] = []
    fresh = hub.interactive(
        app_class,
        trace=trace,
        active_title=identity.active_window_title(),
        frames=frames,
        with_rect=True,
    )
    if not fresh and _all_frames_reported_no_window_match(trace):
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
    frames: list[atspi.FrameRow] = []
    nodes = hub.interactive(
        app_class,
        trace=trace,
        active_title=identity.active_window_title(),
        frames=frames,
        with_rect=True,
    )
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
    overlay = get_overlay()
    if not overlay.start():
        _record_trace_fields(trace, verdict="ERROR", detail="overlay helper did not start")
        raise RuntimeError(
            "atspi: the hint overlay helper did not start — "
            'restart the overlay or say "hide numbers"'
        )
    if not overlay.show(payload):
        _record_trace_fields(trace, verdict="ERROR", detail="overlay helper refused to draw")
        raise RuntimeError(
            'atspi: the hint overlay refused to draw — say "hide numbers" and try again'
        )
    _session = _HintSession(mode, {tag.num: by_key[tag.node_id] for tag in tags})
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
