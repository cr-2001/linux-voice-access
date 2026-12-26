from __future__ import annotations

import asyncio
import contextlib
import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar

import reactivex as rx
from reactivex import operators as op
from reactivex.abc import DisposableBase
from reactivex.disposable import CompositeDisposable
from reactivex.scheduler import EventLoopScheduler

from . import events
from .lane import named_lane

# --- the wire contract (tests read these literals) --------------------------
BUS_NAME = "org.linuxvoiceaccess.Status"
OBJECT_PATH = "/org/linuxvoiceaccess/Status"
INTERFACE = "org.linuxvoiceaccess.Status"
METHOD = "GetStatus"  # -> ssss (capture state, router mode, text, kind)
SIGNAL_CAPTURE_STATE = "CaptureStateChanged"  # s
SIGNAL_MODE = "ModeChanged"  # s
SIGNAL_SEGMENT = "SegmentShown"  # ss (text, kind)

CAPTURE_STATES = ("idle", "rec", "think", "asleep")
ARMED_CAPTURE_STATES = ("rec", "think")

KIND_COMMAND = "command"
KIND_DICTATION = "dictation"

INITIAL_CAPTURE_STATE = "idle"

NO_EVENT_TIMEOUT_S = 30.0

_SILENCE_DEADLINE = object()  # the timeout token: one armed window went quiet

if TYPE_CHECKING:
    from dbus_fast import BusType, ReleaseNameReply, RequestNameReply
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, dbus_signal, method

try:  # lazy-but-module-level: importing linux_voice_access.statusbus never needs a bus
    from dbus_fast import BusType, ReleaseNameReply, RequestNameReply
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, dbus_signal, method

    _dbus_import_error: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _dbus_import_error = str(e)


