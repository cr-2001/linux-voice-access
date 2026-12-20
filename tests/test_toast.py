#!/usr/bin/env python
"""Mode-state toast gate: payloads, hold timers, failure throttle, dead helper,
command-toast flag.

Run: python tests/test_toast.py (fake surface/timer/clock; nothing sleeps).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import toast


class FakeTimer:
    """The timer seam: no thread, and the test decides when the hold ends."""

    created: ClassVar[list[FakeTimer]] = []

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action
        self.cancelled = False
        self.started = False
        FakeTimer.created.append(self)

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if not self.cancelled:
            self.action()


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
        clock=clock,
        timer_factory=FakeTimer,
        command_toasts=command_toasts,
    )
    return gate, surface, clock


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
        timer = FakeTimer.created[-1]
        assert timer.interval == 2.0 and timer.started, f"mode {name} arms a 2.0 s hold"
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
    assert FakeTimer.created[-1].interval == 1.2, "armed arms a 1.2 s hold"
    assert g.show_mic_state(armed=False) is True, "disarmed answers drawn"
    assert s.shown[-1] == {"heading": "Microphone off", "detail": None, "muted": True}, (
        "disarmed shows Microphone off (null detail, muted)"
    )
    assert FakeTimer.created[-1].interval == 1.2, "disarmed arms a 1.2 s hold"


def test_the_startup_ready_card_shows_the_current_mode_and_mutes_with_the_mic_state():
    """Startup card: fixed heading, capitalized mode as detail, muted follows
    armed state, 2.0 s hold; it is the only card startup draws."""
    g, s, _clock = make_gate()
    assert g.show_ready(armed=False) is True, "ready answers drawn"
    assert s.shown[-1] == {"heading": "linux-voice-access ready", "detail": "Default mode", "muted": True}, (
        "ready shows the default-mode card"
    )
    assert len(s.shown) == 1, "one card only: the mode wiring adds nothing on startup"
    assert FakeTimer.created[-1].interval == 2.0, "ready arms a 2.0 s hold"
    g.show_mode_switch("dictation")
    g.show_ready(armed=True)
    assert s.shown[-1] == {
        "heading": "linux-voice-access ready",
        "detail": "Dictation mode",
        "muted": False,
    }, "ready follows the mode and the armed state"
    g.show_ready(armed=False)
    assert s.shown[-1]["muted"] is True, "an unarmed start paints the muted glyph"


def test_the_mic_failure_card_arms_a_three_second_hold_and_refuses_redraws_for_thirty_seconds():
    """The mic-failure card is the third payload; it re-arms its own 3.0 s
    hold and then refuses to re-show for FAILURE_THROTTLE_S (30 s)."""
    g, s, clock = make_gate()
    assert g.show_mic_failure() is True, "failure answers drawn"
    assert s.shown[-1] == {
        "heading": "Microphone unavailable",
        "detail": "check the input device",
        "muted": True,
    }, "failure shows Microphone unavailable"
    assert FakeTimer.created[-1].interval == 3.0, "failure arms a 3.0 s hold"
    assert g.show_mic_failure() is False, "a second failure inside the throttle draws nothing"
    clock.advance(29.0)
    assert g.show_mic_failure() is False, "still throttled at 29 s"
    assert len(s.shown) == 1, "the throttle drew no second card"
    clock.advance(1.0)
    assert g.show_mic_failure() is True, "re-shown at 30 s"
    assert len(s.shown) == 2, "the re-show is the second card"
    clock.advance(31.0)
    assert g.show_mic_failure() is True and len(s.shown) == 3, (
        "and the throttle restarted from the re-show"
    )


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
    timer = FakeTimer.created[-1]
    assert timer.interval == 3.0 and timer.started, "the command card arms a 3.0 s hold"
    timer.fire()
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
    assert FakeTimer.created[-1].interval == 2.0, "the mode hold is untouched"
    assert g.show_mic_state(armed=True) is True and FakeTimer.created[-1].interval == 1.2, (
        "the mic hold is untouched"
    )
    assert g.show_mic_failure() is True and FakeTimer.created[-1].interval == 3.0, (
        "the failure hold is untouched"
    )
    assert sorted(s.shown[-1]) == ["detail", "heading", "muted"], (
        "state cards keep the placement-free wire shape"
    )


# --- replacement and the hold -------------------------------------------------
def test_the_hold_timer_expiring_clears_the_card_once_and_a_late_fire_clears_nothing():
    """The hold is the daemon's: when the timer fires, the gate clears the
    card exactly once, and a late fire for nothing is quiet."""
    g, s, _clock = make_gate()
    g.show_mic_state(armed=True)
    timer = FakeTimer.created[-1]
    timer.fire()
    assert s.cleared == 1, "the hold ending clears the card"
    assert g.current is None, "the gate knows the card is gone"
    timer.fire()
    assert s.cleared == 1, "a second fire for the same card clears nothing more"


def test_a_new_event_replaces_the_shown_card_and_restarts_the_hold_without_clearing():
    """A new event replaces the shown card (no clear in between) and
    restarts the hold; the replaced event's timer then does nothing."""
    g, s, _clock = make_gate()
    g.show_mode_switch("command")
    first = FakeTimer.created[-1]
    g.show_mic_state(armed=True)
    assert len(s.shown) == 2 and s.shown[-1]["heading"] == "Listening", (
        "the new card replaced the old on the surface"
    )
    assert s.cleared == 0, "no clear ran between the two cards"
    assert first.cancelled, "the replaced hold was cancelled"
    second = FakeTimer.created[-1]
    assert second.interval == 1.2 and second.started, "the new hold is the new event's"
    first.fire()
    assert s.cleared == 0 and g.current is not None, "the replaced timer does not hide the new card"
    second.fire()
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
    assert len([line for line in LOGS if "linux_voice_access.toast:" in line]) == 1, "later misses stay quiet"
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
    """With a real threading.Timer the hold ends by itself; a 0.2 s hold
    stands in for the table's seconds. This is the only place the suite
    waits, capped at 2 s."""
    import threading
    import time as wall

    surface = Surface()
    gate = toast.ModeToast(
        show=surface.show,
        hide=surface.hide,
        log=lambda message: None,
        timer_factory=lambda seconds, action: threading.Timer(0.2, action),
    )
    assert gate.show_mic_state(armed=True) is True, "the real-timer gate draws"
    deadline = wall.monotonic() + 2.0
    while gate.current is not None and wall.monotonic() < deadline:
        wall.sleep(0.02)
    assert gate.current is None and surface.cleared == 1, "the real timer hides the card when the hold ends"
