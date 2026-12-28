#!/usr/bin/env python
"""Mode-state toast gate: payloads, hold timers, failure throttle, dead helper,
command-toast flag.

Run: python tests/test_toast.py (fake surface/timer/clock; nothing sleeps).
"""

from __future__ import annotations

import json
import sys
import time as wall
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import events, executors, toast
from linux_voice_access.lane import named_lane
from linux_voice_access.overlay_helper import OverlayHelper
from reactivex.disposable import BooleanDisposable, Disposable
from reactivex.scheduler.periodicscheduler import PeriodicScheduler


class FakeTimer:
    """The timer seam: no thread, and the test decides when the hold ends.
    A lane schedules its timer pending, so started is set at creation."""

    created: ClassVar[list[FakeTimer]] = []

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action
        self.cancelled = False
        self.started = True
        FakeTimer.created.append(self)

    def dispose(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if not self.cancelled:
            self.action()


class FakeLane(PeriodicScheduler):
    """The scheduler seam: schedule runs the action inline (the reply-slot
    call answers on the spot), and schedule_relative hands back the
    FakeTimer the test fires or the gate disposes. now is the test clock,
    so the failure throttle measures its windows without sleeping, and the
    Scheduler base carries the conversions reactivex' operators ask for.
    PeriodicScheduler (like the production named_lane) is what the hold
    watchdog's rx.interval demands."""

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock = clock

    @property
    def now(self) -> datetime:
        if self._clock is None:
            return datetime.now(UTC)
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=self._clock())

    def schedule(self, action, state=None) -> BooleanDisposable:
        action(self, state)
        return BooleanDisposable()

    def schedule_relative(self, duetime, action, state=None) -> FakeTimer:
        return FakeTimer(duetime, lambda *_args: action(self, state))

    def schedule_absolute(self, duetime, action, state=None) -> FakeTimer:
        delay = max(0.0, (duetime - self.now).total_seconds())
        return self.schedule_relative(delay, action, state)


class Surface:
    """The overlay client seam: records the cards it was shown (draws) or
    refuses (dead helper), and counts the clears."""

    def __init__(self, *, draws=True) -> None:
        self.shown: list[dict] = []
        self.cleared = 0
        self.draws = draws
        self.raises = False

    def show(self, card) -> bool:
        if self.raises:
            raise RuntimeError("compositor said no")
        if self.draws:
            self.shown.append(card)
        return self.draws

    def hide(self) -> bool:
        self.cleared += 1
        return True


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


LOGS: list[str] = []


def make_gate(
    *,
    surface: Surface | None = None,
    clock: Clock | None = None,
    command_toasts: bool = False,
):
    """One gate on the seams above; (gate, surface, clock)."""
    FakeTimer.created = []
    LOGS.clear()
    surface = surface or Surface()
    clock = clock or Clock()
    gate = toast.ModeToast(
        show=surface.show,
        hide=surface.hide,
        log=LOGS.append,
        command_toasts=command_toasts,
        scheduler=FakeLane(clock),
    )
    return gate, surface, clock


def armed_hold(gate) -> float:
    """Seconds from the lane's now to the shown card's hold deadline."""
    assert gate._deadline is not None, "a drawn card has a hold deadline"
    return (gate._deadline - gate._lane.now).total_seconds()


def expire_hold(gate, clock, seconds) -> None:
    """Run a hold out: pass the clock beyond the deadline and fire the
    watchdog tick. Returns the cleared count delta (0 when the card is
    already gone — a late tick stays quiet)."""
    clock.advance(seconds)
    tick = FakeTimer.created[-1]
    assert tick.interval == toast.HOLD_TICK_S, "the hold is watched by the interval"
    tick.fire()


