"""grid.py — the voice-mouse grid session (`show grid`), daemon-local.

Nine numbered zones over the output under the pointer; a spoken number
drills one level (left-to-right, top-to-bottom), a drill that lands on a
zone small enough clicks that zone's center and ends the session, `hide
grid`/`cancel`/`escape` dismiss with zero button events, and the pointer
is back at its session-start position when the session ends — whichever
way it ended. The grid has no timeout (owner ruling 2026-12-26, like
show-numbers): an unattended grid simply stays up.

The state shape follows the focus-pick precedent (executors._focus_pick)
in its lock-free core: one module holder written only on the daemon's
utterance lane — every way a session ends (cancel, replacement, click)
calls the same dismiss_grid() teardown on that lane. The grid always
shows nine zones, so decide's swallow probe reads a zone count like
focus_pick_size.

Per-stack delivery (AGENTS.md #5), one PointerBackend seam with two
implementations:

  Wayland  read: workspace.cursorPos + the output under it, one-shot over
                 the identity D-Bus channel (kwinscript.read_cursor);
                 KWin scripting has no cursor signal, so the read rides
                 on request, never as a stream (listener-lane rule:
                 accepted reads log numbers, a no-answer read times out
                 and is named).
           move: relative EV_REL batches on the daemon's own virtual
                 device (uinput), closed-loop: read, send the delta,
                 re-read — so pointer acceleration cannot silently warp
                 the pointer past the target; non-convergence is a named
                 refusal and no button event follows it.
           click: BTN_LEFT on the same device.
  X11      read: xdotool getmouselocation (position) and the same
                 one-shot KWin read for the output rect — xdotool names
                 screens, not rectangles.
           move/click: xdotool mousemove (absolute XTEST warp — exact)
                 and xdotool click 1, the position verified by a read
                 before any button event fires.

Privacy: log lines carry coordinates, zone counts and fixed words —
never transcript content (the words themselves never reach this module;
the router hands over only a parsed 1..9).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from typing import NamedTuple

from . import events, executors, identity, kwinscript, uinput

_PREFIX = "linux_voice_access.grid: "

#: The grid always shows nine zones (3x3); decide's probe and the
#: utterance rules take the number from here.
GRID_ZONES = 9

#: A drill whose result is smaller than this (shorter edge, scene
#: pixels) is not drilled again — it clicks. That is the rule that makes
#: "a few drills land anywhere": on a small output the third drill
#: fires, on a 4K panel the fourth, and the last sub-rect is always
#: around this size.
GRID_MIN_CLICK_PX = 60.0

#: Drill-depth safety cap (3^5 = 243 cells per axis). No real output
#: reaches it before GRID_MIN_CLICK_PX does; it bounds the loop for a
#: giant virtual desktop.
GRID_MAX_LEVEL = 5

#: Warp-loop bounds (Wayland): bounded reads keep a mis-measured
#: acceleration from spinning forever; a warp that has not converged in
#: this many reads refuses by name.
_WARP_MAX_READS = 10
_WARP_SETTLE_S = 0.05  # let each relative batch land before re-reading
#: Wayland pointer acceleration is speed-dependent: the guest pilot
#: measured a big batch landing at ~2x its number and a small one at
#: ~1x. The loop therefore assumes gain >1 on the first batch (land
#: short, never overshoot) and then sends the measured gain's remainder.
_WARP_START_GAIN = 2.0
_WARP_MIN_MEASURED = 16  # below this the moved/sent ratio is noise
#: Gain trust bounds: outside these the reading is noise (a teleporting
#: pointer or a stuck read), so the loop keeps the previous estimate.
_WARP_GAIN_MIN = 0.25
_WARP_GAIN_MAX = 8.0


def _log(message: str) -> None:
    sys.stderr.write((_PREFIX + message) + "\n")


class Read(NamedTuple):
    """One pointer reading: cursor position, and the focused output's
    (x, y, w, h) when the read carried it (None where the source of the
    rectangle is a separate read — the X11 cursor comes from xdotool)."""

    x: float
    y: float
    output: tuple[float, float, float, float] | None = None


#: A backend method's answer: None (or a Read) on success, the refusal
#: sentence on failure. Every method is total: never a raise, never a
#: silent partial action — after a refusal the caller fires nothing.
Refusal = str


class PointerBackend:
    """The moves the grid needs: reads, an exact warp, one left click.
    Tests inject a fake through set_pointer_backend."""

    def read_for_show(self) -> Read | Refusal:
        """Cursor + the output under it, fresh, for opening the grid."""
        raise NotImplementedError

    def read_cursor(self) -> Read | Refusal:
        """Cursor position only, fresh, for the warp loop and teardown."""
        raise NotImplementedError

    def warp(self, x: int, y: int) -> Refusal | None:
        """Put the pointer exactly at (x, y) and prove it by reading."""
        raise NotImplementedError

    def click(self) -> Refusal | None:
        """One press-and-release of the left button."""
        raise NotImplementedError


def _warp_step(delta: float, gain: float) -> int:
    """The batch to send for a remaining delta at the measured gain:
    the delta divided by the gain, always at least one pixel toward the
    target — a step that rounds to zero would stall the loop."""
    step = round(delta / gain)
    if step == 0 and delta != 0:
        return 1 if delta > 0 else -1
    return step


class _KwinCursorBackend(PointerBackend):
    """Wayland: the cursor and the output arrive through the one-shot
    KWin script push; motion is relative batches from the daemon's own
    virtual device, closed-loop against the read.

    Why a loop instead of one move: KWin applies libinput's pointer
    acceleration to this device, so one big REL step can land past its
    number. Sending the measured delta, re-reading and sending the
    remaining delta again converges on accelerated and flat devices
    alike (the spike's <=6 px steps are the slow linear limit case); the
    loop bounds itself and refuses rather than parking the pointer on a
    guess."""

    def __init__(self, keyboard: uinput.VirtualKeyboard | None) -> None:
        self._keyboard = keyboard
        self._reads_done = 0

    def _read(self) -> Read | Refusal:
        if not kwinscript.read_cursor():
            if self._reads_done == 0:
                _log("cursor read: no answer — KWin did not respond to the read script")
            return "the cursor position did not answer (KWin read timed out)"
        cursor = identity.active_cursor()
        output = identity.active_output()
        if cursor is None or output is None:
            return "the cursor read arrived without a position or an output"
        self._reads_done += 1
        if self._reads_done == 1:
            _log(
                f"first cursor read: {cursor[0]:g},{cursor[1]:g} "
                f"on output {output[2]:g}x{output[3]:g}"
            )
        return Read(cursor[0], cursor[1], output)

    def read_for_show(self) -> Read | Refusal:
        return self._read()

    def read_cursor(self) -> Read | Refusal:
        return self._read()

    def warp(self, x: int, y: int) -> Refusal | None:
        if self._keyboard is None:
            return "no uinput keyboard wired — pointer motion is unavailable on Wayland"
        last: Read | None = None
        sent_dx = sent_dy = 0
        gain = _WARP_START_GAIN
        for _step in range(_WARP_MAX_READS):
            current = self._read()
            if isinstance(current, str):
                return current
            if last is not None:
                moved = abs(current.x - last.x) + abs(current.y - last.y)
                sent = abs(sent_dx) + abs(sent_dy)
                if sent >= _WARP_MIN_MEASURED:
                    measured = moved / sent
                    if _WARP_GAIN_MIN <= measured <= _WARP_GAIN_MAX:
                        gain = measured
            last = current
            dx, dy = x - round(current.x), y - round(current.y)
            if dx == 0 and dy == 0:
                return None
            sent_dx = _warp_step(dx, gain)
            sent_dy = _warp_step(dy, gain)
            self._keyboard.send_move(sent_dx, sent_dy)
            time.sleep(_WARP_SETTLE_S)
        where = f"{last.x:g},{last.y:g}" if last is not None else "unknown"
        return f"the pointer did not converge on {x},{y} (last read {where})"

    def click(self) -> Refusal | None:
        if self._keyboard is None:
            return "no uinput keyboard wired — the button is unavailable on Wayland"
        try:
            self._keyboard.send_click("left")
        except (RuntimeError, ValueError) as error:
            return f"the button event failed: {error}"
        return None


class _XdotoolBackend(PointerBackend):
    """X11: xdotool for cursor, motion and click (the same tool the keys
    executor already runs); the output rectangle comes from the one-shot
    KWin read, because xdotool knows screen indices, not rectangles.
    finder/runner are the executor's injection seams."""

    _LOCATION_PATTERN = re.compile(r"^([XY])=(-?\d+)$", re.MULTILINE)

    def __init__(self, *, finder=shutil.which, runner=subprocess.run) -> None:
        self._finder = finder
        self._runner = runner

    def _run(self, *args: str) -> tuple[str | None, Refusal | None]:
        """One xdotool call: (stdout, None) or (None, named problem).
        Nothing here raises — the caller turns the problem into its own
        refusal sentence."""
        tool = self._finder("xdotool")
        if tool is None:
            return None, "xdotool not found — dnf install xdotool"
        try:
            proc = self._runner(
                [tool, *args], capture_output=True, text=True, timeout=5.0, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return None, f"xdotool {args[0]} failed to run: {error.__class__.__name__}"
        if proc.returncode != 0:
            detail = str(proc.stderr or "").strip()
            return None, (
                f"xdotool {args[0]} exited {proc.returncode}"
                + (f": {detail[:120]}" if detail else "")
            )
        return str(proc.stdout or ""), None

    def read_cursor(self) -> Read | Refusal:
        out, why = self._run("getmouselocation", "--shell")
        if out is None:
            return why or "xdotool getmouselocation failed to answer"
        values = dict(self._LOCATION_PATTERN.findall(out))
        if "X" not in values or "Y" not in values:
            return "xdotool getmouselocation answered without X/Y"
        return Read(float(values["X"]), float(values["Y"]))

    def read_for_show(self) -> Read | Refusal:
        cursor = self.read_cursor()
        if isinstance(cursor, str):
            return cursor
        if not kwinscript.read_cursor():
            return "the output geometry did not answer (KWin read timed out)"
        return Read(cursor.x, cursor.y, identity.active_output())

    def warp(self, x: int, y: int) -> Refusal | None:
        # XTEST warps are absolute and exact; the read afterwards proves
        # it, and one retry covers a compositor mid-move — two proofs
        # missed is a refusal, never a blind click.
        for _attempt in range(2):
            _, why = self._run("mousemove", str(x), str(y))
            if why is not None:
                return why
            current = self.read_cursor()
            if isinstance(current, str):
                return current
            if round(current.x) == x and round(current.y) == y:
                return None
        return f"xdotool did not land the pointer on {x},{y}"

    def click(self) -> Refusal | None:
        _, why = self._run("click", "1")
        return why


class _GridSession:
    """The live session: the rect currently subdivided, its depth, the
    output the grid was opened on, and where to put the pointer back.
    `drills` counts the redrawn drills for the first-drill log line."""

    __slots__ = ("drills", "level", "origin", "rect", "start_x", "start_y")

    def __init__(
        self,
        rect: tuple[float, float, float, float],
        origin: tuple[float, float, float, float],
        start_x: float,
        start_y: float,
    ) -> None:
        self.rect = rect
        self.origin = origin
        self.level = 0
        self.start_x = start_x
        self.start_y = start_y
        self.drills = 0


_grid: _GridSession | None = None
_pointer_backend: PointerBackend | None = None


def set_pointer_backend(backend: PointerBackend | None) -> None:
    """Install the stack's pointer backend (daemon configuration, test
    seam). None means no grid on this host: every entry refuses by name."""
    global _pointer_backend
    _pointer_backend = backend


def subdivide(
    rect: tuple[float, float, float, float], index: int
) -> tuple[float, float, float, float]:
    """The `index`-th (1-based, left-to-right top-to-bottom) third of
    `rect` in whole pixels: cut at the rounded third lines, so siblings
    share edges and cover the parent exactly."""
    x, y, width, height = rect
    col, row = (index - 1) % 3, (index - 1) // 3
    xs = [x, x + width / 3, x + 2 * width / 3, x + width]
    ys = [y, y + height / 3, y + 2 * height / 3, y + height]
    left, right = round(xs[col]), round(xs[col + 1])
    top, bottom = round(ys[row]), round(ys[row + 1])
    return (left, top, right - left, bottom - top)


def zones(rect: tuple[float, float, float, float]) -> list[dict[str, object]]:
    """The nine numbered zones of `rect`, in utterance order."""
    numbered: list[dict[str, object]] = []
    for num in range(1, GRID_ZONES + 1):
        x, y, width, height = subdivide(rect, num)
        numbered.append({"num": num, "x": x, "y": y, "w": width, "h": height})
    return numbered


def grid_zone_count() -> int:
    """The live grid's zone count, 0 when no session is up — decide's
    probe for the grid dialogue (focus_pick_size's shape)."""
    return GRID_ZONES if _grid is not None else 0


def grid_session():
    """The live session, or None — the accessor the daemon and tests
    share."""
    return _grid


def show_grid() -> str | None:
    """`show grid`: read the pointer and its output, draw nine zones,
    open the session. None on success; the refusal sentence otherwise,
    with nothing drawn and nothing opened. An open grid stays open —
    there is no timeout — until a cancel word, a replacing command or a
    terminal click ends it. Re-entrant: a grid already up is replaced
    cleanly (the new session reads the pointer afresh)."""
    global _grid
    if _pointer_backend is None:
        return "show grid: no pointer backend wired — the grid is unavailable"
    if _grid is not None:
        dismiss_grid("replaced by a new grid")
    reading = _pointer_backend.read_for_show()
    if isinstance(reading, str):
        return f"show grid: {reading}; the grid did not open"
    x, y, output = reading.x, reading.y, reading.output
    if output is None or output[2] <= 0 or output[3] <= 0:
        return "show grid: the output under the pointer is unknown; the grid did not open"
    drawn = executors.overlay_draw(events.OverlayOp.SHOW_GRID, {"zones": zones(output)})
    if not drawn.accepted:
        return (
            "show grid: the grid overlay helper did not start — nothing was opened"
            if drawn.error == "helper-start-failed"
            else "show grid: the grid overlay refused to draw — nothing was opened"
        )
    session = _GridSession(output, output, x, y)
    _grid = session
    _log(
        f"grid shown: {GRID_ZONES} zones on output "
        f"{output[2]:g}x{output[3]:g}+{output[0]:g}+{output[1]:g}, pointer {x:g},{y:g}"
    )
    return None


def drill(number: int) -> None:
    """A spoken zone number while the grid is up: drill one level, or —
    when the drilled rect is at click size — click its center and end the
    session. Out-of-range numbers never reach here: decide swallows them
    as re-prompts (the pick card's rule)."""
    session = _grid
    if session is None or _pointer_backend is None:
        return
    target = subdivide(session.rect, number)
    if _is_click_size(target, session.level + 1):
        _fire(session, target)
        return
    session.rect = target
    session.level += 1
    session.drills += 1
    drawn = executors.overlay_draw(events.OverlayOp.SHOW_GRID, {"zones": zones(target)})
    if not drawn.accepted:
        # The dialogue cannot promise zones the screen does not show: the
        # session comes down (restore included), and nothing fired.
        _log(f"grid redraw refused ({drawn.error}) — dismissing with nothing fired")
        dismiss_grid("overlay died mid-drill")
        return
    if session.drills == 1:
        _log(
            f"first drill: zone {number}, now "
            f"{target[2]:g}x{target[3]:g}+{target[0]:g}+{target[1]:g}"
        )


def dismiss_grid(reason: str) -> bool:
    """Take the grid down and end the session: after `reason`, a number
    must not click a zone the screen no longer shows. The pointer goes
    back to its session-start position (a warp only — a teardown never
    fires a button). The reason is one of the fixed words, never
    transcript content."""
    global _grid
    if _grid is None:
        return False
    session = _grid
    _grid = None
    executors.overlay_draw(events.OverlayOp.HIDE_GRID)
    if _pointer_backend is not None:
        restored = _pointer_backend.warp(round(session.start_x), round(session.start_y))
        if restored is not None:
            _log(f"pointer restore refused: {restored}")
    _log(f"grid dismissed ({reason})")
    return True


def _is_click_size(rect: tuple[float, float, float, float], level: int) -> bool:
    """The terminal-drill rule: a rect at or under GRID_MIN_CLICK_PX on
    either edge, or a depth at the safety cap, is a point — its number
    clicks instead of drilling."""
    return (
        rect[2] < GRID_MIN_CLICK_PX or rect[3] < GRID_MIN_CLICK_PX or level >= GRID_MAX_LEVEL
    )


def _fire(session: _GridSession, rect: tuple[float, float, float, float]) -> None:
    """The terminal click: warp to the rect center, prove the position by
    reading, fire the left button, and end the session — the teardown
    restores the pointer. Any failure before the button refuses by name
    and fires nothing, and the session keeps its zones (the speaker can
    try another number); after the button the session always ends."""
    if _pointer_backend is None:
        return
    center_x, center_y = round(rect[0] + rect[2] / 2), round(rect[1] + rect[3] / 2)
    why = _pointer_backend.warp(center_x, center_y)
    if why is not None:
        _log(f"grid click refused: {why}; no button event, the grid stays up")
        return
    click_why = _pointer_backend.click()
    if click_why is not None:
        _log(f"grid click refused: {click_why}")
    else:
        _log(f"grid fired: click at {center_x},{center_y} after {session.level} drills")
    dismiss_grid("clicked" if click_why is None else "click refused")


def make_pointer_backend(
    wayland: bool,
    keyboard: uinput.VirtualKeyboard | None,
    *,
    finder=shutil.which,
    runner=subprocess.run,
) -> PointerBackend:
    """The daemon's stack decision (same XDG_SESSION_TYPE read as the
    rest of the startup): Wayland moves through the virtual device and
    reads through the KWin script channel; X11 moves, clicks and reads
    through xdotool (with the KWin read for the output rectangle)."""
    if wayland:
        return _KwinCursorBackend(keyboard)
    return _XdotoolBackend(finder=finder, runner=runner)
