#!/usr/bin/env python
"""The voice-mouse grid session (VS-131): drill math, the swallow rule,
teardown with pointer restore, the per-stack pointer backends,
and the SetCursor wire — all on deterministic fakes (no live host, no
overlay process, no compositor).

Run: python tests/test_grid.py (via pytest; nothing touches /dev/uinput
or a session bus).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from linux_voice_access import decide, events, executors, grid, identity  # noqa: E402
from linux_voice_access.grammar import load_map  # noqa: E402

MAP = load_map(ROOT / "grammar" / "commands.toml")
OUTPUT = (0.0, 0.0, 1280.0, 800.0)


class FakeBackend(grid.PointerBackend):
    """The pointer as the grid sees it: reads answer from a scripted
    position, warp moves and records, click records — so every test can
    assert the exact move/click choreography."""

    def __init__(self, cursor=(640.0, 400.0), output=OUTPUT):
        self.cursor = cursor
        self.output = output
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[int, int]] = []
        self.reads = 0
        self.fail_warp: str | None = None
        self.fail_click: str | None = None

    def read_for_show(self):
        self.reads += 1
        return grid.Read(self.cursor[0], self.cursor[1], self.output)

    def read_cursor(self):
        self.reads += 1
        return grid.Read(self.cursor[0], self.cursor[1], self.output)

    def warp(self, x, y):
        if self.fail_warp is not None:
            return self.fail_warp
        self.moves.append((x, y))
        self.cursor = (float(x), float(y))
        return None

    def click(self):
        if self.fail_click is not None:
            return self.fail_click
        self.clicks.append((round(self.cursor[0]), round(self.cursor[1])))
        return None


class DrawRecorder:
    """Stands in for executors.overlay_draw: records ops, answers ok
    (or a named refusal)."""

    def __init__(self, accepted=True, error=""):
        self.calls: list[tuple[object, object]] = []
        self.accepted = accepted
        self.error = error

    def __call__(self, kind, payload=None):
        self.calls.append((kind, payload))
        return events.DrawResult(
            request=len(self.calls), kind=kind, accepted=self.accepted, error=self.error
        )

    def kinds(self):
        return [kind for kind, _payload in self.calls]


@pytest.fixture
def harness(monkeypatch):
    """grid + fake backend + fake overlay pipe, reset per test."""
    backend = FakeBackend()
    draw = DrawRecorder()
    monkeypatch.setattr(executors, "overlay_draw", draw)
    grid.set_pointer_backend(backend)
    yield backend, draw
    grid.dismiss_grid("test teardown")
    grid.set_pointer_backend(None)


def shown_zones(draw: DrawRecorder):
    """The payload of the last SHOW_GRID draw."""
    for kind, payload in reversed(draw.calls):
        if kind is events.OverlayOp.SHOW_GRID:
            return payload
    return None


# --- drill arithmetic -----------------------------------------------------------


def test_subdivide_cuts_thirds_with_shared_edges_and_numbering_runs_left_to_right_top_to_bottom():
    rect = (0.0, 0.0, 300.0, 300.0)
    assert grid.subdivide(rect, 1) == (0, 0, 100, 100)
    assert grid.subdivide(rect, 4) == (0, 100, 100, 100)
    assert grid.subdivide(rect, 9) == (200, 200, 100, 100)
    assert grid.subdivide((0.0, 0.0, 1281.0, 1281.0), 5) == (427, 427, 427, 427)
    covered = [grid.subdivide((0.0, 0.0, 1280.0, 800.0), num) for num in range(1, 10)]
    for x, _y, w, _h in covered:
        assert x >= 0 and x + w <= 1280
    # Siblings share edges: no gap and no overlap along a row.
    row = sorted(grid.subdivide((0.0, 0.0, 1000.0, 100.0), num) for num in (1, 2, 3))
    assert row[0][0] + row[0][2] == row[1][0] and row[1][0] + row[1][2] == row[2][0]


def test_three_three_two_reaches_the_matching_sub_rect_and_the_zones_redraw(harness):
    backend, draw = harness
    big = (0.0, 0.0, 9000.0, 9000.0)  # far above click size: three drills, no click
    backend.cursor = (10.0, 10.0)
    backend.output = big
    assert grid.show_grid() is None
    s1 = grid.subdivide(big, 3)
    grid.drill(3)
    assert grid.grid_session().rect == s1
    s2 = grid.subdivide(s1, 3)
    grid.drill(3)
    assert grid.grid_session().rect == s2
    s3 = grid.subdivide(s2, 2)
    grid.drill(2)
    assert grid.grid_session().rect == s3
    assert shown_zones(draw) == {"zones": grid.zones(s3)}, "the redraw paints the new sub-rect"
    assert not backend.clicks, "still drilling — nothing clicked yet"


def test_a_drill_at_click_size_clicks_the_center_and_returns_the_pointer(harness):
    backend, draw = harness
    assert grid.show_grid() is None
    start = backend.cursor
    s1 = grid.subdivide(OUTPUT, 3)
    grid.drill(3)
    s2 = grid.subdivide(s1, 3)
    grid.drill(3)
    s3 = grid.subdivide(s2, 2)  # 47x29 on a 1280x800 output: click size
    assert min(s3[2], s3[3]) < grid.GRID_MIN_CLICK_PX
    grid.drill(2)
    center_x = round(s3[0] + s3[2] / 2)
    center_y = round(s3[1] + s3[3] / 2)
    assert backend.clicks == [(center_x, center_y)], "exactly one click, at the zone center"
    assert backend.moves == [(center_x, center_y), (round(start[0]), round(start[1]))], (
        "warp to the center, then the teardown restore — pointer back at session start"
    )
    assert draw.kinds()[-1] is events.OverlayOp.HIDE_GRID, "the zones come down"
    assert grid.grid_session() is None, "the session ended with the click"


def test_a_warp_that_refuses_fires_no_button_event_and_keeps_the_grid(harness):
    backend, draw = harness
    assert grid.show_grid() is None
    grid.drill(3)
    grid.drill(3)
    backend.fail_warp = "the pointer did not converge on 900,600 (last read 905,610)"
    grid.drill(2)  # terminal size -> would click
    assert backend.clicks == [], "a refused warp fires nothing"
    assert grid.grid_session() is not None, "the grid stays up for another number"
    assert draw.kinds()[-1] is not events.OverlayOp.HIDE_GRID, "the zones stay painted"


# --- teardown: restore, cancel, replacement ------------------------------------


def test_teardown_restores_the_pointer_without_a_button_event(harness):
    backend, draw = harness
    assert grid.show_grid() is None
    grid.drill(4)
    start = (640.0, 400.0)  # session start (read at show time)
    backend.cursor = (900.0, 700.0)  # the speaker dragged the mouse meanwhile
    assert grid.dismiss_grid("dismissed by name") is True
    assert backend.moves[-1] == (round(start[0]), round(start[1])), (
        "the teardown warps back to the session start"
    )
    assert backend.clicks == [], "a teardown never fires a button"
    assert draw.kinds()[-1] is events.OverlayOp.HIDE_GRID


def test_show_grid_refuses_by_name_without_the_backend_the_read_or_the_draw(capsys):
    draw = DrawRecorder()
    monkey_ok = None  # local patch instead of monkeypatch fixture (plain-callable test)
    original = executors.overlay_draw
    executors.overlay_draw = draw
    try:
        grid.set_pointer_backend(None)
        why = grid.show_grid()
        assert why is not None and "no pointer backend" in why
        assert draw.calls == [], "a refused show draws nothing"

        class SilentBackend(FakeBackend):
            def read_for_show(self):
                return "the cursor position did not answer (KWin read timed out)"

        grid.set_pointer_backend(SilentBackend())
        why = grid.show_grid()
        assert why is not None and "KWin read timed out" in why, "the refusal names the lane"

        grid.set_pointer_backend(FakeBackend(output=None))
        why = grid.show_grid()
        assert why is not None and "output" in why, "an unknown output refuses"

        grid.set_pointer_backend(FakeBackend())
        executors.overlay_draw = DrawRecorder(accepted=False, error="helper-start-failed")
        why = grid.show_grid()
        assert why is not None and "helper did not start" in why
        assert grid.grid_session() is None, "a grid that cannot draw is not armed"
    finally:
        executors.overlay_draw = original
        grid.set_pointer_backend(None)
        assert monkey_ok is None


# --- the swallow rule (decide) ---------------------------------------------------


def route(text, grid_up=True, mode="default"):
    return decide.utterance_route(
        text, MAP, mode, grid_zone_count=lambda: grid.GRID_ZONES if grid_up else 0
    )


@pytest.mark.parametrize("text", ["one", "three", "nine", "5"])
def test_a_shown_zone_number_drills_and_reaches_nothing_else(text):
    decision = route(text)
    assert decision.kind == "grid" and decision.grid_drill == decide.hints.spoken_number(text)
    assert decision.command is None, "a zone number is dialogue, never a routed command"


@pytest.mark.parametrize("text", ["ten", "zero", "one hundred"])
def test_a_number_outside_the_nine_zones_is_swallowed_and_fires_nothing(text):
    decision = route(text)
    assert decision.kind == "grid" and decision.grid_ignore, "re-prompt: the grid stays"
    assert decision.command is None


@pytest.mark.parametrize("text", ["hide grid", "cancel", "escape"])
def test_the_cancel_words_dismiss_the_grid(text):
    decision = route(text)
    assert decision.kind == "grid" and decision.grid_cancel
    assert decision.command is None, "'escape' dismisses the grid — it does not press the key"


@pytest.mark.parametrize(
    ("text", "target"),
    [("show numbers", "show_numbers"), ("show names", "show_names")],
)
def test_a_competing_overlay_command_replaces_the_grid_then_routes(text, target):
    decision = route(text)
    assert decision.kind == "grid" and decision.grid_replace
    assert decision.command is not None and decision.command.target == target, (
        "the decision carries the row so the normal route runs after the teardown"
    )


@pytest.mark.parametrize(
    "text",
    ["page down", "switch to konsole", "click ok", "hello there", "close window", "period"],
)
def test_every_other_utterance_is_swallowed_while_the_grid_is_up(text):
    decision = route(text)
    assert decision.kind == "grid" and decision.grid_ignore
    assert decision.command is None, "a swallowed utterance never reaches an executor"


def test_mode_and_hotword_switches_still_reach_through_the_grid():
    assert route("command mode").kind == "mode"
    assert route("voice access deactivate").kind == "hotword"


def test_with_no_grid_up_everything_routes_as_usual():
    assert route("page down", grid_up=False).kind == "command"
    assert route("show grid", grid_up=False).command.target == "show"
    assert route("hide grid", grid_up=False).command.target == "hide"
    assert route("three", grid_up=False).kind in ("dictate", "refuse")


def test_the_grid_holds_even_in_command_mode_for_a_dictated_word():
    decision = route("hello there", mode="command")
    assert decision.kind == "grid" and decision.grid_ignore, (
        "the dialogue rule runs before the command-mode refusal"
    )


# --- the Wayland warp loop --------------------------------------------------------


def test_the_relative_warp_loop_converges_by_measured_deltas(monkeypatch):
    """The scripted positions simulate an accelerated pointer: the first
    big step overshoots, the next steps close in, and the loop stops when
    the read agrees with the target — each send is the measured delta."""
    identity.clear()
    positions = iter([(640.0, 400.0), (60.0, 25.0), (105.0, 98.0), (100.0, 100.0)])

    class ScriptedKwin:
        @staticmethod
        def read_cursor():
            x, y = next(positions)
            identity.push_window_cursor(f"{x},{y};0,0,1280,800")
            return True

    monkeypatch.setattr(grid.kwinscript, "read_cursor", ScriptedKwin.read_cursor)
    monkeypatch.setattr(grid, "_WARP_SETTLE_S", 0.0)

    class FakeKeyboard:
        def __init__(self):
            self.steps: list[tuple[int, int]] = []

        def send_move(self, dx, dy):
            self.steps.append((dx, dy))

    keyboard = FakeKeyboard()
    backend = grid._KwinCursorBackend(keyboard)
    assert backend.warp(100, 100) is None
    assert keyboard.steps == [(-270, -150), (18, 33), (-2, 1)], (
        "the first batch is the delta over the start gain (land short); "
        "later batches divide by the measured gain, never a guessed absolute"
    )


def test_an_accelerated_pointer_that_doubles_every_batch_converges(monkeypatch):
    """The guest pilot's failure, pinned: KWin's adaptive acceleration
    landed big batches at ~2x, and a loop that sent the full remaining
    delta oscillated between two points until it ran out of reads. The
    measured-gain loop sends half, lands on target, and stops."""
    identity.clear()
    position = [0.0, 0.0]

    class AccelSeat:
        @staticmethod
        def read_cursor():
            identity.push_window_cursor(f"{position[0]},{position[1]};0,0,1280,800")
            return True

    monkeypatch.setattr(grid.kwinscript, "read_cursor", AccelSeat.read_cursor)
    monkeypatch.setattr(grid, "_WARP_SETTLE_S", 0.0)

    class FakeKeyboard:
        def __init__(self):
            self.steps: list[tuple[int, int]] = []

        def send_move(self, dx, dy):
            self.steps.append((dx, dy))
            position[0] += 2 * dx  # the seat's measured gain: every batch doubles
            position[1] += 2 * dy

    keyboard = FakeKeyboard()
    backend = grid._KwinCursorBackend(keyboard)
    assert backend.warp(100, 100) is None
    assert keyboard.steps == [(50, 50)], "one halved batch lands exactly on target"


def test_a_warp_loop_that_never_converges_refuses_without_touching_the_button(monkeypatch):
    identity.clear()

    class StuckKwin:
        @staticmethod
        def read_cursor():
            identity.push_window_cursor("640,400;0,0,1280,800")
            return True

    monkeypatch.setattr(grid.kwinscript, "read_cursor", StuckKwin.read_cursor)
    monkeypatch.setattr(grid, "_WARP_SETTLE_S", 0.0)

    class FakeKeyboard:
        def __init__(self):
            self.steps = 0
            self.clicks = 0

        def send_move(self, _dx, _dy):
            self.steps += 1

        def send_click(self, _button):
            self.clicks += 1

    keyboard = FakeKeyboard()
    backend = grid._KwinCursorBackend(keyboard)
    why = backend.warp(100, 100)
    assert why is not None and "did not converge" in why
    assert keyboard.steps == grid._WARP_MAX_READS, "the loop bounds itself"
    assert keyboard.clicks == 0


# --- the X11 backend --------------------------------------------------------------


def test_the_x11_backend_reads_moves_and_clicks_through_xdotool():
    calls: list[list[str]] = []

    def finder(tool):
        return f"/usr/bin/{tool}"

    class Seat:
        """A virtual X11 pointer: xdotool calls move it, reads report
        it — so warp's landing proof is checked, not assumed."""

        def __init__(self):
            self.x, self.y = 640, 400

        def __call__(self, argv, **_kwargs):
            calls.append(argv)
            out = ""
            if argv[1:] == ["getmouselocation", "--shell"]:
                out = f"X={self.x}\nY={self.y}\nSCREEN=0\nWINDOW=9437187\n"
            elif argv[1] == "mousemove":
                self.x, self.y = int(argv[2]), int(argv[3])

            class Proc:
                returncode = 0
                stdout = out
                stderr = ""

            return Proc()

    backend = grid._XdotoolBackend(finder=finder, runner=Seat())
    read = backend.read_cursor()
    assert read == grid.Read(640.0, 400.0), "getmouselocation --shell parsed"
    assert backend.warp(100, 100) is None
    assert calls[1] == ["/usr/bin/xdotool", "mousemove", "100", "100"]
    assert calls[0] == ["/usr/bin/xdotool", "getmouselocation", "--shell"]
    assert backend.click() is None
    assert calls[-1] == ["/usr/bin/xdotool", "click", "1"]