# --- the seven payloads -------------------------------------------------------
def test_every_mode_switch_shows_its_exact_card_and_arms_a_two_second_hold():
    """Every mode switch draws its exact card and arms its 2.0 s hold."""
    g, s, _clock = make_gate()
    cases = [
        (
            "command",
            {
                "heading": "Command mode",
                "detail": "Voice commands only - dictation is off",
                "muted": False,
            },
        ),
        (
            "default",
            {"heading": "Default mode", "detail": "Voice commands and dictation", "muted": False},
        ),
        (
            "dictation",
            {
                "heading": "Dictation mode",
                "detail": "Everything you say is typed as text",
                "muted": False,
            },
        ),
    ]
    for name, payload in cases:
        assert g.show_mode_switch(name) is True, f"mode {name} answers drawn"
        assert s.shown[-1] == payload, f"mode {name} shows the exact payload"
        assert armed_hold(g) == 2.0, f"mode {name} arms a 2.0 s hold"
    assert g.show_mode_switch("telepathy") is False and len(s.shown) == 3, (
        "an unknown mode name draws nothing"
    )


def test_arming_the_mic_shows_listening_and_disarming_shows_microphone_off():
    """Arming and disarming the mic show Listening / Microphone off with
    1.2 s holds; only the disarmed card is muted, and it is a one-liner."""
    g, s, _clock = make_gate()
    assert g.show_mic_state(armed=True) is True, "armed answers drawn"
    assert s.shown[-1] == {
        "heading": "Listening",
        "detail": "Press again to stop",
        "muted": False,
    }, "armed shows Listening"
    assert armed_hold(g) == 1.2, "armed arms a 1.2 s hold"
    assert g.show_mic_state(armed=False) is True, "disarmed answers drawn"
    assert s.shown[-1] == {"heading": "Microphone off", "detail": None, "muted": True}, (
        "disarmed shows Microphone off (null detail, muted)"
    )
    assert armed_hold(g) == 1.2, "disarmed arms a 1.2 s hold"


def test_the_startup_ready_card_shows_the_current_mode_and_mutes_with_the_mic_state():
    """Startup card: fixed heading, capitalized mode as detail, muted follows
    armed state, 2.0 s hold; it is the only card startup draws."""
    g, s, _clock = make_gate()
    assert g.show_ready(armed=False) is True, "ready answers drawn"
    assert s.shown[-1] == {
        "heading": "linux-voice-access ready",
        "detail": "Default mode",
        "muted": True,
    }, "ready shows the default-mode card"
    assert len(s.shown) == 1, "one card only: the mode wiring adds nothing on startup"
    assert armed_hold(g) == 2.0, "ready arms a 2.0 s hold"
    g.show_mode_switch("dictation")
    g.show_ready(armed=True)
    assert s.shown[-1] == {
        "heading": "linux-voice-access ready",
        "detail": "Dictation mode",
        "muted": False,
    }, "ready follows the mode and the armed state"
    g.show_ready(armed=False)
    assert s.shown[-1]["muted"] is True, "an unarmed start paints the muted glyph"


def test_the_mic_failure_card_arms_a_three_second_hold_and_the_bus_row_draws_once_per_throttle_window():
    """The mic-failure card is the third payload and re-arms its own 3.0 s
    hold; the throttle is the bus row's operator: the first failure of a
    FAILURE_THROTTLE_S (30 s) window draws, later ones inside it draw
    nothing, and the window restarts from each draw."""
    g, s, clock = make_gate()
    sub = g.open_consumer()
    try:
        events.mic_failure.on_next(events.MicFailure())
        assert s.shown[-1] == {
            "heading": "Microphone unavailable",
            "detail": "check the input device",
            "muted": True,
        }, "failure shows Microphone unavailable"
        assert armed_hold(g) == 3.0, "failure arms a 3.0 s hold"
        events.mic_failure.on_next(events.MicFailure())
        clock.advance(29.0)
        events.mic_failure.on_next(events.MicFailure())
        assert len(s.shown) == 1, "the throttle drew no second card inside the window"
        clock.advance(1.0)
        events.mic_failure.on_next(events.MicFailure())
        assert len(s.shown) == 2, "re-shown at 30 s: the re-show is the second card"
        clock.advance(29.0)
        events.mic_failure.on_next(events.MicFailure())
        assert len(s.shown) == 2, "the throttle restarted from the re-show"
        clock.advance(1.0)
        events.mic_failure.on_next(events.MicFailure())
        assert len(s.shown) == 3, "and the next window's first failure draws again"
    finally:
        sub.dispose()


