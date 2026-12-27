import contextlib
import sys
import threading
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, ClassVar, TypeVar, override

from reactivex import Observable
from reactivex import operators as op
from reactivex.scheduler import EventLoopScheduler
from reactivex.subject import BehaviorSubject, Subject

_Value = TypeVar("_Value")


class LockAction(StrEnum):
    REFUSE = "refuse"
    BLOCKED = "blocked"


class ConfirmOutcome(StrEnum):
    ARMED = "ARMED"
    FIRED = "FIRED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    CLEARED = "CLEARED"
    EXPIRED = "EXPIRED"
    NOT_ARMED = "NOT_ARMED"


class ConfirmKind(StrEnum):
    CLICK = "click"
    COMMAND = "command"
    PASTE = "paste"


class DeliveryRoute(StrEnum):
    COMMAND = "command"
    PASTE = "paste"
    PASTE_REFUSED = "paste_refused"
    ASLEEP_REFUSED = "asleep_refused"
    ROUTER_MODE = "router_mode"
    ROUTER_OFF = "router_off"
    COMMAND_DECLINED = "command_declined"
    HOTWORD = "hotword"
    FOCUS_PICK_CANCELLED = "focus_pick_cancelled"
    FOCUS_PICK_IGNORED = "focus_pick_ignored"
    GRID_CANCELLED = "grid_cancelled"
    GRID_IGNORED = "grid_ignored"
    DICTATE_REFUSED = "dictate_refused"
    TYPE = "type"
    TYPE_TRIMMED = "type_trimmed"


class IntentAction(StrEnum):
    WAKE = "wake"
    RELEASE = "release"


class OverlayOp(StrEnum):
    """One request to the overlay helper: a surface up, a surface down.
    The values are daemon vocabulary, not wire names — the pipe maps each
    one to the helper protocol line the compositor speaks."""

    SHOW_CHIPS = "show_chips"
    HIDE_CHIPS = "hide_chips"
    SHOW_CONFIRM = "show_confirm"
    HIDE_CONFIRM = "hide_confirm"
    SHOW_TOAST = "show_toast"
    HIDE_TOAST = "hide_toast"
    SHOW_PICK = "show_pick"
    HIDE_PICK = "hide_pick"
    SHOW_GRID = "show_grid"
    HIDE_GRID = "hide_grid"


@dataclass(frozen=True)
class DomainEvent:
    """The bus's payload contract: every kind is an immutable value."""


@dataclass(frozen=True)
class _Segment(DomainEvent):
    sid: str | None = None
    g: str | int | None = None


@dataclass(frozen=True)
class SessionOpen(DomainEvent):
    sid: str = ""
    mode: str = ""
    live: bool = False
    cfg: dict[str, Any] | None = None


@dataclass(frozen=True)
class VadOnset(_Segment):
    sample: int = 0


@dataclass(frozen=True)
class VadOffset(_Segment):
    sample: int = 0
    emitted: bool = False
    why: str = ""


@dataclass(frozen=True)
class SegmentEmit(_Segment):
    start_sample: int = 0
    end_sample: int = 0
    pad_applied: int = 0
    file: str = ""


@dataclass(frozen=True)
class RecorderEof(DomainEvent):
    sid: str | None = None
    frames: int = 0
    zero_frames: bool = False


@dataclass(frozen=True)
class DeadInput(DomainEvent):
    sid: str | None = None
    frames: int = 0
    samples: int = 0
    peak: int = 0
    duration_s: float = 0.0
    device: str | None = None


@dataclass(frozen=True)
class Transcribe(_Segment):
    ms: int = 0
    chars: int = 0
    text: str = ""


@dataclass(frozen=True)
class Deliver(_Segment):
    route: DeliveryRoute | None = None
    cmd: str | None = None
    action: str | None = None
    target: str | None = None
    app: str | None = None
    error: str | None = None
    overview: Any = None
    reason: str | None = None
    arg: str | None = None
    count: int | None = None  # dispatches one fired command ran (VS-87);
    #                               unset (None) for the single dispatch
    paste_text: str | None = None


@dataclass(frozen=True)
class AtspiTrace(_Segment):
    # Wire contract (pinned by the a8 scenario): the trace trio is always
    # present on the line, as an explicit null when unset — the scenario
    # reads the trio's presence to tell a bus-build trace from the old
    # per-command shape.
    _line_required: ClassVar[tuple[str, ...]] = ("selection_count", "key", "open_note")

    app: str | None = None
    query: str | None = None
    verdict: str | None = None
    nodes: int | None = None
    walked: int | None = None
    ms: int | None = None
    truncated: bool | None = None
    file: str | None = None
    detail: str | None = None
    selection_count: int | None = None
    key: str | None = None
    open_note: str | None = None


