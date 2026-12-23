"""toast.py — the mode-state toast lane.

One Breeze card on the overlay surface (`scripts/ModeToast.qml`, drawn by the
helper's `toast` op — `OverlayHelper.show_toast` / `hide_toast`) that names
the daemon's resting state the way the confirmation panel names an arm: the
router mode after a switch, the mic after an arm or a disarm, the daemon
itself once at startup, and a microphone failure while one is live. The
seven state cards carry fixed payloads, so their log lines can never hold
a transcript. The eighth event, the command toast (`show_segment`), shows
one fired command's canonical map phrase — reviewed config text that the
command route already logs, never the utterance that was heard — and the
`command_toasts` flag gates that kind alone, off by default (decision-41).
A delivery the confirmation lane fired on `yes` never reaches the command
toast: the daemon withholds that card because the dialog already named it.

The DAEMON owns the timing: the QML card only fades in on a payload change
and never hides itself. Each event's hold is a timer here, the same seam
shape ConfirmGate uses (`clock` plus `timer_factory(seconds, action)`). A
new event replaces the shown card and restarts the hold — one surface, one
card, newest wins.

The failure card throttles itself: re-shown at most once per
`FAILURE_THROTTLE_S`. The capture lanes log every occurrence (that
rule lives on stderr); the toast is the quiet echo of the last one — a
flapping device cannot blink the screen.

Dead-helper rule: fire-and-forget. A show that cannot draw costs the card,
never the route — the miss logs one fixed-word line until some draw lands
again, and no caller blocks or crashes because a courtesy surface died.
"""

from __future__ import annotations

import contextlib
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

#: The seven state events as fixed payloads and holds — (heading, detail,
#: muted, hold_s). Every string here is a constant: the state cards never
#: carry a word the speaker said. `detail: None` means the card is one
#: line.
#:
#: The three router-mode events mirror daemon.ROUTER_MODES; the mic events
#: are the toggle session's two transitions; `ready` and `failure` are the
#: shapes the daemon
#: resolves at call time (mode name, armed state) or the constants below.
MODE_EVENTS: dict[str, tuple[str, str | None, bool, float]] = {
    "command": ("Command mode", "Voice commands only - dictation is off", False, 2.0),
    "default": ("Default mode", "Voice commands and dictation", False, 2.0),
    "dictation": ("Dictation mode", "Everything you say is typed as text", False, 2.0),
}
MIC_EVENTS: dict[str, tuple[str, str | None, bool, float]] = {
    "armed": ("Listening", "Press again to stop", False, 1.2),
    "disarmed": ("Microphone off", None, True, 1.2),
    # asleep (VS-35): the mic is NOT muted — capture runs and only the
    # wake phrase gets through, so the card must not claim the muted
    # state and must name the way back.
    "asleep": ("Asleep", 'Say "voice access activate" or press the key', False, 1.2),
}

#: The startup card: heading fixed, detail the capitalized current mode
#: (`"Default mode"` on a default start), muted follows the armed state
#: (armed at startup => not muted).
READY_HEADING = "linux-voice-access ready"
READY_HOLD_S = 2.0

#: The microphone-failure card and its re-show floor.
FAILURE_HEADING = "Microphone unavailable"
FAILURE_DETAIL = "check the input device"
FAILURE_MUTED = True
FAILURE_HOLD_S = 3.0
FAILURE_THROTTLE_S = 30.0

#: The command toast (decision-41): the fired command's canonical map
#: phrase as the heading, one line, unmuted, pinned to the top edge of the
#: primary screen. The kind words are the status bus's SegmentShown
#: contract (linux_voice_access.statusbus); only commands paint, a
#: dictation segment never toasts.
COMMAND_HOLD_S = 3.0
COMMAND_PLACEMENT = "top"
SEGMENT_KIND_COMMAND = "command"


def card_payload(
    heading: str, detail: str | None, muted: bool, placement: str | None = None
) -> dict[str, object]:
    """The wire payload for one card. `detail: None` renders a one-line
    card; the shape is the toast op's contract
    (`{"op":"toast","card":{heading,detail,muted[,placement]}}`).
    `placement: "top"` pins the card to the top edge of the primary
    screen (the command card, ModeToast.qml); leaving it off keeps the
    field off the wire, and the QML default centers the card."""
    card: dict[str, object] = {"heading": heading, "detail": detail, "muted": muted}
    if placement is not None:
        card["placement"] = placement
    return card


def _from_event(
    event: tuple[str, str | None, bool, float],
) -> tuple[dict[str, object], float]:
    heading, detail, muted, hold_s = event
    return card_payload(heading, detail, muted), hold_s