# --- the command toast --------------------------------------------------------
def test_a_fired_command_with_the_flag_on_shows_its_phrase_top_pinned_for_three_seconds():
    """Flag on: the canonical phrase, one unmuted line pinned to the top,
    and the same daemon-owned 3.0 s hold and clear as every other card."""
    g, s, _clock = make_gate(command_toasts=True)
    assert g.show_segment("page down", "command") is True, "the command card draws"
    assert s.shown[-1] == {
        "heading": "page down",
        "detail": None,
        "muted": False,
        "placement": "top",
    }, "the command card is the phrase alone, placement top"
    assert armed_hold(g) == 3.0, "the command card arms a 3.0 s hold"
    expire_hold(g, _clock, 3.0)
    assert s.cleared == 1, "the hold ending clears it like every other card"


def test_the_command_card_stays_off_the_surface_when_the_flag_is_off_and_never_paints_for_dictation():
    """[overlay].command_toasts defaults false: command segments draw
    nothing. With the flag on, a dictation segment and empty text still
    draw nothing."""
    g_off, s_off, _clock = make_gate()
    assert g_off.show_segment("page down", "command") is False, "flag off swallows the command card"
    assert s_off.shown == [], "flag off draws nothing at all"
    g_on, s_on, _clock = make_gate(command_toasts=True)
    assert g_on.show_segment("minutes of the whole meeting", "dictation") is False, (
        "a dictation segment never toasts"
    )
    assert g_on.show_segment("", "command") is False, "empty text draws no empty card"
    assert s_on.shown == [], "nothing crossed the surface"


def test_the_state_cards_keep_their_payloads_and_holds_with_the_command_flag_on():
    """The flag gates command cards only: mode, mic and failure cards keep
    their exact payloads, their holds, and no placement field on the wire."""
    g, s, _clock = make_gate(command_toasts=True)
    assert g.show_mode_switch("command") is True, "the mode card draws with the flag on"
    assert s.shown[-1]["heading"] == "Command mode"
    assert armed_hold(g) == 2.0, "the mode hold is untouched"
    assert g.show_mic_state(armed=True) is True and armed_hold(g) == 1.2, (
        "the mic hold is untouched"
    )
    assert g.show_mic_failure() is True and armed_hold(g) == 3.0, (
        "the failure hold is untouched"
    )
    assert sorted(s.shown[-1]) == ["detail", "heading", "muted"], (
        "state cards keep the placement-free wire shape"
    )


# --- replacement and the hold -------------------------------------------------
def test_the_hold_timer_expiring_clears_the_card_once_and_a_late_fire_clears_nothing():
    """The hold is the daemon's: when the deadline passes, the gate clears
    the card exactly once, and a later tick for nothing is quiet."""
    g, s, clock = make_gate()
    g.show_mic_state(armed=True)
    expire_hold(g, clock, 1.2)
    assert s.cleared == 1, "the hold ending clears the card"
    assert g.current is None, "the gate knows the card is gone"
    expire_hold(g, clock, 1.2)
    assert s.cleared == 1, "a second tick after the clear hides nothing more"