@dataclass(frozen=True)
class Confirm(_Segment):
    outcome: ConfirmOutcome | None = None
    kind: ConfirmKind | None = None
    label: str | None = None
    app: str | None = None
    chars: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class Locked(_Segment):
    action: LockAction | None = None
    reason: str | None = None
    route: str | None = None
    poll: bool | None = None
    wm_class: str | None = None


@dataclass(frozen=True)
class GateDecision(DomainEvent):
    poll: bool | None = None
    wm_class: str | None = None
    allowed: bool = False
    reason: str = ""


@dataclass(frozen=True)
class WorkerDied(DomainEvent):
    sid: str | None = None
    error: str = ""


@dataclass(frozen=True)
class RescueBurst(DomainEvent):
    sid: str | None = None
    start_sample: int = 0
    stop_sample: int = 0
    held_s: float = 0.0
    released_by: str = ""


@dataclass(frozen=True)
class RescueSuppress(DomainEvent):
    sid: str | None = None
    burst_start: int = 0
    burst_end: int = 0
    reason: str = ""


@dataclass(frozen=True)
class SegmentSkip(_Segment):
    reason: str = ""
    start_sample: int = 0
    end_sample: int = 0


@dataclass(frozen=True)
class RescueDecode(_Segment):
    fired: bool = False
    reason: str = ""
    phrase: str | None = None


@dataclass(frozen=True)
class KWinRestarted(DomainEvent):
    pass


@dataclass(frozen=True)
class IdentityChanged(DomainEvent):
    value: str = ""


@dataclass(frozen=True)
class ActivationChanged(DomainEvent):
    value: str = "off"


@dataclass(frozen=True)
class ScreenLocked(DomainEvent):
    value: bool = False


@dataclass(frozen=True)
class MicArmStateChanged(DomainEvent):
    state: str = "idle"


@dataclass(frozen=True)
class RouterModeChanged(DomainEvent):
    mode: str = "default"


#: The router modes, switchable by saying their names from any mode. The
#: single list: the daemon validates switches against it and the tray
#: builds its Mode submenu from it.
ROUTER_MODES = ("command", "default", "dictation")


@dataclass(frozen=True)
class ActivationIntent(DomainEvent):
    intent: IntentAction
    reply: Any = None


@dataclass(frozen=True)
class SegmentShown(DomainEvent):
    text: str = ""
    kind: str = ""
    confirmed: bool = False


@dataclass(frozen=True)
class MicFailure(DomainEvent):
    pass


@dataclass(frozen=True)
class StopRequested(DomainEvent):
    value: bool = False


@dataclass(frozen=True)
class DisplayOp(DomainEvent):
    """One request to the overlay surface: what to paint and the payload to
    paint it with (`chips()` list, card/panel dict, None to take a surface
    down). `request` ties this op to its DrawResult — every caller that
    needs an answer waits for its own request, never for whoever answered
    last."""

    request: int = 0
    kind: OverlayOp = OverlayOp.SHOW_CHIPS
    payload: dict[str, object] | list[dict[str, object]] | None = None


@dataclass(frozen=True)
class DrawResult(DomainEvent):
    """The paint's answer for one DisplayOp: whether the surface is now
    what the op asked for, and why not when it is not. The pipe over the
    helper's stdin answers here instead of on each caller's stack."""

    request: int = 0
    kind: OverlayOp = OverlayOp.SHOW_CHIPS
    accepted: bool = False
    error: str = ""


class _GuardedSubject(Subject[_Value]):
    """A Subject whose delivery isolates its subscribers: one observer
    raising answers for itself only (reactivex Subject.on_next aborts the
    fan-out at the first raising observer, which starves every observer
    subscribed after it). The error is reported, delivery continues, and
    the kind stays open for everyone else."""

    @override
    def _on_next_core(self, value: _Value) -> None:
        with self.lock:
            observers = self.observers.copy()
        for observer in observers:
            try:
                observer.on_next(value)
            except Exception as error:  # one subscriber's bug never closes a kind
                _report(f"{type(value).__name__} delivery to one subscriber failed ({error!r})")


