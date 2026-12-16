#!/usr/bin/env python
"""Mode-state toast gate: payloads, hold timers, failure throttle, dead helper.

Run: python tests/test_toast.py (fake surface/timer/clock; nothing sleeps).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.toast as toast  # noqa: E402

from _support import check, summary  # noqa: E402


class FakeTimer:
    """The timer seam: no thread, and the test decides when the hold ends."""

    created: list["FakeTimer"] = []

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


def make_gate(*, surface: Surface | None = None, clock: Clock | None = None):
    """One gate on the seams above; (gate, surface, clock)."""
    FakeTimer.created = []
    LOGS.clear()
    surface = surface or Surface()
    clock = clock or Clock()
    g = toast.ModeToast(show=surface.show, hide=surface.hide,
                        log=LOGS.append, clock=clock, timer_factory=FakeTimer)
    return g, surface, clock


# --- the seven payloads -------------------------------------------------------
def test_every_mode_switch_shows_its_exact_card_and_arms_a_two_second_hold():
    """Every mode switch draws its exact card and arms its 2.0 s hold."""
    g, s, _clock = make_gate()
    cases = [
        ("command", {"heading": "Command mode",
                     "detail": "Voice commands only - dictation is off",
                     "muted": False}),
        ("default", {"heading": "Default mode",
                     "detail": "Voice commands and dictation",
                     "muted": False}),
        ("dictation", {"heading": "Dictation mode",
                       "detail": "Everything you say is typed as text",
                       "muted": False}),
    ]
    for name, payload in cases:
        check(f"mode {name} answers drawn", g.show_mode_switch(name) is True)
        check(f"mode {name} shows the exact payload", s.shown[-1] == payload)
        timer = FakeTimer.created[-1]
        check(f"mode {name} arms a 2.0 s hold", timer.interval == 2.0
              and timer.started)
    check("an unknown mode name draws nothing",
          g.show_mode_switch("telepathy") is False and len(s.shown) == 3)


def test_arming_the_mic_shows_listening_and_disarming_shows_microphone_off():
    """Arming and disarming the mic show Listening / Microphone off with
    1.2 s holds; only the disarmed card is muted, and it is a one-liner."""
    g, s, _clock = make_gate()
    check("armed answers drawn", g.show_mic_state(armed=True) is True)
    check("armed shows Listening",
          s.shown[-1] == {"heading": "Listening",
                          "detail": "Press again to stop", "muted": False})
    check("armed arms a 1.2 s hold",
          FakeTimer.created[-1].interval == 1.2)
    check("disarmed answers drawn", g.show_mic_state(armed=False) is True)
    check("disarmed shows Microphone off (null detail, muted)",
          s.shown[-1] == {"heading": "Microphone off", "detail": None,
                          "muted": True})
    check("disarmed arms a 1.2 s hold",
          FakeTimer.created[-1].interval == 1.2)


def test_the_startup_ready_card_shows_the_current_mode_and_mutes_with_the_mic_state():
    """Startup card: fixed heading, capitalized mode as detail, muted follows
    armed state, 2.0 s hold; it is the only card startup draws."""
    g, s, _clock = make_gate()
    check("ready answers drawn", g.show_ready(armed=False) is True)
    check("ready shows the default-mode card",
          s.shown[-1] == {"heading": "voicectl ready",
                          "detail": "Default mode", "muted": True})
    check("one card only: the mode wiring adds nothing on startup",
          len(s.shown) == 1)
    check("ready arms a 2.0 s hold", FakeTimer.created[-1].interval == 2.0)
    g.show_mode_switch("dictation")
    g.show_ready(armed=True)
    check("ready follows the mode and the armed state",
          s.shown[-1] == {"heading": "voicectl ready",
                          "detail": "Dictation mode", "muted": False})
    g.show_ready(armed=False)
    check("an unarmed start paints the muted glyph",
          s.shown[-1]["muted"] is True)


def test_the_mic_failure_card_arms_a_three_second_hold_and_refuses_redraws_for_thirty_seconds():
    """The mic-failure card is the third payload; it re-arms its own 3.0 s
    hold and then refuses to re-show for FAILURE_THROTTLE_S (30 s)."""
    g, s, clock = make_gate()
    check("failure answers drawn", g.show_mic_failure() is True)
    check("failure shows Microphone unavailable",
          s.shown[-1] == {"heading": "Microphone unavailable",
                          "detail": "check the input device",
                          "muted": True})
    check("failure arms a 3.0 s hold",
          FakeTimer.created[-1].interval == 3.0)
    check("a second failure inside the throttle draws nothing",
          g.show_mic_failure() is False)
    clock.advance(29.0)
    check("still throttled at 29 s", g.show_mic_failure() is False)
    check("the throttle drew no second card", len(s.shown) == 1)
    clock.advance(1.0)
    check("re-shown at 30 s", g.show_mic_failure() is True)
    check("the re-show is the second card", len(s.shown) == 2)
    clock.advance(31.0)
    check("and the throttle restarted from the re-show",
          g.show_mic_failure() is True and len(s.shown) == 3)


# --- replacement and the hold -------------------------------------------------
def test_the_hold_timer_expiring_clears_the_card_once_and_a_late_fire_clears_nothing():
    """The hold is the daemon's: when the timer fires, the gate clears the
    card exactly once, and a late fire for nothing is quiet."""
    g, s, _clock = make_gate()
    g.show_mic_state(armed=True)
    timer = FakeTimer.created[-1]
    timer.fire()
    check("the hold ending clears the card", s.cleared == 1)
    check("the gate knows the card is gone", g.current is None)
    timer.fire()
    check("a second fire for the same card clears nothing more",
          s.cleared == 1)


def test_a_new_event_replaces_the_shown_card_and_restarts_the_hold_without_clearing():
    """A new event replaces the shown card (no clear in between) and
    restarts the hold; the replaced event's timer then does nothing."""
    g, s, _clock = make_gate()
    g.show_mode_switch("command")
    first = FakeTimer.created[-1]
    g.show_mic_state(armed=True)
    check("the new card replaced the old on the surface",
          len(s.shown) == 2 and s.shown[-1]["heading"] == "Listening")
    check("no clear ran between the two cards", s.cleared == 0)
    check("the replaced hold was cancelled", first.cancelled)
    second = FakeTimer.created[-1]
    check("the new hold is the new event's", second.interval == 1.2
          and second.started)
    first.fire()
    check("the replaced timer does not hide the new card",
          s.cleared == 0 and g.current is not None)
    second.fire()
    check("the live hold ending does clear it", s.cleared == 1)