class ModeToast:
    """The one shown card, its hold timer, and the failure throttle.

    `show(card)` / `hide()` is the surface (the overlay helper through the
    daemon's `show_toast` / `hide_toast`, a recorder in tests); `clock` and
    `timer_factory` are the ConfirmGate seams — a `threading.Timer` in
    production, a fake the test pokes in tests. One event at a time: a new
    event replaces the card (the QML fades in again on the payload change)
    and restarts the hold; the replaced event's timer answers for nothing
    (the nonce is the guard).

    Every method answers whether the card reached the surface, and none of
    them ever raise: the callers are the route, the reader thread and the
    trigger thread, and a courtesy screen must not cost any of them."""

    def __init__(
        self,
        *,
        show: Callable[[dict[str, object]], bool],
        hide: Callable[[], bool],
        log: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        timer_factory: Callable[[float, Callable[[], None]], Any] = threading.Timer,
        command_toasts: bool = False,
    ) -> None:
        self._show = show
        self._hide = hide
        # [overlay].command_toasts: gates the command card kind and nothing
        # else — the state cards show regardless of it (decision-41).
        self._command_toasts = command_toasts
        if log is None:

            def _stderr_log(msg: str) -> None:
                sys.stderr.write((msg) + "\n")

            log = _stderr_log
        self._log = log
        self._clock = clock
        self._timer_factory = timer_factory
        self._lock = threading.Lock()
        self._mode = "default"  # startup RouterMode value
        self._card: dict[str, object] | None = None  # the shown payload, None = hidden
        self._timer: Any = None
        self._nonce = 0
        self._miss_logged = False
        self._last_failure_shown: float | None = None

    # -- state (probes, tests) ------------------------------------------------
    @property
    def current(self) -> dict[str, object] | None:
        """The shown payload, None when nothing is up."""
        with self._lock:
            return self._card

    def mode_now(self) -> str:
        """The last mode the gate was told about (the ready card's detail)."""
        with self._lock:
            return self._mode

    # -- the events ------------------------------------------------------------
    def show_mode_switch(self, name: str) -> bool:
        """A router-mode switch (the reserved phrases in deliver). Records
        the mode for the startup card's detail even when the surface refused
        the draw — the daemon's mode is the truth either way. An unknown
        name is refused by the caller (deliver names the typo), so a miss
        here is just silence."""
        event = MODE_EVENTS.get(name)
        if event is None:
            return False
        with self._lock:
            self._mode = name
            shown, hold_s = _from_event(event)
            return self._replace_locked(shown, hold_s)

    def show_mic_state(self, *, armed: bool) -> bool:
        """The mic armed (a press opened a session) or disarmed (the next
        press closed it)."""
        shown, hold_s = _from_event(MIC_EVENTS["armed" if armed else "disarmed"])
        with self._lock:
            return self._replace_locked(shown, hold_s)

    def show_mic_asleep(self) -> bool:
        """The routing gate closed while the capture pipeline stays live
        (VS-35): asleep, not off — the card says how to get back."""
        shown, hold_s = _from_event(MIC_EVENTS["asleep"])
        with self._lock:
            return self._replace_locked(shown, hold_s)

    def show_ready(self, *, armed: bool = False) -> bool:
        """The daemon is up: mode resolved, doors wired. `armed` is the
        session state read at call time — a daemon that starts armed must
        not flash the muted mic glyph."""
        with self._lock:
            detail = f"{self._mode.capitalize()} mode"
            shown = card_payload(READY_HEADING, detail, not armed)
            return self._replace_locked(shown, READY_HOLD_S)

    def show_mic_failure(self) -> bool:
        """A microphone failure, shown at most once per FAILURE_THROTTLE_S.
        Call it from the existing failure log lanes only (capture startup
        refused, stream error, zero frames, dead input) — this gate adds no
        detection of its own, only the throttled screen echo."""
        with self._lock:
            now = self._clock()
            if (
                self._last_failure_shown is not None
                and now - self._last_failure_shown < FAILURE_THROTTLE_S
            ):
                return False
            self._last_failure_shown = now
            return self._replace_locked(
                card_payload(FAILURE_HEADING, FAILURE_DETAIL, FAILURE_MUTED), FAILURE_HOLD_S
            )

    def show_segment(self, text: str, kind: str) -> bool:
        """A finished segment (decision-41): a fired command shows its
        canonical map phrase — the `say` text the router matched, never the
        utterance — for COMMAND_HOLD_S pinned to the top of the primary
        screen. A dictation segment never toasts, and with command_toasts
        off (the shipped default) no segment kind draws."""
        if kind != SEGMENT_KIND_COMMAND or not text or not self._command_toasts:
            return False
        shown = card_payload(text, None, False, COMMAND_PLACEMENT)
        with self._lock:
            return self._replace_locked(shown, COMMAND_HOLD_S)

    # -- the surface, one card at a time ---------------------------------------
    def _replace_locked(self, shown: dict[str, object], hold_s: float) -> bool:

        self._stop_timer_locked()
        self._nonce += 1
        try:
            drawn = bool(self._show(shown))
        except Exception as e:
            self._miss_locked(f"the overlay helper raised {e.__class__.__name__} on a toast")
            drawn = False
        if not drawn:
            self._card = None
            self._miss_locked("the overlay helper did not answer a toast")
            return False
        self._miss_logged = False
        self._card = shown
        self._timer = self._start_timer_locked(self._nonce, hold_s)
        return True

    # -- the hold timer ---------------------------------------------------------
    def _start_timer_locked(self, nonce: int, hold_s: float):
        timer = self._timer_factory(hold_s, lambda: self._timed_out(nonce))
        timer.daemon = True
        timer.start()
        return timer

    def _timed_out(self, nonce: int) -> None:

        with self._lock:
            if nonce != self._nonce or self._card is None:
                return
            self._card = None
            self._hide_quietly_locked()

    def _hide_quietly_locked(self) -> None:

        try:
            if not self._hide():
                self._miss_locked("the overlay helper did not answer the card clear")
        except Exception as e:
            self._miss_locked(f"the overlay helper raised {e.__class__.__name__} on the card clear")

    def _miss_locked(self, why: str) -> None:

        if self._miss_logged:
            return
        self._miss_logged = True
        self._log(
            f"linux_voice_access.toast: {why} — card skipped (further misses stay quiet until a draw lands)"
        )

    def _stop_timer_locked(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.cancel()
