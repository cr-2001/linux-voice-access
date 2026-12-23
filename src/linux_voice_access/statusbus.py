"""statusbus.py — the daemon's session-bus status API (decision-41).

org.linuxvoiceaccess.Status, served IN the daemon (activation.py's
wrapped-import + never-crash discipline, identity.py's bus-serve thread),
feeds every caption surface from one source: a late-joining surface reads
the current truth once with GetStatus() and every later change lands as a
signal. The daemon carries no per-surface code and the surfaces compute
nothing.

The wire contract (tests and the VS-74.1 plasmoid read these literals):

    org.linuxvoiceaccess.Status  /org/linuxvoiceaccess/Status
    GetStatus() -> ssss    capture state (idle|rec|think — the tray's
                           names), current router mode
                           (command|default|dictation), last segment
                           text, last segment kind (command|dictation;
                           text and kind are empty until the first
                           segment)
    CaptureStateChanged(s)  one capture-state transition
    ModeChanged(s)          one router-mode switch
    SegmentShown(ss)        one finished segment: text, kind — a fired
                            command's canonical map phrase, or a
                            dictation paste attempt's text whatever the
                            paste outcome

The same four names from a terminal:
`qdbus org.linuxvoiceaccess.Status /org/linuxvoiceaccess/Status GetStatus`
(qdbus-qt6 on Fedora).

Privacy: a SegmentShown body carries segment text — decision-41 accepted
that for the session bus (same user, machine-local). It is therefore
never logged: a statusbus line may name a signal, a kind and a character
count, never the text.

Self-report (AGENTS.md listener-lane rule, focusgate.py's precedent): one
line names the registration, one names the first signal that actually
went out, and one names the silence when the mic has been live for
NO_EVENT_TIMEOUT_S with nothing emitted.

Never-crash rule: publish is called from the live reader thread, the live
worker thread, the tray thread and the toggle door; every failure
downgrades to one logged warning per miss streak, never a raise.

Headless import purity like activation.py: the dbus-fast imports are
wrapped, so importing this module never needs a bus.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ClassVar

# --- the wire contract (tests read these literals) --------------------------
BUS_NAME = "org.linuxvoiceaccess.Status"
OBJECT_PATH = "/org/linuxvoiceaccess/Status"
INTERFACE = "org.linuxvoiceaccess.Status"
METHOD = "GetStatus"  # -> ssss (capture state, router mode, text, kind)
SIGNAL_CAPTURE_STATE = "CaptureStateChanged"  # s
SIGNAL_MODE = "ModeChanged"  # s
SIGNAL_SEGMENT = "SegmentShown"  # ss (text, kind)

#: The capture-state vocabulary is the tray's own state names (tray.py
#: _STATES): "idle" rests, "rec" records, "think" holds the blue claim,
#: "asleep" keeps the mic live behind a closed routing gate (VS-35).
#: The armed mic-live states are the ones a silence watchdog can name;
#: "asleep" is deliberately NOT one of them — an asleep pipeline that
#: emits nothing is its normal, by-design quiet, and the daemon already
#: names its refusals and transitions, so a watchdog line there would be
#: a false alarm by the minute.
CAPTURE_STATES = ("idle", "rec", "think", "asleep")
ARMED_CAPTURE_STATES = ("rec", "think")

#: The segment kinds (decision-41): a command's canonical map phrase, or
#: a dictation paste attempt's text.
KIND_COMMAND = "command"
KIND_DICTATION = "dictation"

#: The snapshot's resting value before the daemon reports anything: a
#: daemon start is idle and in "default" mode (daemon.ROUTER_MODES[1]).
INITIAL_CAPTURE_STATE = "idle"
INITIAL_ROUTER_MODE = "default"

#: Silence watchdog: with the mic live and nothing emitted this long, the
#: lane names its own silence once (focusgate.SILENCE_REPORT_S precedent).
NO_EVENT_TIMEOUT_S = 30.0

# The names below bind only when the try succeeds; typing them from the
# TYPE_CHECKING branch keeps every use type-checked, and the functions
# that touch them (`Service._serve`, `_make_interface`) are reachable
# only behind the `_dbus_import_error is not None` guards in their
# callers.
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
    """Owns BUS_NAME on the session bus, answers GetStatus() and emits the
    three signals, on a dedicated asyncio loop thread (the activation
    shape: this lane serves and publishes, it watches nothing). start()
    never raises: every failure comes back as a visible error string and
    the daemon degrades to a status-less run.

    capture_state_changed, mode_changed and segment_shown are thread-safe
    and never raise — they are the daemon's three publish points, and a
    dead or absent bus lane costs the signal with one logged warning."""

    def __init__(
        self,
        *,
        log: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        timer_factory: Callable[[float, Callable[[], None]], Any] = threading.Timer,
    ) -> None:
        if log is None:

            def _stderr_log(msg: str) -> None:
                sys.stderr.write(f"linux_voice_access.statusbus: {msg}\n")

            log = _stderr_log
        self._log = log
        self._clock = clock
        self._timer_factory = timer_factory
        self._lock = threading.Lock()
        self._capture_state = INITIAL_CAPTURE_STATE
        self._router_mode = INITIAL_ROUTER_MODE
        self._last_text = ""
        self._last_kind = ""
        self._first_signal_logged = False
        self._miss_logged = False
        self._last_signal_at = clock()
        self._silence_reported = False
        self._watchdog: Any = None  # timer_factory's timer (threading.Timer in production)
        self._ready = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._interface: ServiceInterface | None = None
        self._stop_requested: asyncio.Event | None = None

    # -- the snapshot (late-joining surfaces) ---------------------------------
    def snapshot(self) -> tuple[str, str, str, str]:
        """The GetStatus() strings: (capture state, router mode, last
        segment text, last segment kind). The snapshot updates even when
        the bus lane is down — it is the daemon's truth, not a cache of
        what the bus accepted."""
        with self._lock:
            return (self._capture_state, self._router_mode, self._last_text, self._last_kind)

    # -- the three publish points (any thread, never raise) -------------------
    def capture_state_changed(self, state: str) -> None:
        """One capture-state transition (the daemon's set_state funnel)."""
        with self._lock:
            self._capture_state = state
        self._publish(SIGNAL_CAPTURE_STATE, (state,), "")

    def mode_changed(self, mode: str) -> None:
        """One router-mode switch (the daemon's on_mode funnel)."""
        with self._lock:
            self._router_mode = mode
        self._publish(SIGNAL_MODE, (mode,), "")

    def segment_shown(self, text: str, kind: str) -> None:
        """One finished segment: the canonical command phrase or the
        dictation paste attempt's text. The warning note carries kind and
        character count only — the text never enters a log line."""
        with self._lock:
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
        with self._lock:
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
        """One watchdog timer at a time, re-armed by every signal that
        lands while the mic is live."""
        with self._lock:
            running, self._watchdog = self._watchdog, None
        if running is not None:
            with contextlib.suppress(Exception):
                running.cancel()
        timer = self._timer_factory(NO_EVENT_TIMEOUT_S, self._watchdog_expired)
        timer.daemon = True
        self._watchdog = timer
        timer.start()

    def _watchdog_expired(self) -> None:
        with self._lock:
            self._watchdog = None
            if self._silence_reported or self._capture_state not in ARMED_CAPTURE_STATES:
                return
            if self._clock() - self._last_signal_at < NO_EVENT_TIMEOUT_S:
                return
            state = self._capture_state
            self._silence_reported = True
        self._log(
            f"no status signal for {NO_EVENT_TIMEOUT_S:.0f} s while the mic is live "
            f"(capture state {state}) — subscribed surfaces have seen nothing"
        )

    def _warn_once(self, why: str) -> None:
        with self._lock:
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
            return f"dbus-fast not importable ({_dbus_import_error}) — the status bus API is disabled"
        self._thread = threading.Thread(target=self._run, name="linux-voice-access-status", daemon=True)
        self._thread.start()
        if not self._ready.wait(10.0):
            return "status service did not reach the bus within 10 s"
        return self._error

    def stop(self) -> None:
        """Release the name cleanly and end the loop thread (idempotent)."""
        with self._lock:
            watchdog, self._watchdog = self._watchdog, None
        if watchdog is not None:
            with contextlib.suppress(Exception):
                watchdog.cancel()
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
        # Same teardown hardening as activation._serve: a dev-box teardown
        # can close the bus socket under us; one visible line, no
        # future-dump pile — the broker reclaims the name at exit either way.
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