class _GuardedBehaviorSubject(BehaviorSubject[_Value]):
    """The same per-subscriber isolation on the state streams: the value
    lands in the subject first (the replay is the state, whatever one
    subscriber does with it), then the guarded fan-out runs."""

    @override
    def _on_next_core(self, value: _Value) -> None:
        with self.lock:
            observers = self.observers.copy()
            self.value = value
        for observer in observers:
            try:
                observer.on_next(value)
            except Exception as error:
                _report(f"{type(value).__name__} delivery to one subscriber failed ({error!r})")


_SUBJECTS: dict[type, Subject[Any]] = {}

session_open: Subject[SessionOpen] = _GuardedSubject()
vad_onset: Observable[VadOnset] = _GuardedSubject()
vad_offset: Observable[VadOffset] = _GuardedSubject()
segment_emit: Observable[SegmentEmit] = _GuardedSubject()
recorder_eof: Observable[RecorderEof] = _GuardedSubject()
dead_input: Observable[DeadInput] = _GuardedSubject()
transcribe: Observable[Transcribe] = _GuardedSubject()
deliver: Observable[Deliver] = _GuardedSubject()
atspi_trace: Observable[AtspiTrace] = _GuardedSubject()
confirm: Observable[Confirm] = _GuardedSubject()
locked: Observable[Locked] = _GuardedSubject()
gate_decision: Observable[GateDecision] = _GuardedSubject()
worker_died: Observable[WorkerDied] = _GuardedSubject()
rescue_burst: Observable[RescueBurst] = _GuardedSubject()
rescue_suppress: Observable[RescueSuppress] = _GuardedSubject()
segment_skip: Observable[SegmentSkip] = _GuardedSubject()
rescue_decode: Observable[RescueDecode] = _GuardedSubject()
activation_intent: Observable[ActivationIntent] = _GuardedSubject()
segment_shown: Observable[SegmentShown] = _GuardedSubject()
mic_failure: Observable[MicFailure] = _GuardedSubject()
# Window-identity pushes from the KWin script (identity.push_identity) and
# KWin restart notices (identity.Service). Both are arrivals, not state: the
# keep-last caches live in identity.py and answer synchronous reads, so
# joining late replays nothing and a subscriber that wants edges composes
# distinct_until_changed / filter itself.
identity_changed: Subject[IdentityChanged] = _GuardedSubject()
kwin_restarted: Subject[KWinRestarted] = _GuardedSubject()
activation_changed: BehaviorSubject[ActivationChanged] = _GuardedBehaviorSubject(
    ActivationChanged()
)
screen_locked: BehaviorSubject[ScreenLocked] = _GuardedBehaviorSubject(ScreenLocked())
mic_arm_state_changed: BehaviorSubject[MicArmStateChanged] = _GuardedBehaviorSubject(
    MicArmStateChanged()
)
router_mode_changed: BehaviorSubject[RouterModeChanged] = _GuardedBehaviorSubject(
    RouterModeChanged()
)
stop_requested: BehaviorSubject[StopRequested] = _GuardedBehaviorSubject(StopRequested())
# The overlay display pipe: every call site that wants a surface published
# a DisplayOp here, one subscriber feeds the helper's stdin in publish
# order, and the paint's answer returns on draw_result keyed by the same
# request id. draw_result is delivered synchronously on the pipe's own
# thread (never the pump), so a lane waiting for its draw can answer even
# while the pump is parked waiting on that lane.
display_op: Subject[DisplayOp] = _GuardedSubject()
draw_result: Subject[DrawResult] = _GuardedSubject()

_SUBJECTS.update(
    {
        SessionOpen: session_open,
        VadOnset: vad_onset,
        VadOffset: vad_offset,
        SegmentEmit: segment_emit,
        RecorderEof: recorder_eof,
        DeadInput: dead_input,
        Transcribe: transcribe,
        Deliver: deliver,
        AtspiTrace: atspi_trace,
        Confirm: confirm,
        Locked: locked,
        GateDecision: gate_decision,
        WorkerDied: worker_died,
        RescueBurst: rescue_burst,
        RescueSuppress: rescue_suppress,
        SegmentSkip: segment_skip,
        RescueDecode: rescue_decode,
        ActivationChanged: activation_changed,
        ScreenLocked: screen_locked,
        MicArmStateChanged: mic_arm_state_changed,
        RouterModeChanged: router_mode_changed,
        ActivationIntent: activation_intent,
        SegmentShown: segment_shown,
        MicFailure: mic_failure,
        IdentityChanged: identity_changed,
        KWinRestarted: kwin_restarted,
        StopRequested: stop_requested,
        DisplayOp: display_op,
        DrawResult: draw_result,
    }
)

