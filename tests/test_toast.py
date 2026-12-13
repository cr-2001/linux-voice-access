#!/usr/bin/env python
"""tests/test_toast.py — VS-88: the mode-state toast gate.

The gate is the daemon-side half of the toast: it maps the seven events to
their fixed payloads, owns every hold timer, throttles the failure card,
and treats a dead overlay helper as a cost-the-card event. The surface seam
is a fake overlay client (the recorder shape test_confirm.py's Surface
uses); the timer and the clock are the same seams the confirm lane proves,
so nothing sleeps here.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.toast as toast  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"  {'ok' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILS.append(name)


# --- seams (the test_confirm.py idiom: fake surface, fake timer, fake clock) --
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
def t_mode_payloads():
    """Every mode switch draws its exact card through the fake overlay
    client and arms its 2.0 s hold (the contract's payload table)."""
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
        check(f"mode {name} answers drawn", g.mode(name) is True)
        check(f"mode {name} shows the exact payload", s.shown[-1] == payload)
        timer = FakeTimer.created[-1]
        check(f"mode {name} arms a 2.0 s hold", timer.interval == 2.0
              and timer.started)
    check("an unknown mode name draws nothing",
          g.mode("telepathy") is False and len(s.shown) == 3)


def t_mic_payloads():
    """Arming and disarming the mic show Listening / Microphone off with
    1.2 s holds; only the disarmed card is muted, and it is a one-liner."""
    g, s, _clock = make_gate()
    check("armed answers drawn", g.mic(armed=True) is True)
    check("armed shows Listening",
          s.shown[-1] == {"heading": "Listening",
                          "detail": "Press again to stop", "muted": False})
    check("armed arms a 1.2 s hold",
          FakeTimer.created[-1].interval == 1.2)
    check("disarmed answers drawn", g.mic(armed=False) is True)
    check("disarmed shows Microphone off (null detail, muted)",
          s.shown[-1] == {"heading": "Microphone off", "detail": None,
                          "muted": True})
    check("disarmed arms a 1.2 s hold",
          FakeTimer.created[-1].interval == 1.2)


def t_ready_payload():
    """The startup card: fixed heading, the capitalized current mode as the
    detail, muted follows the armed state, 2.0 s hold. It is the LAST card
    the wiring produces — nothing re-notifies on startup, so nothing
    replaces it."""
    g, s, _clock = make_gate()
    check("ready answers drawn", g.ready(armed=False) is True)
    # Contract polarity: muted FOLLOWS the armed state — an armed startup
    # answers muted:false, the ordinary unarmed startup paints the slash.
    check("ready shows the default-mode card",
          s.shown[-1] == {"heading": "voicectl ready",
                          "detail": "Default mode", "muted": True})
    check("one card only: the mode wiring adds nothing on startup",
          len(s.shown) == 1)
    check("ready arms a 2.0 s hold", FakeTimer.created[-1].interval == 2.0)
    g.mode("dictation")
    g.ready(armed=True)
    check("ready follows the mode and the armed state",
          s.shown[-1] == {"heading": "voicectl ready",
                          "detail": "Dictation mode", "muted": False})
    g.ready(armed=False)
    check("an unarmed start paints the muted glyph",
          s.shown[-1]["muted"] is True)


def t_failure_payload_and_throttle():
    """The mic-failure card is the third payload; it re-arms its own 3.0 s
    hold and then refuses to re-show for FAILURE_THROTTLE_S (30 s)."""
    g, s, clock = make_gate()
    check("failure answers drawn", g.mic_failure() is True)
    check("failure shows Microphone unavailable",
          s.shown[-1] == {"heading": "Microphone unavailable",
                          "detail": "check the input device",
                          "muted": True})
    check("failure arms a 3.0 s hold",
          FakeTimer.created[-1].interval == 3.0)
    check("a second failure inside the throttle draws nothing",
          g.mic_failure() is False)
    clock.advance(29.0)
    check("still throttled at 29 s", g.mic_failure() is False)
    check("the throttle drew no second card", len(s.shown) == 1)
    clock.advance(1.0)
    check("re-shown at 30 s", g.mic_failure() is True)
    check("the re-show is the second card", len(s.shown) == 2)
    clock.advance(31.0)
    check("and the throttle restarted from the re-show",
          g.mic_failure() is True and len(s.shown) == 3)


# --- replacement and the hold -------------------------------------------------
def t_expiry_hides():
    """The hold is the daemon's: when the timer fires, the gate clears the
    card exactly once, and a late fire for nothing is quiet."""
    g, s, _clock = make_gate()
    g.mic(armed=True)
    timer = FakeTimer.created[-1]
    timer.fire()
    check("the hold ending clears the card", s.cleared == 1)
    check("the gate knows the card is gone", g.current is None)
    timer.fire()
    check("a second fire for the same card clears nothing more",
          s.cleared == 1)


def t_replacement_restarts_the_hold():
    """A new event replaces the shown card (no clear in between — the same
    surface repaints) and restarts the hold; the replaced event's timer then
    answers for nothing."""
    g, s, _clock = make_gate()
    g.mode("command")
    first = FakeTimer.created[-1]
    g.mic(armed=True)
    check("the new card replaced the old on the surface",
          len(s.shown) == 2 and s.shown[-1]["heading"] == "Listening")
    check("no clear ran between the two cards", s.cleared == 0)
    check("the replaced hold was cancelled", first.cancelled)
    second = FakeTimer.created[-1]
    check("the new hold is the new event's", second.interval == 1.2
          and second.started)
    first.fire()  # a late fire for the replaced event
    check("the replaced timer does not hide the new card",
          s.cleared == 0 and g.current is not None)
    second.fire()
    check("the live hold ending does clear it", s.cleared == 1)


# --- the dead-helper rule ------------------------------------------------------
def t_dead_helper_is_fire_and_forget():
    """A surface that cannot draw costs the card, not the route: False in,
    no timer, one fixed-word log line for the whole miss streak, and the
    streak restarts only when a draw lands again."""
    s = Surface(draws=False)
    g, _s, _clock = make_gate(surface=s)
    check("a refused card is False", g.mode("command") is False)
    check("a refused card arms no timer", FakeTimer.created == [])
    check("the miss names itself once",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 1)
    g.mic(armed=True)
    g.mic_failure()
    check("later misses stay quiet",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 1)
    s.draws = True
    check("a later draw succeeds", g.mode("default") is True)
    s.draws = False
    g.mode("command")
    check("a fresh miss streak gets its one line again",
          len([line for line in LOGS if "voicectl.toast:" in line]) == 2)
    # A surface that raises on the draw is the same story: False, one line,
    # no exception out of the route.
    r = Surface()
    r.raises = True
    g2, _r, _c = make_gate(surface=r)
    check("a raising surface costs False, not a crash",
          g2.mic(armed=True) is False)
    check("the raise is named, not the payload",
          any("RuntimeError" in line for line in LOGS))


# --- the real timer, no fake ---------------------------------------------------
def t_production_timer_shape():
    """With a real threading.Timer (no fake), a short hold ends by itself —
    the daemon wiring gets the same behaviour the fakes pin. A 0.2 s hold
    stands in for the table's seconds; this is the only place the suite
    waits, and it waits on the real completion, capped at 2 s."""
    import threading
    import time as wall
    s = Surface()
    g = toast.ModeToast(show=s.show, hide=s.hide, log=lambda m: None,
                        timer_factory=lambda secs, action: threading.Timer(
                            0.2, action))
    check("the real-timer gate draws", g.mic(armed=True) is True)
    deadline = wall.monotonic() + 2.0
    while g.current is not None and wall.monotonic() < deadline:
        wall.sleep(0.02)
    check("the real timer hides the card when the hold ends",
          g.current is None and s.cleared == 1)


def test_all():
    """pytest entry point: runs the whole script suite (import-time execution
    would make `pytest -x -q` report "no tests ran" and exit 5)."""
    for _test in (t_mode_payloads, t_mic_payloads, t_ready_payload,
                  t_failure_payload_and_throttle, t_expiry_hides,
                  t_replacement_restarts_the_hold,
                  t_dead_helper_is_fire_and_forget,
                  t_production_timer_shape):
        print(f"--- {_test.__name__}")
        _test()
    if FAILS:
        print(f"\n{len(FAILS)} CHECK(S) FAILED:")
        for name in FAILS:
            print(f"  - {name}")
        raise SystemExit(1)
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    test_all()