def test_the_x11_backend_names_a_missing_tool_and_a_position_that_will_not_land():
    def no_finder(_tool):
        return None

    backend = grid._XdotoolBackend(finder=no_finder, runner=lambda *a, **k: None)
    why = backend.read_cursor()
    assert isinstance(why, str) and "xdotool" in why, "the refusal names the tool"

    class Miss:
        returncode = 0
        stdout = "X=100\nY=101\nSCREEN=0\nWINDOW=1\n"  # never lands
        stderr = ""

    backend = grid._XdotoolBackend(
        finder=lambda _tool: "/usr/bin/xdotool", runner=lambda *_a, **_k: Miss()
    )
    why = backend.warp(50, 50)
    assert why is not None and "did not land" in why, "an unverified position is a refusal"


# --- the SetCursor wire -----------------------------------------------------------


def test_setcursor_payloads_parse_or_drop_with_the_revision_only_moving_on_accept():
    identity.clear()
    before = identity.cursor_push_count()
    identity.push_window_cursor("640.5,400;0,0,1280,800")
    assert identity.active_cursor() == (640.5, 400.0)
    assert identity.active_output() == (0.0, 0.0, 1280.0, 800.0)
    assert identity.cursor_push_count() == before + 1
    for bad in ["640,400", "640,400;0,0,1280", "x,y;0,0,1280,800", None, 7]:
        identity.push_window_cursor(bad)
    assert identity.cursor_push_count() == before + 1, "malformed pushes never bump the revision"
    assert identity.active_cursor() == (640.5, 400.0), "keep-last survives a drop"
    identity.clear()
    assert identity.active_cursor() is None, "a restarted KWin has pushed nothing"


def test_the_cursor_read_script_pushes_cursor_and_output_over_the_identity_channel():
    source = grid.kwinscript.cursor_read_script_source()
    assert "workspace.cursorPos" in source, "the read uses the property proven on both stacks"
    assert "workspace.screenAt" in source, "the output comes from the screen under the pointer"
    assert identity.CURSOR_METHOD in source, "the literal is identity.py's, never duplicated"
    assert identity.OBJECT_PATH in source and identity.BUS_NAME in source


# --- daemon vocabulary ------------------------------------------------------------


def test_the_grid_rows_are_map_commands_the_executors_refuse_to_run():
    show = MAP.match_command("show grid")
    assert show is not None and show.action == "grid" and show.target == "show"
    hide = MAP.match_command("hide grid")
    assert hide is not None and hide.action == "grid" and hide.target == "hide"

    class Cmd:
        action = "grid"
        target = "show"
        in_: ClassVar = {}
        say = "show grid"
        raw = "show grid"

    with pytest.raises(RuntimeError, match="daemon-owned"):
        executors.run(Cmd(), None)
