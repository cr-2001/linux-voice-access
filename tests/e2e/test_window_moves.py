"""Spoken window moves on a real desktop — pytest e2e.

Two rows that must never touch the wrong thing: the move-window row
carries the FOCUSED window to the spoken desktop number (the window
moves, the view stays where it is), and on a single-output boot the
screen-move row fires through the same route without budging the
window — there is no second screen to move to. Every verdict comes
from machine state: the deliver row (route/action/target/error),
KWin's own desktop read of the window with its numbering base
calibrated against the live view, the kdotool geometry, and the
window list together with the process table. The two-head layout leg
needs a second physical output and does not live in this file.
"""

from __future__ import annotations

import re
import shlex

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib import kwin_desktops
from e2e.lib.focus_ops import focus_cmd
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

MOVE_TWO = "move window to desktop two"
NEXT_SCREEN = "window to next screen"
PARK_X, PARK_Y = 300, 200  # the spot the single-head fixture is parked at, read back first


def direct_fire(ctx) -> None:
    """The posture both items measure, stated PER ITEM so no item can
    inherit another's config: the map row fires on first contact
    (confirm off) and the paste gate is off — no item here dictates a
    word, so a gate verdict would be an unmeasured second opinion.
    The two-desktop floor is the environment's guarantee
    (vm/provision/apply-policy.sh), never a test's setup."""
    kit.set_confirm(ctx, "off", 8)
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


def focus_hooks(ctx, title: str) -> list[str]:
    """The verified focus lane moves to the fixture window BEFORE the
    phrase is spoken, and the run blocks until the desktop agrees: the
    move executors read the active window at delivery time, so an
    unproven focus move would silently move something else."""
    return [
        "after:0:run:" + focus_cmd(ctx, rf"(?i){re.escape(title)}", app_name="konsole"),
        "after:0:wait_active:konsole",
    ]


def assert_fired(inj, phrase: str, **want: str) -> None:
    """The phrase fired exactly once and cleanly: one deliver row, the
    named route/action/target fields, and no executor error."""
    rows = inj.delivers(inj.g_of(1))
    assert len(rows) == 1, (
        f"{inj.tag}: {phrase!r} left {len(rows)} deliver rows, expected exactly one: "
        f"{[kit.truncate(r) for r in rows]!r}"
    )
    row = rows[0]
    wrong = {field: row.get(field) for field, value in want.items() if str(row.get(field)) != value}
    assert not wrong, (
        f"{inj.tag}: {phrase!r} delivered as {kit.truncate(row)} — expected {want} "
        "without an executor error"
    )
    assert not row.get("error"), f"{inj.tag}: {phrase!r} fired with an error: {kit.truncate(row)}"


def window_desktop(ctx, title: str) -> int:
    """KWin's desktop number for the titled window (the kwin_desktops
    helper tries qdbus introspection, then kdotool, then wmctrl, and
    the answering method rides in the failure line). A missing window
    answers with no hits, so this read doubles as the window-list
    survival check; the numbering base stays discovered, never assumed."""
    got = kwin_desktops.window_desktops(ctx.g, rf"(?i){re.escape(title)}")
    assert got["hits"], (
        f"no KWin desktop read answered for {title!r} — the window is not in the "
        f"list: {got['error']} (tried {got['methods_tried']})"
    )
    return int(got["hits"][0]["desktop"])


def window_geometry(ctx, wid: str) -> tuple[int, int] | None:
    """Top-left (x, y) from kdotool — the same verb on both stacks."""
    out = ctx.g.sh_try(f"{ctx.g.env_pre} kdotool getwindowgeometry {shlex.quote(wid)}")
    match = re.search(r"Position:\s*(-?\d+),(-?\d+)", out)
    return (int(match.group(1)), int(match.group(2))) if match else None