class Service:
    def __init__(
        self,
        *,
        log: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        scheduler: EventLoopScheduler | None = None,
    ) -> None:
        if log is None:

            def _stderr_log(msg: str) -> None:
                sys.stderr.write(f"linux_voice_access.statusbus: {msg}\n")

            log = _stderr_log
        self._log = log
        self._clock = clock
        self._lane = scheduler if scheduler is not None else named_lane("linux-voice-access-status")
        self._capture_state = INITIAL_CAPTURE_STATE
        self._router_mode = events.router_mode_changed.value.mode
        self._last_text = ""
        self._last_kind = ""
        self._first_signal_logged = False
        self._miss_logged = False
        self._last_signal_at = clock()
        self._silence_reported = False
        self._watchdog: DisposableBase | None = None  # the lane's armed expiry
        self._ready = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._interface: ServiceInterface | None = None
        self._stop_requested: asyncio.Event | None = None

    # -- the snapshot (late-joining surfaces) ---------------------------------
    def snapshot(self) -> tuple[str, str, str, str]:
        return (self._capture_state, self._router_mode, self._last_text, self._last_kind)

    # -- the three signal steps (the status lane only, never raise) -----------
    def open_consumer(self) -> DisposableBase:
        """Wire the three signals to the bus: the displayed capture state, the
        router-mode switches and every segment shown. Each row hops onto the
        status lane, so the snapshot update and the emit happen on the thread
        that owns them and the dispatching thread never waits for the bus. The
        rows end with the stop request, so teardown carries no subscription
        bookkeeping."""
        return CompositeDisposable(
            events.displayed_capture_state.pipe(
                op.take_until(events.stopping),
                op.observe_on(self._lane),
            ).subscribe(on_next=self._publish_state),
            events.router_mode_switches.pipe(
                op.take_until(events.stopping),
                op.observe_on(self._lane),
            ).subscribe(on_next=lambda event: self._publish_mode(event.mode)),
            events.segment_shown.pipe(
                op.take_until(events.stopping),
                op.observe_on(self._lane),
            ).subscribe(on_next=lambda event: self._publish_segment(event.text, event.kind)),
        )

    def _publish_state(self, state: str) -> None:
        self._capture_state = state
        self._publish(SIGNAL_CAPTURE_STATE, (state,), "")

    def _publish_mode(self, mode: str) -> None:
        self._router_mode = mode
        self._publish(SIGNAL_MODE, (mode,), "")

    def _publish_segment(self, text: str, kind: str) -> None:
        self._last_text = text
        self._last_kind = kind
        self._publish(SIGNAL_SEGMENT, (text, kind), f" ({kind}, {len(text)} chars)")

    def _publish(self, member: str, body: tuple[str, ...], warn_note: str) -> None:
        loop, interface = self._loop, self._interface
        if loop is None or interface is None:
            self._warn_once(f"{member} not sent{warn_note} — the status bus lane is not serving")
            return
        try:
            loop.call_soon_threadsafe(self._emit_on_loop, interface, member, body, warn_note)
        except (RuntimeError, OSError) as e:
            # The loop closed under us (stop in flight, service thread died):
            # the daemon's route keeps running without this surface.
            self._warn_once(
                f"{member} not sent{warn_note} ({e.__class__.__name__}) — "
                "the status bus lane is down"
            )

    def _emit_on_loop(
        self, interface: ServiceInterface, member: str, body: tuple[str, ...], warn_note: str
    ) -> None:
        # dbus-fast emits through the interface's declared signal member; the
        # call runs on the service loop thread because the bus socket belongs
        # to that loop.
        try:
            getattr(interface, member)(*body)
        except Exception as e:
            self._warn_once(
                f"{member} not sent{warn_note} ({e.__class__.__name__}: {e}) — "
                "the status bus lane failed"
            )
            return
        now = self._clock()
        # Loop thread: the watchdog's owner. One-slot stores, read without a
        # lock — _capture_state is the lane's, read as a single reference.
        first = not self._first_signal_logged
        self._first_signal_logged = True
        self._last_signal_at = now
        self._silence_reported = False
        armed = self._capture_state in ARMED_CAPTURE_STATES
        self._miss_logged = False  # the streak ended; a later miss speaks again
        if first:
            self._log(f"first signal sent: {member}")
        if armed:
            self._arm_watchdog()

    # -- the silence watchdog --------------------------------------------------
    def _arm_watchdog(self) -> None:
        # One timeout subscription per armed signal: rx.never() carries no
        # items, so op.timeout switches to the token sequence exactly when
        # the window passes with no status signal — that switch IS the
        # watchdog. Re-arming disposes the previous deadline; the operator
        # owns the firing and the completion.
        running, self._watchdog = self._watchdog, None
        if running is not None:
            with contextlib.suppress(Exception):
                running.dispose()
        self._watchdog = (
            rx.never()
            .pipe(op.timeout(NO_EVENT_TIMEOUT_S, rx.of(_SILENCE_DEADLINE), scheduler=self._lane))
            .subscribe(on_next=lambda _token: self._watchdog_expired())
        )

    def _watchdog_expired(self) -> None:
        self._watchdog = None
        if self._silence_reported or self._capture_state not in ARMED_CAPTURE_STATES:
            return
        # A deadline whose subscription died in flight still answers here;
        # the window check is what keeps it from naming a streak that a
        # later signal already ended.
        if self._clock() - self._last_signal_at < NO_EVENT_TIMEOUT_S:
            return
        state = self._capture_state
        self._silence_reported = True
        self._log(
            f"no status signal for {NO_EVENT_TIMEOUT_S:.0f} s while the mic is live "
            f"(capture state {state}) — subscribed surfaces have seen nothing"
        )

    def _warn_once(self, why: str) -> None:
        # The lane's publish path is the only setter; the loop thread
        # clears the flag when a signal lands (two-way latch, no lock).
        if self._miss_logged:
            return
        self._miss_logged = True
        self._log(
            f"{why} — surfaces see nothing until the lane works again "
            "(further misses stay quiet until a signal lands)"
        )

    # -- the service thread ------------------------------------------------------
    def start(self) -> str | None:
        """Connect, own the name. None on success, else the one-line reason
        (caller logs it; nothing here crash-loops)."""
        if _dbus_import_error is not None:
            return (
                f"dbus-fast not importable ({_dbus_import_error}) — the status bus API is disabled"
            )
        self._thread = threading.Thread(
            target=self._run, name="linux-voice-access-status", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(10.0):
            return "status service did not reach the bus within 10 s"
        return self._error

    def stop(self) -> None:
        """Release the name cleanly and end the loop thread (idempotent)."""
        watchdog, self._watchdog = self._watchdog, None
        if watchdog is not None:
            with contextlib.suppress(Exception):
                watchdog.dispose()
        loop, stop = self._loop, self._stop_requested
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join(5.0)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # bus died mid-run: degrade, never kill daemon
            if not self._ready.is_set():
                self._error = f"status service failed: {e.__class__.__name__}: {e}"
            else:
                sys.stderr.write(
                    f"linux_voice_access.statusbus: service died ({e.__class__.__name__}: {e}) — status signals stopped\n"
                )
        finally:
            self._ready.set()
            loop.close()

    async def _serve(self) -> None:
        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as e:
            self._error = (
                f"no session bus ({e.__class__.__name__}) — caption surfaces cannot "
                "subscribe to daemon status"
            )
            self._ready.set()
            return
        interface = _make_interface(self.snapshot)
        bus.export(OBJECT_PATH, interface)
        reply = await bus.request_name(BUS_NAME)
        if reply != RequestNameReply.PRIMARY_OWNER:
            bus.disconnect()
            self._error = (
                f"{BUS_NAME} is already owned — a second linux-voice-access "
                "daemon? This instance will not publish status"
            )
            self._ready.set()
            return
        self._interface = interface
        self._log(
            f"{BUS_NAME} registered on the session bus — surfaces read {METHOD}() "
            f"and receive {SIGNAL_CAPTURE_STATE}, {SIGNAL_MODE} and {SIGNAL_SEGMENT}"
        )
        self._stop_requested = asyncio.Event()
        self._ready.set()
        await self._stop_requested.wait()
        self._interface = None
        try:
            released = await bus.release_name(BUS_NAME)
        except OSError as e:
            sys.stderr.write(
                f"linux_voice_access.statusbus: {BUS_NAME} release skipped ({e.__class__.__name__}: {e}) — the broker reclaims the name at exit\n"
            )
        else:
            if released != ReleaseNameReply.RELEASED:
                sys.stderr.write(
                    f"linux_voice_access.statusbus: releasing {BUS_NAME} returned {released}\n"
                )
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection: nothing left to do
            sys.stderr.write(
                f"linux_voice_access.statusbus: disconnect ({e.__class__.__name__}: {e})\n"
            )


def _make_interface(read_snapshot: Callable[[], tuple[str, str, str, str]]) -> ServiceInterface:
    # Defined on call so the module imports cleanly without dbus-fast. The
    # __annotations__ rewrite is needed because PEP 563 would hand
    # dbus-fast the quoted source text of the literal D-Bus signatures.
    # The signal members are declared (and emit) by returning their body;
    # dbus-fast turns the returned body into the signal payload.

    class LinuxVoiceAccessStatus(ServiceInterface):
        # Declared here because the members are attached below, once the
        # decorators have wrapped the plain functions (the wire contract).
        GetStatus: ClassVar[Callable[..., object]]
        CaptureStateChanged: ClassVar[Callable[..., object]]
        ModeChanged: ClassVar[Callable[..., object]]
        SegmentShown: ClassVar[Callable[..., object]]

        def __init__(self) -> None:
            super().__init__(INTERFACE)

    def GetStatus(self):  # noqa: N802 - GetStatus is the D-Bus member name, not a Python name
        return tuple(read_snapshot())

    def CaptureStateChanged(self, state):  # noqa: N802 - the member name
        return state

    def ModeChanged(self, mode):  # noqa: N802 - the member name
        return mode

    def SegmentShown(self, text, kind):  # noqa: N802 - the member name
        return text, kind

    GetStatus.__annotations__ = {"return": "ssss"}
    CaptureStateChanged.__annotations__ = {"state": "s", "return": "s"}
    ModeChanged.__annotations__ = {"mode": "s", "return": "s"}
    SegmentShown.__annotations__ = {"text": "s", "kind": "s", "return": "ss"}
    LinuxVoiceAccessStatus.GetStatus = method()(GetStatus)
    LinuxVoiceAccessStatus.CaptureStateChanged = dbus_signal()(CaptureStateChanged)
    LinuxVoiceAccessStatus.ModeChanged = dbus_signal()(ModeChanged)
    LinuxVoiceAccessStatus.SegmentShown = dbus_signal()(SegmentShown)
    return LinuxVoiceAccessStatus()
