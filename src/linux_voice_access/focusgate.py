"""focusgate.py — the paste gate's focus source and editable verdict.

Dictation may paste ONLY into a focused editable text field. AT-SPI answers
"what has the caret" as an event stream only — there is no synchronous
focused-element call — so the daemon keeps a keep-last focus cache fed by
`org.a11y.atspi.Event.Object` StateChanged signals with state `focused`,
subscribed with ONE `RegisterEvent("object:state-changed:focused", [], "")`
on org.a11y.atspi.Registry. The registry, the signals and the verdict reads
all live on the ACCESSIBILITY bus (org.a11y.Bus GetAddress on the session bus
names it); the listener rides dbus-fast on its own asyncio loop thread, the
same process shape as identity.Service — no libatspi, no pyatspi, and the
at-spi tree-walk child (atspi_host) stays untouched, because a gate read
there would queue behind tree walks in its single-request loop.

The editable verdict is computed AT FOCUS-CHANGE TIME from three
single-property reads of the event's source object (never a walk):
GetRoleName (roles "password text" and "terminal" refuse before the evidence
check — password is the no-credential-entry invariant, terminal is
force-allowable per app through [exec] paste_gate_allow), GetState (bit
checks EDITABLE=7, FOCUSED=12, READ_ONLY=43, DEFUNCT=6, STALE=27 in the
returned au bitset) and GetInterfaces (org.a11y.atspi.EditableText
presence). Editable-positive is the EVIDENCE pair EditableText-interface +
EDITABLE-state: toolkits name entries 'text', 'entry', 'text box' and
'combo box', so no role name may decide. The cache is filled at
focus-change time and re-verified once at paste time.

Policy: paste_gate = on refuses EVERY paste that is not a positive editable
verdict. UNKNOWN refuses and names its reason: no focus event, cache older
than the last KWin activation push (identity.identity_push_count — the freshness
anchor), app absent from the a11y bus, a query that raised or timed out, or
a listener that never reached the bus. A gate that says nothing is a gate
that is not working.

Self-report: the listener lane names itself — "listening (RegisterEvent
accepted)" at startup, a line naming any registration failure, "first
focused event from <bus> (role ...)" once the stream starts, and, when a
paste is refused after SILENCE_REPORT_S of zero events, one line recording
the silence (once, never per refusal).

Before paste_allowed() returns ALLOW it re-verifies focus at paste time — ONE
GetState round trip on the cached source; the paste needs STATE_FOCUSED
present and DEFUNCT/STALE absent on THAT read. A raise, a timeout or a dead
object refuses, naming the reason. Pasting into a window that is not focused
is not acceptable; one extra 0.5 ms read is.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import threading
import time
from typing import TYPE_CHECKING

from reactivex.subject import Subject

from . import identity

# --- the wire contract (probe_focus.py runs the same handshake) -----------
A11Y_BUS_SERVICE = "org.a11y.Bus"  # session bus: GetAddress names the a11y bus
A11Y_BUS_PATH = "/org/a11y/bus"
A11Y_BUS_INTERFACE = "org.a11y.Bus"
REGISTRY_SERVICE = "org.a11y.atspi.Registry"
REGISTRY_PATH = "/org/a11y/atspi/registry"
REGISTRY_INTERFACE = "org.a11y.atspi.Registry"
EVENT_INTERFACE = "org.a11y.atspi.Event.Object"  # StateChanged signals in
ACCESSIBLE_INTERFACE = "org.a11y.atspi.Accessible"  # the three verdict reads
FOCUS_EVENT = "object:state-changed:focused"
_EVENT_BODY_FIELDS = 4  # StateChanged body: detail, state, on, context at [3]
_NAMED_PAIR_LEN = 2  # a (bus-name, object-path) pair unwrapped from a Variant

#: the roles that refuse BEFORE the evidence check: password = the
#: no-credential-entry invariant; terminal = pending a better terminal
#: mechanism (konsole ships on the allow list below, the role rule stays).
TERMINAL_ROLE = "terminal"
PASSWORD_ROLE = "password text"
EDITABLE_TEXT_INTERFACE = "org.a11y.atspi.EditableText"

#: [exec] paste_gate_allow defaults to konsole — the stopgap "the caret
#: trusts the terminal" tradeoff (a stray transcript can land on the prompt
#: line; no Enter is sent, so nothing executes) until a better terminal
#: mechanism is designed.
DEFAULT_ALLOW_APPS = frozenset({"org.kde.konsole"})

# AtspiStateType bit positions, read out of GetState's au bitset.
STATE_EDITABLE = 7
STATE_FOCUSED = 12
STATE_DEFUNCT = 6
STATE_STALE = 27
STATE_READ_ONLY = 43

#: per-read D-Bus timeout — a hung app must land as UNKNOWN, never as a hang
QUERY_TIMEOUT_S = 0.5

#: silence watchdog: this many seconds after registration with zero focused
#: events, one paste refusal names the silence instead of leaving a dead
#: lane unexplained.
SILENCE_REPORT_S = 30.0

# Refusal reasons: each names WHY the paste was refused (visible one-liner
# on stderr + the debug event). Constants so the tests pin the spellings.
REASON_NO_EVENT = "no focused-object event has arrived on the accessibility bus yet"
REASON_STALE = "focus cache is older than the last window activation push"
REASON_DOWN = "focus listener never reached the accessibility bus"
REASON_OFF_BUS = "focused app is not on the accessibility bus"
REASON_QUERY = "focus-state query failed or timed out"
REASON_PASSWORD = "the focused field is a password entry (no-credential-entry invariant)"
REASON_NOT_EDITABLE = "the focused object is not an editable text field"
REASON_DEFUNCT = "the focused object went defunct before the verdict (focus moved away)"
REASON_STALE_OBJ = "the focused object reported stale (the app did not finish the focus change)"
REASON_NO_FOCUS = "the focused object does not report focused (focus moved)"
REASON_RECHECK = (
    "paste-time focus re-check failed — the cached object did not answer the state read"
)


#: The refusals that are a DEFINITION rather than a guess: the focused
#: object answered and proved it is not a paste target — a password entry
#: (the no-credential-entry invariant) or a non-editable object. Confirming
#: cannot change what the object is, so the paste gate's `ask` tier shows a
#: panel for an UNKNOWN verdict only, and these two keep the plain refusal.
DEFINITE_REFUSALS = (REASON_PASSWORD, REASON_NOT_EDITABLE)


def is_unknown_verdict(reason: str) -> bool:
    """True when a refusal reason says the caret is UNKNOWN (no focus event
    yet, stale cache, app off the bus, a query that raised or timed out, an
    object that died before the paste-time re-check): the confirmation lane
    can ask about those. False for the definite verdicts above, and for an
    empty reason (a paste the gate allowed)."""
    return bool(reason) and not reason.startswith(DEFINITE_REFUSALS)


try:  # module import must not need a bus (identity.py's rule, same reason)
    # The TYPE_CHECKING declaration below states what the uses of these four
    # names rely on: with _dbus_import_error unset, the try branch has bound
    # them (start() refuses before the listener thread exists otherwise).
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

    _dbus_import_error: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _dbus_import_error = str(e)
if TYPE_CHECKING:
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus


def _state_bit_is_set(states: list[int], bit: int) -> bool:
    # atspi state sets are au bitsets, LSB first.
    word, offset = divmod(bit, 32)
    return word < len(states) and bool(states[word] & (1 << offset))


def verdict_from(role: str, states: list[int], interfaces: list[str]) -> tuple[bool, str]:
    """The pure decision ladder — no bus, fully testable.

    Editable-positive is decided by EVIDENCE, not role names: the object
    carries the org.a11y.atspi.EditableText interface AND STATE_EDITABLE, is
    FOCUSED, and is not DEFUNCT/STALE/READ_ONLY. Toolkits name the same
    widget class four ways — 'text' (Qt), 'entry' (Gecko), 'text box' (GTK),
    'combo box' (Firefox URL bar) — so no role-name allowlist may decide.
    The role refusals that stay BEFORE the evidence check: 'password text'
    (no-credential-entry invariant) and 'terminal' (force-allowable per app
    through [exec] paste_gate_allow). Everything else refuses; the reason
    tells a non-editable object apart from an unreadable one."""
    if role == PASSWORD_ROLE:
        return False, REASON_PASSWORD
    if _state_bit_is_set(states, STATE_DEFUNCT):
        return False, REASON_DEFUNCT
    if _state_bit_is_set(states, STATE_STALE):
        return False, REASON_STALE_OBJ
    if not _state_bit_is_set(states, STATE_FOCUSED):
        return False, REASON_NO_FOCUS
    if role == TERMINAL_ROLE:
        return False, (f"{REASON_NOT_EDITABLE} (role 'terminal' — needs [exec] paste_gate_allow)")
    if not _state_bit_is_set(states, STATE_EDITABLE):
        return False, f"{REASON_NOT_EDITABLE} (role {role!r} is not EDITABLE)"
    if _state_bit_is_set(states, STATE_READ_ONLY):
        return False, f"{REASON_NOT_EDITABLE} (role {role!r} is READ_ONLY)"
    if EDITABLE_TEXT_INTERFACE not in interfaces:
        return False, (
            f"{REASON_NOT_EDITABLE} (role {role!r} has no {EDITABLE_TEXT_INTERFACE} interface)"
        )
    return True, ""


class Verdict:
    """One keep-last focus verdict: the cache entry deliver() reads at
    paste time. `editable` is True only for a positive verdict; a negative
    or unknown read keeps `editable=False` with the reason naming which."""

    __slots__ = (
        "editable",
        "interfaces",
        "reason",
        "role",
        "seq",
        "source",
        "states",
    )

    def __init__(
        self,
        editable: bool,
        reason: str,
        role: str,
        states: list[int],
        interfaces: list[str],
        source: str,
        seq: int,
    ) -> None:
        self.editable = editable
        self.reason = reason
        self.role = role
        self.states = states
        self.interfaces = interfaces
        self.source = source  # "bus-name object-path" for the logs
        self.seq = seq  # the identity revision (identity_push_count) at event time


class FocusGate:
    def __init__(
        self,
        arrivals=None,
        log=None,
        allow_apps: frozenset[str] | set[str] | None = None,
        recheck=None,
    ) -> None:
        self._arrivals = arrivals if arrivals is not None else identity.identity_push_count
        #: [exec] paste_gate_allow value in force: konsole ships allowed
        #: (stopgap until a better terminal mechanism)
        self._allow_apps = frozenset(DEFAULT_ALLOW_APPS if allow_apps is None else allow_apps)
        #: paste-time focus re-verification; the seam lets the headless
        #: tests script the second GetState answer
        self._recheck = recheck if recheck is not None else (self._recheck_states_sync)
        self._log = log  # None -> stderr
        self._verdict: Verdict | None = None
        self._error: str | None = None
        # Non-event host plumbing: the a11y-bus connection needs one asyncio
        # loop thread for its whole life, and _ready is start()'s handshake
        # with it. Focused events leave through the Subject below — never
        # through a polling loop on these.
        self._ready = threading.Event()
        # The loop host thread; created in start().
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_requested: asyncio.Event | None = None
        self._bus = None  # the live a11y-bus connection (loop thread only)
        self._eval_seq = 0  # discard verdicts of superseded focus events
        # strong refs to in-flight verdict tasks: the loop holds them weakly,
        # so an unreferenced pending task could be garbage-collected mid-query
        self._pending_verdicts: set[asyncio.Task[None]] = set()
        # The focused stream: the D-Bus signal handler publishes each
        # focused-changed event's source object and returns; the subscription
        # below is what an arrival means (bookkeeping + verdict task). A
        # Subject delivers synchronously on the caller's thread — the
        # listener loop — so verdicts keep their one-thread rule.
        self._focused: Subject[tuple[str, str]] = Subject()
        self._focused.subscribe(on_next=self._on_focus_arrival)
        # self-report state: silence must name itself
        self._registered_at: float | None = None  # RegisterEvent accepted
        self._focused_seen = 0  # focused events accepted (loop thread)
        self._first_seen = False  # first-event line printed (loop thread)
        self._silence_reported = False  # watchdog line printed once

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> str | None:
        """Connect and subscribe on the loop thread. None on success, else
        the one-line reason (the caller logs it and keeps the gate wired —
        an unwired gate on a `block` config would fail open)."""
        if _dbus_import_error is not None:
            self._error = f"dbus-fast not importable ({_dbus_import_error})"
            return self._error
        # Non-event host thread: it runs the asyncio loop that owns the live
        # a11y-bus connection for the whole session, not a poller.
        self._thread = threading.Thread(
            target=self._run, name="linux-voice-access-focusgate", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(10.0):
            self._error = "focus listener did not reach the bus within 10 s"
            return self._error
        return self._error

    def stop(self) -> None:
        """End the loop thread (idempotent)."""
        loop, stop = self._loop, self._stop_requested
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join(5.0)

    def _log_line(self, msg: str) -> None:

        if self._log is not None:
            self._log(msg)
        else:
            sys.stderr.write((msg) + "\n")

    def _report_listening(self) -> None:

        self._registered_at = time.monotonic()
        self._log_line("focus gate: listening (RegisterEvent accepted)")

    def _maybe_report_silence(self) -> None:

        reg = self._registered_at
        if (
            reg is None
            or self._focused_seen
            or self._silence_reported
            or time.monotonic() - reg < SILENCE_REPORT_S
        ):
            return
        self._silence_reported = True
        self._log_line(
            f"focus gate: registered, 0 focused events seen in "
            f"{SILENCE_REPORT_S:.0f} s - toolkits may not route to "
            f"this connection"
        )

    # -- the cached answer the paste path reads -------------------------------

    def paste_allowed(self, app_id: str | None = None) -> tuple[bool, str]:
        """One paste attempt through the gate. Every refusal on a listener
        that has heard nothing for SILENCE_REPORT_S s gets the silence
        watchdog line (once) — see _maybe_report_silence."""
        allowed, reason = self._paste_attempt_verdict(app_id)
        if not allowed:
            self._maybe_report_silence()
        return allowed, reason

    def _paste_attempt_verdict(self, app_id: str | None = None) -> tuple[bool, str]:
        # ALLOW is re-verified at paste time with ONE GetState round trip on
        # the cached source: FOCUSED present and DEFUNCT/STALE absent, or the
        # paste refuses naming the reason. Every refusal names its reason.
        # The two slot reads are atomic individually; a verdict landing in
        # between is simply the newer truth.
        error = self._error
        verdict = self._verdict
        if error is not None:
            return False, f"{REASON_DOWN} ({error})"
        if verdict is None:
            return False, REASON_NO_EVENT
        # The freshness contract — where the focused stream crosses the rest
        # of the daemon (executors' pick flow included). A verdict belongs to
        # the window that was active when its focused signal was evaluated:
        # seq is the identity revision (identity.identity_push_count) stamped
        # at that moment. Every window activation makes KWin push a new
        # identity and advance that revision, so a seq behind the counter
        # asks one question of the object itself — still FOCUSED, or not —
        # and only the second answer refuses as stale.
        if verdict.seq < self._arrivals():
            # Older than the last activation push. One GetState on the
            # cached source answers which truth applies: the push was the
            # focused window's OWN activation racing its focus event (the
            # object still reports FOCUSED — the verdict describes the
            # active window and the paste proceeds; X11's activation-push
            # lane lands after the focus event is evaluated, so a pure seq
            # rule there refuses every first dictation after a switch and
            # asks the user to say it again), or another window moved in
            # (FOCUSED gone — stale). A wrong-window read would need the
            # source's focus-out to lag behind its own activation push by
            # more than the voice round trip (hundreds of ms); toolkit
            # focus-out is processed in milliseconds, so FOCUSED-on-read is
            # state truth, not a timestamp guess.
            try:
                gap_states = self._recheck(verdict.source)
            except Exception:  # a source that cannot answer is not focused
                return False, REASON_STALE
            if not _state_bit_is_set(gap_states, STATE_FOCUSED):
                return False, REASON_STALE
        force = (
            app_id is not None
            and verdict.role != PASSWORD_ROLE  # password refuses first
            and identity.table_entry_for_identity(
                {allowed_app: allowed_app for allowed_app in self._allow_apps}, app_id
            )
            is not None
            and _state_bit_is_set(verdict.states, STATE_FOCUSED)
        )
        if not (verdict.editable or force):
            return False, verdict.reason
        try:
            states = self._recheck(verdict.source)
        except Exception as e:  # a dead or hung object never gets a paste
            return False, f"{REASON_RECHECK} ({e.__class__.__name__}: {e})"
        if _state_bit_is_set(states, STATE_DEFUNCT):
            return False, REASON_DEFUNCT
        if _state_bit_is_set(states, STATE_STALE):
            return False, REASON_STALE_OBJ
        if not _state_bit_is_set(states, STATE_FOCUSED):
            return False, REASON_NO_FOCUS
        return True, ""

    def _recheck_states_sync(self, source: str) -> list[int]:
        # Awaited onto the listener's loop: the a11y connection lives there —
        # the same thread rule the verdict reads follow.
        loop, bus = self._loop, self._bus
        if loop is None or bus is None:
            raise RuntimeError("focus listener is not connected")
        fut = asyncio.run_coroutine_threadsafe(self._states_read(bus, source), loop)
        return fut.result(2 * QUERY_TIMEOUT_S)

    async def _states_read(self, bus, source: str) -> list[int]:
        # bus: the connection checked by _recheck_states_sync — _serve sets
        # _bus once and never clears it, so it is the same object.
        bus_name, path = source.split(" ", 1)
        msg = _method_call_message(ACCESSIBLE_INTERFACE, "GetState", bus_name, path)
        reply = await asyncio.wait_for(bus.call(msg), QUERY_TIMEOUT_S)
        return list(reply.body[0]) if reply and reply.body else []

    def clear(self) -> None:
        """Drop the cache — KWin restart (identity.clear's mirror: the old
        KWin is gone, whatever focused is a guess) and test setup."""
        self._verdict = None

    def seed_verdict(self, verdict: Verdict) -> None:
        """Install a verdict directly (test seam for an injected focus
        cache; production fills the cache only through signals)."""
        self._verdict = verdict

    # -- loop-thread internals -------------------------------------------------

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # bus died mid-run: degrade to refuse-all
            self._error = f"focus listener died ({e.__class__.__name__}: {e})"
            if self._ready.is_set():
                self._log_line(self._error + " — every paste will refuse")
        finally:
            self._ready.set()
            loop.close()

    async def _query_a11y_bus_address(self) -> str:

        sess = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            reply = await asyncio.wait_for(
                sess.call(
                    _method_call_message(
                        A11Y_BUS_INTERFACE, "GetAddress", A11Y_BUS_SERVICE, A11Y_BUS_PATH
                    )
                ),
                QUERY_TIMEOUT_S * 10,
            )
        finally:
            with contextlib.suppress(OSError):
                sess.disconnect()
        return reply.body[0]

    async def _serve(self) -> None:
        try:
            address = await self._query_a11y_bus_address()
        except Exception as e:
            self._error = f"no accessibility bus address ({e.__class__.__name__}: {e})"
            self._log_line(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        try:
            bus = await MessageBus(bus_address=address).connect()
        except Exception as e:
            self._error = f"cannot connect to the a11y bus ({e.__class__.__name__}: {e})"
            self._log_line(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        self._bus = bus
        # dbus delivers signals only to connections that asked: the match
        # rule + add_message_handler pair, same as identity.Service uses for
        # NameOwnerChanged (interface+member filter, any sender).
        await bus.call(
            _method_call_message(
                "org.freedesktop.DBus",
                "AddMatch",
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "s",
                # Bare signal rule, no interface/member filter: a filtered rule
                # passes Gecko (Firefox)'s signals, but the Qt/GTK bridges'
                # StateChanged signals never arrive for a connection that
                # registered after the app did. _on_message filters in code.
                ["type='signal'"],
            )
        )
        bus.add_message_handler(self._on_message)
        reply = await bus.call(
            _method_call_message(
                REGISTRY_INTERFACE,
                "RegisterEvent",
                REGISTRY_SERVICE,
                REGISTRY_PATH,
                "sas",
                [FOCUS_EVENT, [], ""],
            )
        )
        if reply is not None and reply.message_type == MessageType.ERROR:
            self._error = (
                f"RegisterEvent({FOCUS_EVENT!r}) refused ({reply.body[0] if reply.body else '?'})"
            )
            self._log_line(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        self._error = None  # the listener is live: the cache answers again
        self._report_listening()
        self._ready.set()
        self._stop_requested = asyncio.Event()
        await self._stop_requested.wait()
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection (identity.py's case)
            self._log_line(f"disconnect ({e.__class__.__name__}: {e})")

    def _on_message(self, msg: Message) -> None:
        # Two emit shapes exist on the wire: the Qt bridge sends (s state,
        # i enabled, i count, v (so) context, a{sv} props) and the atk bridge
        # sends (s category, s state, b enabled, v (so) context) — parse both.
        if (
            msg.message_type != MessageType.SIGNAL
            or msg.member != "StateChanged"
            or msg.interface != EVENT_INTERFACE
            or not msg.body
            or len(msg.body) < _EVENT_BODY_FIELDS
        ):
            return
        state, enabled, context = None, False, msg.body[3]
        if isinstance(msg.body[1], str) and msg.body[2] is not None:
            state, enabled = msg.body[1], bool(msg.body[2])  # atk shape
        elif msg.body[0] == "focused":
            state, enabled = "focused", bool(msg.body[1])  # Qt shape
        if state != "focused" or not enabled:
            return
        source = _bus_name_and_path_from_context(context)
        # The atk/Gecko bridge sends the context variant as (i)0 — no
        # object reference — but the signal itself carries the object on
        # its PATH field with the app as SENDER. That pair is the gate's
        # fallback source.
        if (
            source is None
            and isinstance(msg.sender, str)
            and msg.sender.startswith(":")
            and isinstance(msg.path, str)
            and msg.path.startswith("/")
        ):
            source = (msg.sender, msg.path)
        if source is None:
            return
        self._focused.on_next(source)  # the stream owns the meaning; see __init__

    def _on_focus_arrival(self, source: tuple[str, str]) -> None:
        # The focused stream's one consumer, running on the listener's loop
        # thread (a Subject delivers on its caller): what an arrival means.
        self._focused_seen += 1  # feeds the silence watchdog
        self._eval_seq += 1  # the last focus event wins
        seq = self._eval_seq
        task = asyncio.ensure_future(self._cache_verdict_for_source(source, seq))
        self._pending_verdicts.add(task)
        task.add_done_callback(self._pending_verdicts.discard)

    async def _cache_verdict_for_source(self, source: tuple[str, str], seq: int) -> None:

        bus_name, path = source
        try:
            verdict = await self.verdict_for(self._bus, bus_name, path, self._arrivals())
        except Exception as e:  # never let a read kill the listener
            verdict = Verdict(
                False,
                f"{REASON_QUERY} ({e.__class__.__name__}: {e})",
                "",
                [],
                [],
                f"{bus_name} {path}",
                self._arrivals(),
            )
        if seq != self._eval_seq:
            return  # focus moved while the queries ran — the newer wins
        self._verdict = verdict  # loop thread: the one writer swaps the slot
        if not self._first_seen:
            self._first_seen = True
            self._log_line(
                f"focus gate: first focused event from {bus_name} (role {verdict.role!r})"
            )

    @staticmethod
    async def verdict_for(bus, bus_name: str, path: str, seq: int) -> Verdict:
        """Run GetRoleName/GetState/GetInterfaces on (bus_name, path) and
        ladder the answer. A raise/timeout does NOT fail open: the verdict
        comes back negative with REASON_QUERY/REASON_OFF_BUS naming it."""
        role = ""
        states: list[int] = []
        interfaces: list[str] = []
        error: str | None = None
        for member in ("GetRoleName", "GetState", "GetInterfaces"):
            try:
                msg = _method_call_message(ACCESSIBLE_INTERFACE, member, bus_name, path)
                reply = await asyncio.wait_for(bus.call(msg), QUERY_TIMEOUT_S)
                value = reply.body[0] if reply.body else None
                if member == "GetRoleName":
                    role = str(value)
                elif member == "GetState":
                    # GetState/GetInterfaces always carry one value; a
                    # bodyless reply raises here and lands in REASON_QUERY
                    # below, exactly as list(None) did.
                    assert value is not None
                    states = list(value)
                else:
                    assert value is not None  # same contract as GetState
                    interfaces = list(value)
            except Exception as e:
                error = f"{e.__class__.__name__}: {e}"
                break
        if error is not None:
            reason = (
                REASON_OFF_BUS
                if _bus_error_means_app_absent(error)
                else f"{REASON_QUERY} ({error})"
            )
            return Verdict(False, reason, role, states, interfaces, f"{bus_name} {path}", seq)
        editable, reason = verdict_from(role, states, interfaces)
        return Verdict(editable, reason, role, states, interfaces, f"{bus_name} {path}", seq)


def _method_call_message(
    interface: str,
    member: str,
    destination: str,
    path: str,
    signature: str | None = None,
    body: list[object] | None = None,
):
    message_kwargs = {}
    if signature is not None:
        message_kwargs["signature"] = signature
        message_kwargs["body"] = body or []
    return Message(
        message_type=MessageType.METHOD_CALL,
        destination=destination,
        path=path,
        interface=interface,
        member=member,
        **message_kwargs,
    )


def _bus_error_means_app_absent(error_text: str) -> bool:

    return any(
        marker in error_text
        for marker in (
            "ServiceUnknown",
            "NameHasNoOwner",
            "Does not exist",
            "Disconnect",
            "NoReply",
        )
    )


def _bus_name_and_path_from_context(context):

    value = getattr(context, "value", context)  # dbus_fast Variant unwrap
    if (
        isinstance(value, tuple)
        and len(value) == _NAMED_PAIR_LEN
        and isinstance(value[0], str)
        and isinstance(value[1], str)
        and (value[0].startswith(":") or value[1].startswith("/"))
    ):
        return value[0], value[1]
    return None