def test_a_new_event_replaces_the_shown_card_and_restarts_the_hold_without_clearing():
    """A new event replaces the shown card (no clear in between) and
    restarts the hold on the new event's deadline; a tick before that
    deadline keeps the card, the one past it clears it once."""
    g, s, clock = make_gate()
    g.show_mode_switch("command")
    g.show_mic_state(armed=True)
    assert len(s.shown) == 2 and s.shown[-1]["heading"] == "Listening", (
        "the new card replaced the old on the surface"
    )
    assert s.cleared == 0, "no clear ran between the two cards"
    assert armed_hold(g) == 1.2, "the hold restarted on the new event's deadline"
    expire_hold(g, clock, 0.5)
    assert s.cleared == 0 and g.current is not None, "a tick before the deadline keeps the card"
    expire_hold(g, clock, 0.7)
    assert s.cleared == 1, "the live hold ending does clear it"


# --- the dead-helper rule ------------------------------------------------------
def test_a_surface_that_cannot_draw_returns_false_without_a_timer_and_logs_one_line_per_miss_streak():
    """A surface that cannot draw costs the card, not the route: False in,
    no timer, one fixed-word log line for the whole miss streak."""
    broken_surface = Surface(draws=False)
    gate, _surface, _clock = make_gate(surface=broken_surface)
    assert gate.show_mode_switch("command") is False, "a refused card is False"
    assert FakeTimer.created == [], "a refused card arms no timer"
    assert len([line for line in LOGS if "linux_voice_access.toast:" in line]) == 1, (
        "the miss names itself once"
    )
    gate.show_mic_state(armed=True)
    gate.show_mic_failure()
    assert len([line for line in LOGS if "linux_voice_access.toast:" in line]) == 1, (
        "later misses stay quiet"
    )
    broken_surface.draws = True
    assert gate.show_mode_switch("default") is True, "a later draw succeeds"
    broken_surface.draws = False
    gate.show_mode_switch("command")
    assert len([line for line in LOGS if "linux_voice_access.toast:" in line]) == 2, (
        "a fresh miss streak gets its one line again"
    )
    r = Surface()
    r.raises = True
    g2, _r, _c = make_gate(surface=r)
    assert g2.show_mic_state(armed=True) is False, "a raising surface costs False, not a crash"
    assert any("RuntimeError" in line for line in LOGS), "the raise is named, not the payload"


# --- the real timer, no fake ---------------------------------------------------
def test_a_real_threading_timer_ends_the_hold_without_test_help():
    """With a lane that really waits, the hold watchdog ends the hold by
    itself on the table's own seconds. This is the only place the suite
    waits, capped at 2 s."""
    import threading

    class RealHoldLane(PeriodicScheduler):
        """A scheduler seam whose relative schedules really wait: the
        watchdog's ticks run on a threading.Timer, and the returned
        handle cancels it."""

        @property
        def now(self) -> datetime:
            return datetime.now(UTC)

        def schedule(self, action, state=None):
            action(self, state)
            return BooleanDisposable()

        def schedule_relative(self, duetime, action, state=None):
            hold = threading.Timer(duetime, lambda: action(self, state))
            hold.daemon = True
            hold.start()
            return Disposable(hold.cancel)  # the timer observable disposes it

        def schedule_absolute(self, duetime, action, state=None):
            delay = max(0.0, (duetime - self.now).total_seconds())
            return self.schedule_relative(delay, action, state)

    surface = Surface()
    gate = toast.ModeToast(
        show=surface.show,
        hide=surface.hide,
        log=lambda message: None,
        scheduler=RealHoldLane(),
    )
    assert gate.show_mic_state(armed=True) is True, "the real-timer gate draws"
    deadline = wall.monotonic() + 2.0
    while gate.current is not None and wall.monotonic() < deadline:
        wall.sleep(0.02)
    assert gate.current is None and surface.cleared == 1, (
        "the real timer hides the card when the hold ends"
    )


# --- the real surface: the display pipe, asked for by a bus row ---------------


class _PipeStdin:
    """Records the helper protocol's JSON lines as the pipe writes them."""

    def __init__(self, owner) -> None:
        self.owner = owner

    def write(self, chunk: str) -> None:
        for line in chunk.splitlines():
            if line.strip():
                self.owner.lines.append(json.loads(line))

    def flush(self) -> None:
        pass


