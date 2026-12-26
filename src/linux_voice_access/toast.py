from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable

import reactivex as rx
from reactivex import operators as op
from reactivex.abc import DisposableBase
from reactivex.disposable import CompositeDisposable
from reactivex.scheduler import EventLoopScheduler

from . import events
from .lane import call_lane, named_lane

LANE_REPLY_TIMEOUT_S = 10.0

MODE_EVENTS: dict[str, tuple[str, str | None, bool, float]] = {
    "command": ("Command mode", "Voice commands only - dictation is off", False, 2.0),
    "default": ("Default mode", "Voice commands and dictation", False, 2.0),
    "dictation": ("Dictation mode", "Everything you say is typed as text", False, 2.0),
}
MIC_EVENTS: dict[str, tuple[str, str | None, bool, float]] = {
    "armed": ("Listening", "Press again to stop", False, 1.2),
    "disarmed": ("Microphone off", None, True, 1.2),
    "asleep": ("Asleep", 'Say "voice access activate" or press the key', False, 1.2),
}

READY_HEADING = "linux-voice-access ready"
READY_HOLD_S = 2.0

FAILURE_HEADING = "Microphone unavailable"
FAILURE_DETAIL = "check the input device"
FAILURE_MUTED = True
FAILURE_HOLD_S = 3.0
FAILURE_THROTTLE_S = 30.0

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
    def __init__(
        self,
        *,
        show: Callable[[dict[str, object]], bool],
        hide: Callable[[], bool],
        log: Callable[[str], None] | None = None,
        command_toasts: bool = False,
        scheduler: EventLoopScheduler | None = None,
    ) -> None:
        self._show = show
        self._hide = hide
        # [overlay].command_toasts: gates the command card kind and nothing
        # else — the state cards show regardless of it.
        self._command_toasts = command_toasts
        if log is None:

            def _stderr_log(msg: str) -> None:
                sys.stderr.write((msg) + "\n")

            log = _stderr_log
        self._log = log
        self._lane = scheduler if scheduler is not None else named_lane("linux-voice-access-toast")
        self._mode = events.router_mode_changed.value.mode
        self._card: dict[str, object] | None = None  # the shown payload, None = hidden
        self._timer: DisposableBase | None = None
        self._nonce = 0
        self._miss_logged = False

    # -- the lane hop -----------------------------------------------------------
    def _on_lane(self, action: Callable[[], bool]) -> bool:
        """Run one card transition on the lane and wait for its answer —
        the reply-slot pattern (an Event and a result box, not a lock). A
        stuck lane costs the card: the dead-helper rule says no caller may
        hang on a courtesy surface, so a timeout answers False."""
        try:
            return call_lane(self._lane, action, LANE_REPLY_TIMEOUT_S)
        except TimeoutError:
            return False

    # -- state (probes, tests) ------------------------------------------------
    @property
    def current(self) -> dict[str, object] | None:
        """The shown payload, None when nothing is up. A single-slot read
        of the lane's latest store; show calls answer after their lane
        step, so a caller that just showed a card sees it."""
        return self._card

    # -- the events ------------------------------------------------------------
    def open_consumer(self) -> DisposableBase:
        """Wire the cards to the bus: the mic card follows the routing
        transitions (a press armed delivery, the sleep phrase closed the
        gate, a disarm ended the session), the microphone-failure kind draws
        its throttled card, a router-mode switch and an unconfirmed segment
        draw theirs. Every row ends with the stop request. None of them hops
        lanes: a show call answers after the gate's own bounded lane step, so
        a surface that cannot draw costs the card and never the stream."""

        def mic_card(value: str) -> None:
            if value == "on":
                self.show_mic_state(armed=True)
            elif value == "asleep":
                self.show_mic_asleep()
            elif value == "off":
                self.show_mic_state(armed=False)

        def mic_failure_card(_event: events.MicFailure) -> None:
            self.show_mic_failure()

        def mode_card(event: events.RouterModeChanged) -> None:
            self.show_mode_switch(event.mode)

        def segment_card(event: events.SegmentShown) -> None:
            self.show_segment(event.text, event.kind)

        return CompositeDisposable(
            events.activation_transitions.pipe(
                op.map(lambda edge: edge[1].value),
                op.take_until(events.stopping),
            ).subscribe(on_next=mic_card),
            events.mic_failure.pipe(
                # The failure-card rate limit: throttle_first emits the first
                # kind of each FAILURE_THROTTLE_S window and drops the rest,
                # the window restarting at each draw. The gate holds no
                # failure state; the operator does.
                op.throttle_first(FAILURE_THROTTLE_S, scheduler=self._lane),
                op.take_until(events.stopping),
            ).subscribe(on_next=mic_failure_card),
            events.router_mode_switches.pipe(op.take_until(events.stopping)).subscribe(
                on_next=mode_card
            ),
            events.segment_shown.pipe(
                op.filter(lambda event: not event.confirmed),
                op.take_until(events.stopping),
            ).subscribe(on_next=segment_card),
        )

    def show_mode_switch(self, name: str) -> bool:
        """A router-mode switch (the reserved phrases in deliver). Records
        the mode for the startup card's detail even when the surface refused
        the draw — the daemon's mode is the truth either way. An unknown
        name is refused by the caller (deliver names the typo), so a miss
        here is just silence."""
        event = MODE_EVENTS.get(name)
        if event is None:
            return False
        return self._on_lane(lambda: self._switch_mode(name, event))

    def _switch_mode(self, name: str, event: tuple[str, str | None, bool, float]) -> bool:
        self._mode = name
        shown, hold_s = _from_event(event)
        return self._replace(shown, hold_s)

    def show_mic_state(self, *, armed: bool) -> bool:
        """The mic armed (a press opened a session) or disarmed (the next
        press closed it)."""
        shown, hold_s = _from_event(MIC_EVENTS["armed" if armed else "disarmed"])
        return self._on_lane(lambda: self._replace(shown, hold_s))

    def show_mic_asleep(self) -> bool:
        """The routing gate closed while the capture pipeline stays live:
        asleep, not off — the card says how to get back."""
        shown, hold_s = _from_event(MIC_EVENTS["asleep"])
        return self._on_lane(lambda: self._replace(shown, hold_s))

    def show_ready(self, *, armed: bool = False) -> bool:
        """The daemon is up: mode resolved, doors wired. `armed` is the
        session state read at call time — a daemon that starts armed must
        not flash the muted mic glyph."""

        def _ready() -> bool:
            detail = f"{self._mode.capitalize()} mode"
            shown = card_payload(READY_HEADING, detail, not armed)
            return self._replace(shown, READY_HOLD_S)

        return self._on_lane(_ready)

    def show_mic_failure(self) -> bool:
        """A microphone failure card, drawn now. The at-most-one-card-per-
        FAILURE_THROTTLE_S rule lives on the bus row in open_consumer
        (op.throttle_first, window restarting at each draw), not in gate
        state: the failure kinds on the bus are the only feed, and a second
        failure inside the window never reaches this method."""
        return self._on_lane(
            lambda: self._replace(
                card_payload(FAILURE_HEADING, FAILURE_DETAIL, FAILURE_MUTED), FAILURE_HOLD_S
            )
        )

    def show_segment(self, text: str, kind: str) -> bool:
        """A finished segment: a fired command shows its
        canonical map phrase — the `say` text the router matched, never the
        utterance — for COMMAND_HOLD_S pinned to the top of the primary
        screen. A dictation segment never toasts, and with command_toasts
        off (the shipped default) no segment kind draws."""
        if kind != SEGMENT_KIND_COMMAND or not text or not self._command_toasts:
            return False
        shown = card_payload(text, None, False, COMMAND_PLACEMENT)
        return self._on_lane(lambda: self._replace(shown, COMMAND_HOLD_S))

    # -- the surface, one card at a time (lane thread) -------------------------
    def _replace(self, shown: dict[str, object], hold_s: float) -> bool:

        self._stop_timer()
        self._nonce += 1
        try:
            drawn = bool(self._show(shown))
        except Exception as e:
            self._miss(f"the overlay helper raised {e.__class__.__name__} on a toast")
            drawn = False
        if not drawn:
            self._card = None
            self._miss("the overlay helper did not answer a toast")
            return False
        self._miss_logged = False
        self._card = shown
        self._timer = self._start_timer(self._nonce, hold_s)
        return True

    # -- the hold timer (lane thread) --------------------------------------------
    def _start_timer(self, nonce: int, hold_s: float) -> DisposableBase:
        # One observable timeout per shown card: the timer answers once on
        # the lane and completes; the next card's _replace disposes the
        # previous card's subscription, so a replaced hold has no source
        # left to fire.
        return rx.timer(hold_s, scheduler=self._lane).subscribe(
            lambda _tick, card_nonce=nonce: self._timed_out(card_nonce)
        )

    def _timed_out(self, nonce: int) -> None:
        # The hold timer's callback: on the lane in production (a lane
        # timer), on the firing thread in tests. The nonce is the guard —
        # a replaced card's timer answers for nothing.
        if nonce != self._nonce or self._card is None:
            return
        self._card = None
        self._hide_quietly()

    def _hide_quietly(self) -> None:

        try:
            if not self._hide():
                self._miss("the overlay helper did not answer the card clear")
        except Exception as e:
            self._miss(f"the overlay helper raised {e.__class__.__name__} on the card clear")

    def _miss(self, why: str) -> None:

        if self._miss_logged:
            return
        self._miss_logged = True
        self._log(
            f"linux_voice_access.toast: {why} — card skipped (further misses stay quiet until a draw lands)"
        )

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.dispose()
