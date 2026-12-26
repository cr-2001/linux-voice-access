"""b23_vs127_pilot — right/middle click by voice, and the hover-only grid.

Pilot (owner ruling: pilot-real-before-scripting, docs/VM-PLAYBOOK.md) for
VS-127 on both stacks. One Firefox window on the repo fixture page
tests/e2e/pages/vs127.html, whose big link is centered so a level-1 grid
zone 5 center lands on it; a small PLUMMETLINK anchor stands in for the
name ladder.

The injector is one process for one phrase list, and the grid session is
daemon-process state — so every multi-utterance grid cell runs as ONE
ctx.inject call. Evidence between the phrases comes from the host side:
this scenario reads kdotool/xdotool's pointer position and grabs a QMP
screenshot on a schedule alongside the running inject thread.

Cells: show grid + bare numbers (pointer follows each drill, zero fired
lines), right/middle click <n> (menu / background tab, pointer restored),
right/middle click on tagged numbers over show-numbers, right/middle click
<name>, refusal by name with the pointer unmoved, and one-origin at the
drill cap (re-hover moves, a click at the cap fires there and restores).
"""

from __future__ import annotations

import re
import threading
import time

PAGE = "file:///home/tester/linux_voice_access/tests/e2e/pages/vs127.html"
PROFILE = "/tmp/e2e-vs127"
PHRASE_PAUSE_S = 3.0  # room for the closed-loop warp + Firefox to settle
STARTUP_S = 2.5  # injector boot to first "PHRASE delivered"


def _read_pointer(ctx) -> tuple[int, int] | None:
    """(x, y) of the pointer in scene coordinates: kdotool on the Wayland
    stack (the grid's own coordinate space), xdotool on X11."""
    guest = ctx.g
    if ctx.stack == "x11":
        out = guest.sh(f"{guest.env_pre} xdotool getmouselocation --shell")
        x_match, y_match = re.search(r"X=(\d+)", out), re.search(r"Y=(\d+)", out)
    else:
        out = guest.sh(f"{guest.env_pre} kdotool getmouselocation")
        x_match, y_match = re.search(r"x:(\d+)", out), re.search(r"y:(\d+)", out)
    if not x_match or not y_match:
        ctx.log(f"pointer read failed: {out.strip()[:160]}")
        return None
    return (int(x_match.group(1)), int(y_match.group(1)))


def _shot(ctx, name: str) -> None:
    where = ctx.probes.screenshot(ctx.g, ctx.art / f"{name}.png")
    ctx.log(f"shot {name}: {where}")


def _close_popup(ctx) -> None:
    """Dismiss an open context menu so the next injected click reaches the
    page, not the menu's grab.

    On Wayland neither kdotool (no key injection) nor xdotool (XWayland only)
    reaches a native-Wayland Firefox, so Escape goes through the same uinput
    device the grid clicks use; only that seat's key events close the grab.
    """
    if ctx.stack == "x11":
        ctx.g.sh_try(f"{g_env(ctx)} xdotool key Escape")
    else:
        escape = (
            "import sys, time; "
            "sys.path.insert(0, '/home/tester/linux_voice_access/src'); "
            "from linux_voice_access import uinput; "
            "kb = uinput.VirtualKeyboard(); time.sleep(0.3); "
            "kb.send_chord('Escape')"
        )
        ctx.g.sh_try(f"python3 -c \"{escape}\"")
    time.sleep(0.8)


def g_env(ctx) -> str:
    return ctx.g.env_pre


def _dist(first, second) -> int:
    return max(abs(first[0] - second[0]), abs(first[1] - second[1]))


def _inject_timed(ctx, phrases, probes, pause: float = PHRASE_PAUSE_S) -> dict:
    """Run ctx.inject on a worker thread; from this thread read the pointer
    (and shoot) at `probes` = [(after_phrase_index, name, shoot_bool)],
    scheduled off the measured phrase rhythm. Returns {name: pointer}."""
    seen: dict[str, tuple[int, int] | None] = {}
    boom: list[BaseException] = []

    def worker():
        try:
            ctx.inject(list(phrases), pause=pause)
        except BaseException as exc:  # surfaced after join
            boom.append(exc)

    thread = threading.Thread(target=worker, daemon=True)
    started = time.monotonic()
    thread.start()
    for idx, name, shoot in probes:
        probe_at = STARTUP_S + (idx - 1) * pause + 0.9 if idx >= 1 else 0.4
        wait = started + probe_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        seen[name] = _read_pointer(ctx)
        ctx.log(f"probe {name}: t={time.monotonic() - started:5.1f}s pointer {seen[name]}")
        if shoot:
            _shot(ctx, name)
    thread.join(timeout=120 + 15 * len(phrases))
    if thread.is_alive():
        ctx.fail(f"inject({phrases}) timed out")
    if boom:
        raise boom[0]
    return seen