class _PipeProc:
    """The overlay child seam. The toast op is one-way, so a recorded stdin
    line is the draw and nothing is read back."""

    def __init__(self) -> None:
        self.lines: list[dict] = []
        self.stdin = _PipeStdin(self)

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def kill(self) -> None:
        pass


def _wired_gate():
    """The daemon's real wiring: the real toast lane, and show/hide through
    the real display pipe over a helper child that stays alive."""
    LOGS.clear()
    proc = _PipeProc()
    helper = OverlayHelper(
        python="py", script="s.py", popener=lambda argv, **kwargs: proc, timeout=2.0
    )
    executors.set_overlay(helper)
    lane = named_lane("test-toast-pipe-lane")
    gate = toast.ModeToast(
        show=lambda card: executors.overlay_draw(events.OverlayOp.SHOW_TOAST, card).accepted,
        hide=lambda: executors.overlay_draw(events.OverlayOp.HIDE_TOAST).accepted,
        log=LOGS.append,
        scheduler=lane,
    )
    return gate, proc, lane


def _toast_cards(proc) -> list:
    return [line["card"] for line in proc.lines if line.get("op") == "toast"]


def _until(predicate, cap_s: float) -> bool:
    deadline = wall.monotonic() + cap_s
    while wall.monotonic() < deadline:
        if predicate():
            return True
        wall.sleep(0.02)
    return predicate()


LISTENING_CARD = {"heading": "Listening", "detail": "Press again to stop", "muted": False}
FAILURE_CARD = {
    "heading": "Microphone unavailable",
    "detail": "check the input device",
    "muted": True,
}


def test_a_bus_row_asks_for_its_card_while_the_pump_parks_on_the_toast_lane():
    """Every bus-driven card is asked for on the pump's thread, and the pump
    parks there until the draw answers: the pipe must reach the helper
    without the pump, or each card answers as a timeout, arms no hold, and
    the painted card stays on screen forever (the mode toast that never
    hides itself)."""
    gate, proc, lane = _wired_gate()
    sub = gate.open_consumer()
    try:
        events.publish(events.ActivationChanged(value="asleep"))
        events.publish(events.ActivationChanged(value="on"))
        assert _until(lambda: gate.current == LISTENING_CARD, 1.5), (
            f"the armed card is the shown card: current={gate.current} logs={LOGS}"
        )
        assert _until(lambda: _toast_cards(proc).count(LISTENING_CARD) == 1, 1.0), (
            f"the card crossed to the helper: {proc.lines}"
        )
        assert not any("did not answer" in line for line in LOGS), (
            f"the draw answered inside the helper's timeout: {LOGS}"
        )
        assert _until(lambda: None in _toast_cards(proc), 3.0), (
            f"the hold ending puts a null card on the wire: {proc.lines}"
        )
        assert gate.current is None, "a cleared card stops being the shown card"
    finally:
        sub.dispose()
        lane.dispose()
        executors.set_overlay(None)


def test_a_mic_failure_published_on_the_bus_draws_its_card():
    """The zero-frames lane publishes the failure kind and the row draws its
    card; the pump dispatching it is parked on the toast lane, so a draw that
    waits for the pump costs the failure card entirely (no card, no hold)."""
    gate, proc, lane = _wired_gate()
    sub = gate.open_consumer()
    try:
        events.publish(events.MicFailure())
        assert _until(lambda: gate.current == FAILURE_CARD, 1.5), (
            f"the failure card is the shown card: current={gate.current} logs={LOGS}"
        )
        assert _toast_cards(proc).count(FAILURE_CARD) == 1, f"one card on the wire: {proc.lines}"
        assert not any("did not answer" in line for line in LOGS), (
            f"the draw answered inside the helper's timeout: {LOGS}"
        )
    finally:
        sub.dispose()
        lane.dispose()
        executors.set_overlay(None)