# The compositions the surfaces subscribe to. Each is one answer to a
# question two surfaces would otherwise answer differently, and each is a
# derivation over the kinds above: it holds nothing a subscriber cannot
# compute from what it just received.

# The stop request as an edge. The behavior subject replays its initial
# False, which is the resting state and not a request: filtering to the True
# value lets a subscription made before the stop survive the replay, and a
# subscription made after it join at True and end at once.
stopping: Observable[StopRequested] = stop_requested.pipe(op.filter(lambda event: event.value))

# A routing transition, as the (was, now) pair its consumers act on.
# distinct_until_changed drops a door re-claiming the state it already has
# (a no-op press while listening, a double disarm), so the pairs that remain
# are the moves the lane actually made.
activation_transitions: Observable[tuple[ActivationChanged, ActivationChanged]] = (
    activation_changed.pipe(op.distinct_until_changed(), op.pairwise())
)

# The mode a running daemon switched to, never the mode it started in: a
# surface joining after startup must not paint a card or emit a signal for a
# switch nobody made.
router_mode_switches: Observable[RouterModeChanged] = router_mode_changed.pipe(op.skip(1))


def _displayed_state(pair: tuple[MicArmStateChanged, ActivationChanged]) -> str:
    state, act = pair
    if act.value == "asleep" and state.state in ("rec", "think"):
        return "asleep"
    return state.state


# The capture state as the surfaces show it: while the routing gate is
# closed, the red/blue delivery claims ("rec", "think") name themselves
# "asleep" — the mic IS recording, but nothing gets through except the wake
# phrase. combine_latest, not with_latest_from: the displayed state is a
# function of both streams and either can change it alone, so a sleep phrase
# that leaves the mic recording and a press that publishes "on" behind its
# own queued mic event both repaint. distinct_until_changed: a press or a
# sleep phrase flips the activation stream while the shown state stays put,
# and a surface repaints only on a change. skip(1) drops the resting pair a
# subscriber replays at its own join.
displayed_capture_state: Observable[str] = mic_arm_state_changed.pipe(
    op.combine_latest(activation_changed),
    op.map(_displayed_state),
    op.distinct_until_changed(),
    op.skip(1),
)

_PUMP = EventLoopScheduler(
    thread_factory=lambda target: threading.Thread(
        target=target, name="linux-voice-access-event-pump", daemon=True
    )
)

_NO_FIELD = object()


def _report(message: str) -> None:
    with contextlib.suppress(Exception):
        sys.stderr.write(f"linux_voice_access.events: {message}\n")


def publish(evt: DomainEvent, context: dict[str, Any] | None = None) -> None:
    kind = type(evt)
    subject = _SUBJECTS.get(kind)
    if subject is None:
        raise TypeError(f"not a domain event: {kind.__name__}")
    if context:
        fills = {
            name: value for name, value in context.items() if getattr(evt, name, _NO_FIELD) is None
        }
        if fills:
            evt = replace(evt, **fills)
    if isinstance(subject, BehaviorSubject):
        # State streams store their truth synchronously: a read of
        # `.value` after publish() returns sees this event, whoever the
        # publishing thread was. Subscriber notification still rides the
        # pump — surfaces keep their one-thread rule.
        subject.value = evt
    if not isinstance(subject, BehaviorSubject) and not any(
        other.observers for other in _SUBJECTS.values()
    ):
        return

    def dispatch(_state: object = None, _scheduler: object = None) -> None:
        try:
            subject.on_next(evt)
        except Exception as error:  # the pump thread outlives any dispatch
            _report(f"dispatch of {kind.__name__} failed ({error!r})")

    _PUMP.schedule(dispatch)


def seed(evt: DomainEvent) -> None:
    """Put a startup truth into a state stream synchronously.

    publish() dispatches on the pump; a subscriber that joins before that
    dispatch replays the stream's module default. seed() sets the value on
    the caller's thread instead, so the daemon can record its startup
    state (routing seeded asleep or off) into the BehaviorSubject before
    the first door or surface subscribes — every late joiner replays the
    daemon's truth, never the import-time placeholder."""

    subject = _SUBJECTS.get(type(evt))
    if not isinstance(subject, BehaviorSubject):
        raise TypeError(f"seed is for state streams only: {type(evt).__name__}")
    try:
        subject.on_next(evt)
    except Exception as error:
        _report(f"seed of {type(evt).__name__} failed ({error!r})")


def drain(timeout: float = 10.0) -> bool:
    done = threading.Event()
    _PUMP.schedule(lambda _state, _scheduler: done.set())
    return done.wait(timeout)