# --- the dead-helper rule ------------------------------------------------------
def test_a_surface_that_cannot_draw_returns_false_without_a_timer_and_logs_one_line_per_miss_streak():
    """A surface that cannot draw costs the card, not the route: False in,
    no timer, one fixed-word log line for the whole miss streak."""
    s = Surface(draws=False)
    g, _s, _clock = make_gate(surface=s)
    check("a refused card is False", g.show_mode_switch("command") is False)
    check("a refused card arms no timer", FakeTimer.created == [])
    check("the miss names itself once",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 1)
    g.show_mic_state(armed=True)
    g.show_mic_failure()
    check("later misses stay quiet",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 1)
    s.draws = True
    check("a later draw succeeds", g.show_mode_switch("default") is True)
    s.draws = False
    g.show_mode_switch("command")
    check("a fresh miss streak gets its one line again",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 2)
    r = Surface()
    r.raises = True
    g2, _r, _c = make_gate(surface=r)
    check("a raising surface costs False, not a crash",
          g2.show_mic_state(armed=True) is False)
    check("the raise is named, not the payload",
          any("RuntimeError" in line for line in LOGS))


# --- the real timer, no fake ---------------------------------------------------
def test_a_real_threading_timer_ends_the_hold_without_test_help():
    """With a real threading.Timer the hold ends by itself; a 0.2 s hold
    stands in for the table's seconds. This is the only place the suite
    waits, capped at 2 s."""
    import threading
    import time as wall
    s = Surface()
    g = toast.ModeToast(show=s.show, hide=s.hide, log=lambda m: None,
                        timer_factory=lambda secs, action: threading.Timer(
                            0.2, action))
    check("the real-timer gate draws", g.show_mic_state(armed=True) is True)
    deadline = wall.monotonic() + 2.0
    while g.current is not None and wall.monotonic() < deadline:
        wall.sleep(0.02)
    check("the real timer hides the card when the hold ends",
          g.current is None and s.cleared == 1)


def test_the_full_toast_suite_passes_when_run_under_pytest():
    """pytest entry point: runs the whole script suite (import-time execution
    would make `pytest -x -q` report "no tests ran" and exit 5)."""
    for _test in (test_every_mode_switch_shows_its_exact_card_and_arms_a_two_second_hold,
                  test_arming_the_mic_shows_listening_and_disarming_shows_microphone_off,
                  test_the_startup_ready_card_shows_the_current_mode_and_mutes_with_the_mic_state,
                  test_the_mic_failure_card_arms_a_three_second_hold_and_refuses_redraws_for_thirty_seconds,
                  test_the_hold_timer_expiring_clears_the_card_once_and_a_late_fire_clears_nothing,
                  test_a_new_event_replaces_the_shown_card_and_restarts_the_hold_without_clearing,
                  test_a_surface_that_cannot_draw_returns_false_without_a_timer_and_logs_one_line_per_miss_streak,
                  test_a_real_threading_timer_ends_the_hold_without_test_help):
        print(f"--- {_test.__name__}")
        _test()
    summary()


if __name__ == "__main__":
    test_the_full_toast_suite_passes_when_run_under_pytest()