def evidence_shot(ctx, shots, name: str) -> None:
    """One full-desktop shot for the artifact dir: evidence for the human
    read, never part of a verdict, so a failed shot is logged."""
    try:
        shots.take(name)
    except ctx.probes.ProbeError as e:
        ctx.log(f"shot {name} failed: {e}")


async def test_a_spoken_move_sends_the_window_to_the_named_desktop(ctx, desktop, shots):
    """A titled, focused konsole hears "move window to desktop two":
    KWin's own desktop read of that window must then land on 2 (base
    calibrated against the live view), the window must survive the move
    on the window list and in the process table, and the move must be
    one clean route=command deliver. "desktop n" is a view verb and
    "move window" a window verb: the view never follows the window."""
    direct_fire(ctx)
    title = "VS12MOVE"
    _wid, pid = await kit.spawn_titled_window(ctx, title)
    try:
        view = int(str(ctx.probes.desktop(ctx.g)).strip())
        raw_before = window_desktop(ctx, title)
        offset = raw_before - view  # the read's numbering base, fixed while the window sits on the view
        inj = await kit.inject(ctx, [MOVE_TWO], hooks=focus_hooks(ctx, title))
        assert_fired(inj, MOVE_TWO, route="command", action="move_window", target="2")
        raw_after = window_desktop(ctx, title)
        assert raw_after == 2 + offset, (
            f"{inj.tag}: the window's desktop read {raw_after} after {MOVE_TWO!r}, expected "
            f"{2 + offset} (spoken 2 + calibrated offset {offset} from view {view})"
        )
        view_after = int(str(ctx.probes.desktop(ctx.g)).strip())
        assert view_after == view, (
            f"{inj.tag}: the VIEW followed the window ({view} -> {view_after}) — moving a "
            "window is a window verb, it never takes the desktop with it"
        )
        assert pid in kit.proc_pids(ctx, "konsole"), (
            f"{inj.tag}: the moved window's konsole process {pid} is gone — a move is not a close"
        )
        evidence_shot(ctx, shots, "window-moved-to-two")
    finally:
        await kit.close_titled_windows(ctx, title)


async def test_a_single_head_desktop_stays_put_when_asked_to_move_screens(ctx, desktop, shots):
    """With one output the screen-move row still routes as a clean
    command, but nothing may move: the fixture window, parked at a
    known spot and read back there, sits at that same spot after the
    phrase, and the deliver row carries no executor error — there is
    no second screen to move to."""
    direct_fire(ctx)
    # The Xwayland Video Bridge placeholder steals activation when it
    # wakes, and an invokeShortcut then lands on it instead of the
    # fixture. Bracketed pattern: a bare one matches this command line.
    ctx.g.sh_try("pkill -f '[x]waylandvideobridge'; true")
    title = "VS12HEAD"
    wid, _pid = await kit.spawn_titled_window(ctx, title)
    try:
        ctx.g.sh_try(
            f"{ctx.g.env_pre} kdotool windowmove {shlex.quote(wid)} {PARK_X} {PARK_Y}"
        )
        parked = (PARK_X, PARK_Y)
        await wait_for(
            "the fixture window parked at the known spot",
            lambda: (window_geometry(ctx, wid) == parked) or None,
            timeout=10.0,
            interval=0.5,
        )
        inj = await kit.inject(ctx, [NEXT_SCREEN], hooks=focus_hooks(ctx, title))
        assert_fired(
            inj, NEXT_SCREEN, route="command", action="kde", target="kwin/Window to Next Screen"
        )
        moved = window_geometry(ctx, wid)
        assert moved == parked, (
            f"{inj.tag}: {NEXT_SCREEN!r} on a single-output boot moved the window "
            f"{parked} -> {moved}: there is no second screen to move to"
        )
        assert kit.titled_windows(ctx, title), (
            f"{inj.tag}: the window left the KWin list across {NEXT_SCREEN!r} — "
            "a no-op move must not close anything"
        )
        evidence_shot(ctx, shots, "single-head-stayed-put")
    finally:
        await kit.close_titled_windows(ctx, title)