def run(ctx) -> int:
    guest = ctx.g
    ctx.log(f"stack={ctx.stack}")
    with ctx.phase("fixture"):
        guest.sh_try("pkill -x firefox")
        time.sleep(2.0)
        guest.sh_try("pkill -9 -x firefox")
        time.sleep(1.0)
        guest.sh("rpm -q python3-pyside6 >/dev/null || sudo dnf install -y python3-pyside6")
        ctx.fixture.firefox_page(PAGE, profile=PROFILE)
        if ctx.stack == "x11":
            guest.sh_try(f'{guest.env_pre} wmctrl -r "VS127 PILOT" -b add,maximized_vert,maximized_horz')
            time.sleep(1.5)
        time.sleep(2.0)
        _shot(ctx, "01_page")

    def expect_restored(cell: str, start, now) -> None:
        if start is None or now is None or _dist(start, now) > 6:
            ctx.fail(f"{cell}: pointer not restored ({now} vs start {start})")

    with ctx.phase("grid-drill-hover"):
        start = _read_pointer(ctx)
        ctx.log(f"cell1 session start: {start}")
        seen = _inject_timed(
            ctx,
            ["show grid", "four", "two", "six", "hide grid"],
            [
                (1, "02_grid_open", True),
                (2, "03_drill_four", True),
                (3, "04_drill_two", True),
                (4, "05_drill_six", True),
            ],
        )
        expect_restored("drill batch (hide grid)", start, _read_pointer(ctx))
        positions = [start] + [seen[shot] for shot in ("02_grid_open", "03_drill_four", "04_drill_two", "05_drill_six")]
        if len({position for position in positions if position is not None}) < 4:
            ctx.fail(f"drills did not move the pointer: {positions}")

    with ctx.phase("grid-right-click"):
        start = _read_pointer(ctx)
        _inject_timed(ctx, ["show grid", "right click five"], [])
        _shot(ctx, "06_grid_right_click_five")
        expect_restored("grid right click five", start, _read_pointer(ctx))
        _close_popup(ctx)

    with ctx.phase("grid-middle-click"):
        start = _read_pointer(ctx)
        _inject_timed(ctx, ["show grid", "middle click five"], [])
        _shot(ctx, "07_grid_middle_click_five")
        expect_restored("grid middle click five", start, _read_pointer(ctx))

    with ctx.phase("tagged-chips"):
        start = _read_pointer(ctx)
        _inject_timed(
            ctx,
            ["show numbers", "right click 1"],
            [(2, "14_tag_right_click_1", True)],
        )
        expect_restored("tag right click 1", start, _read_pointer(ctx))
        _close_popup(ctx)
        start = _read_pointer(ctx)
        _inject_timed(
            ctx,
            ["middle click 2", "hide numbers"],
            [(1, "15_tag_middle_click_2", True)],
        )
        expect_restored("tag middle click 2", start, _read_pointer(ctx))

    with ctx.phase("name-right-click"):
        start = _read_pointer(ctx)
        ctx.inject(["right click plummetlink"], pause=PHRASE_PAUSE_S)
        _shot(ctx, "08_name_right_click")
        expect_restored("name right click", start, _read_pointer(ctx))
        _close_popup(ctx)
    with ctx.phase("name-middle-click"):
        start = _read_pointer(ctx)
        ctx.inject(["middle click plummetlink"], pause=PHRASE_PAUSE_S)
        _shot(ctx, "09_name_middle_click")
        expect_restored("name middle click", start, _read_pointer(ctx))

    with ctx.phase("refusal"):
        start = _read_pointer(ctx)
        ctx.inject(["right click zzznotpresent"], pause=PHRASE_PAUSE_S)
        time.sleep(0.5)
        after = _read_pointer(ctx)
        ctx.log(f"refusal readback: before {start} after {after}")
        if start is None or after is None or start != after:
            ctx.fail("refusal by name moved the pointer")

    with ctx.phase("one-origin-at-cap"):
        start2 = _read_pointer(ctx)
        ctx.log(f"cap cell session start: {start2}")
        seen = _inject_timed(
            ctx,
            ["show grid", "four", "two", "six", "three", "seven", "right click six"],
            [
                (4, "10_at_cap", True),
                (5, "11_hover_three", True),
                (6, "12_hover_seven", True),
                (7, "13_cap_right_click_six", True),
            ],
        )
        three, seven = seen["11_hover_three"], seen["12_hover_seven"]
        if three is None or seven is None or _dist(three, seven) < 10:
            ctx.fail(f"re-hover at the cap did not move the pointer: {three} vs {seven}")
        now = _read_pointer(ctx)
        ctx.log(f"cap cell after fired click: {now} (start {start2}, last hover {seven})")
        expect_restored("cap cell (right click six)", start2, now)
        _close_popup(ctx)

    return 0 if not ctx.failed_steps else 1
