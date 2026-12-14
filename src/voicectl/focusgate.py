"""focusgate.py — VS-7: the paste gate's focus source and editable verdict.

decision-18 (owner ruling 2026-12-08): dictation may paste ONLY into a
focused editable text field. AT-SPI answers "what has the caret" as an event
stream only — there is no synchronous focused-element call — so the daemon
keeps a keep-last focus cache fed by `org.a11y.atspi.Event.Object`
StateChanged signals with state `focused`, subscribed with ONE
`RegisterEvent("object:state-changed:focused", [], "")` on
org.a11y.atspi.Registry. The registry, the signals and the verdict reads all
live on the ACCESSIBILITY bus (org.a11y.Bus GetAddress on the session bus
names it); the listener rides dbus-fast on its own asyncio loop thread, the
same process shape as identity.Service — no libatspi, no pyatspi, and the
at-spi tree-walk child (atspi_host) stays untouched, because a gate read
there would queue behind tree walks in its single-request loop.

The editable verdict is computed AT FOCUS-CHANGE TIME from three
single-property reads of the event's source object (never a walk):
GetRoleName (roles "password text" and "terminal" refuse before the
evidence check — the first is the no-credential-entry invariant, the
second is pending the owner's ruling and force-allowable per app through
[exec] paste_gate_allow), GetState (bit checks EDITABLE=7, FOCUSED=12,
READ_ONLY=43, DEFUNCT=6, STALE=27 in the returned au bitset) and
GetInterfaces (org.a11y.atspi.EditableText presence). Editable-positive
is the EVIDENCE pair EditableText-interface + EDITABLE-state (ruling
2026-12-08: toolkits name entries 'text', 'entry', 'text box' and
'combo box', so no role name may decide). The cache is filled at
focus-change time and re-verified once at paste time (owner ruling,
below).

Policy (decision-18 #3; value word per VS-82): paste_gate = on refuses EVERY
paste that is not a positive editable verdict. UNKNOWN refuses and names its
reason: no focus
event, cache older than the last KWin activation push (identity.arrivals —
the freshness anchor), app absent from the a11y bus, a query that raised or
timed out, or a listener that never reached the bus. A gate that says nothing
is a gate that is not working.

Self-report (VM-PLAYBOOK doctrine, 2026-12-08): the listener lane names
itself — "listening (RegisterEvent accepted)" at startup, a line naming any
registration failure, "first focused event from <bus> (role ...)" once the
stream starts, and, when a paste is refused after SILENCE_REPORT_S of zero
events, one line recording the silence (once, never per refusal). A silent
lane diagnoses itself instead of needing a bisect.

Owner ruling 2026-12-08 (amends decision-18's "cache read only, zero round
trips at paste time"): before check() returns ALLOW it re-verifies focus at
paste time — ONE GetState round trip on the cached source; the paste needs
STATE_FOCUSED present and DEFUNCT/STALE absent on THAT read. A raise, a
timeout or a dead object refuses, naming the reason. Pasting into a window
that is no longer focused is not acceptable, one extra 0.5 ms read is.
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time

from . import identity

# --- the wire contract (probe_focus.py runs the same handshake) -----------
A11Y_BUS_SERVICE = "org.a11y.Bus"          # session bus: GetAddress names the a11y bus
A11Y_BUS_PATH = "/org/a11y/bus"
A11Y_BUS_INTERFACE = "org.a11y.Bus"
REGISTRY_SERVICE = "org.a11y.atspi.Registry"
REGISTRY_PATH = "/org/a11y/atspi/registry"
REGISTRY_INTERFACE = "org.a11y.atspi.Registry"
EVENT_INTERFACE = "org.a11y.atspi.Event.Object"   # StateChanged signals in
ACCESSIBLE_INTERFACE = "org.a11y.atspi.Accessible"  # the three verdict reads
FOCUS_EVENT = "object:state-changed:focused"

#: the roles that refuse BEFORE the evidence check (ruling 2026-12-08):
#: password = the no-credential-entry invariant; terminal = pending a
#: better terminal mechanism (owner ruling 2026-12-08: konsole ships on the
#: allow list below, the role rule itself stays).
TERMINAL_ROLE = "terminal"
PASSWORD_ROLE = "password text"
EDITABLE_TEXT_INTERFACE = "org.a11y.atspi.EditableText"

#: owner ruling 2026-12-08: [exec] paste_gate_allow defaults to konsole —
#: the stopgap "the caret trusts the terminal" tradeoff (a stray transcript
#: can land on the prompt line; no Enter is sent, so nothing executes)
#: until a better terminal mechanism is designed.
DEFAULT_ALLOW_APPS = frozenset({"org.kde.konsole"})

# AtspiStateType bit positions, read out of GetState's au bitset.
STATE_EDITABLE = 7
STATE_FOCUSED = 12
STATE_DEFUNCT = 6
STATE_STALE = 27
STATE_READ_ONLY = 43

#: per-read D-Bus timeout — a hung app must land as UNKNOWN, never as a hang
QUERY_TIMEOUT_S = 0.5

#: silence watchdog (VM-PLAYBOOK doctrine): this many seconds after
#: registration with zero focused events, one paste refusal names the
#: silence instead of leaving a dead lane unexplained.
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
REASON_NO_FOCUS = "the focused object no longer reports focused (focus moved)"
REASON_RECHECK = ("paste-time focus re-check failed — the cached object did "
                  "not answer the state read")


#: The refusals that are a DEFINITION rather than a guess (VS-68, decision-23
#: #6): the focused object answered and proved it is not a paste target —
#: a password entry (the no-credential-entry invariant) or a non-editable
#: object. Confirming cannot change what the object is, so the paste gate's
#: `ask` tier shows a panel for an UNKNOWN verdict only, and these two keep
#: the plain refusal.
DEFINITE_REFUSALS = (REASON_PASSWORD, REASON_NOT_EDITABLE)


def is_unknown_verdict(reason: str) -> bool:
    """True when a refusal reason says the caret is UNKNOWN (no focus event
    yet, stale cache, app off the bus, a query that raised or timed out, an
    object that died before the paste-time re-check): the VS-68 confirmation
    lane can ask about those. False for the definite verdicts above, and for
    an empty reason (a paste the gate allowed)."""
    return bool(reason) and not reason.startswith(DEFINITE_REFUSALS)


class GateDownError(RuntimeError):
    """The listener could not start; every paste must then refuse, visibly."""


try:  # module import must not need a bus (identity.py's rule, same reason)
    from dbus_fast import (BusType, Message, MessageType, Variant)
    from dbus_fast.aio import MessageBus
    from dbus_fast.errors import DBusError

    _DBUS_IMPORT_ERROR: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _DBUS_IMPORT_ERROR = str(e)


def _state(states: list[int], bit: int) -> bool:
    """True when bit is set in an atspi state set (au bitsets, LSB first)."""
    word, offset = divmod(bit, 32)
    return word < len(states) and bool(states[word] & (1 << offset))


def verdict_from(role: str, states: list[int],
                 interfaces: list[str]) -> tuple[bool, str]:
    """The pure decision ladder — no bus, fully testable.

    Editable-positive is decided by EVIDENCE, not role names (ruling
    2026-12-08, correcting decision-18's role allowlist): the object
    carries the org.a11y.atspi.EditableText interface AND STATE_EDITABLE,
    is FOCUSED, and is not DEFUNCT/STALE/READ_ONLY. Measured toolkits
    name the same widget class four ways — 'text' (Qt), 'entry' (Gecko),
    'text box' (GTK), 'combo box' (Firefox URL bar) — so a role-name
    allowlist refused fields that every editable signal proved editable
    (tests/bench/results/focus-gate-2026-12-08.md). The role refusals that stay
    BEFORE the evidence check: 'password text' (no-credential-entry
    invariant) and 'terminal' (pending the owner's ruling; force-allowable
    per app through [exec] paste_gate_allow). Everything else refuses; the
    reason tells a non-editable object apart from an unreadable one."""
    if role == PASSWORD_ROLE:
        return False, REASON_PASSWORD
    if _state(states, STATE_DEFUNCT):
        return False, REASON_DEFUNCT
    if _state(states, STATE_STALE):
        return False, REASON_STALE_OBJ
    if not _state(states, STATE_FOCUSED):
        return False, REASON_NO_FOCUS
    if role == TERMINAL_ROLE:
        return False, (f"{REASON_NOT_EDITABLE} (role 'terminal' — needs "
                       "[exec] paste_gate_allow)")
    if not _state(states, STATE_EDITABLE):
        return False, f"{REASON_NOT_EDITABLE} (role {role!r} is not EDITABLE)"
    if _state(states, STATE_READ_ONLY):
        return False, f"{REASON_NOT_EDITABLE} (role {role!r} is READ_ONLY)"
    if EDITABLE_TEXT_INTERFACE not in interfaces:
        return False, (f"{REASON_NOT_EDITABLE} (role {role!r} has no "
                       f"{EDITABLE_TEXT_INTERFACE} interface)")
    return True, ""


class Verdict:
    """One keep-last focus verdict: the cache entry deliver() reads at
    paste time. `editable` is True only for a positive verdict; a negative
    or unknown read keeps `editable=False` with the reason naming which."""
    __slots__ = ("editable", "reason", "role", "states", "interfaces",
                 "source", "seq", "at", "latencies")

    def __init__(self, editable: bool, reason: str, role: str,
                 states: list[int], interfaces: list[str], source: str,
                 seq: int) -> None:
        self.editable = editable
        self.reason = reason
        self.role = role
        self.states = states
        self.interfaces = interfaces
        self.source = source          # "bus-name object-path" for the logs
        self.seq = seq                # identity.arrivals() at event time
        self.at = time.monotonic()
        self.latencies: dict[str, float] = {}  # per-read ms (probe/debug)


class FocusGate:
    """The keep-last focus cache + its listener thread, on dbus-fast — the
    same loop-thread shape as identity.Service. start() never raises: every
    failure comes back as a one-line reason, and while the gate is on a
    listener that never reached the bus refuses every paste (REASON_DOWN),
    never pastes blindly."""

    def __init__(self, arrivals=None, log=None,
                 allow_apps: frozenset[str] | set[str] | None = None,
                 recheck=None) -> None:
        self._arrivals = arrivals if arrivals is not None else identity.arrivals
        #: owner ruling 2026-12-08: konsole ships allowed (stopgap until a
        #: better terminal mechanism — no config entry needed for that)
        self._allow_apps = frozenset(DEFAULT_ALLOW_APPS if allow_apps is None
                                     else allow_apps)
        #: paste-time focus re-verification (owner ruling 2026-12-08); the
        #: seam lets the headless tests script the second GetState answer
        self._recheck = recheck if recheck is not None else (
            self._recheck_states_sync)
        self._log = log  # None -> stderr
        self._lock = threading.Lock()
        self._verdict: Verdict | None = None
        self._error: str | None = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_requested: asyncio.Event | None = None
        self._bus = None  # the live a11y-bus connection (loop thread only)
        self._eval_seq = 0  # discard verdicts of superseded focus events
        # self-report state (doctrine: silence must name itself)
        self._registered_at: float | None = None  # RegisterEvent accepted
        self._focused_seen = 0    # focused events accepted (loop thread)
        self._first_seen = False  # first-event line printed (loop thread)
        self._silence_reported = False  # watchdog line printed once
        self._paste_attempts = 0  # check() calls (the watchdog trigger)

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> str | None:
        """Connect and subscribe on the loop thread. None on success, else
        the one-line reason (the caller logs it and keeps the gate wired —
        an unwired gate on a `block` config would fail open)."""
        if _DBUS_IMPORT_ERROR is not None:
            self._error = f"dbus-fast not importable ({_DBUS_IMPORT_ERROR})"
            return self._error
        self._thread = threading.Thread(target=self._run,
                                        name="voicectl-focusgate",
                                        daemon=True)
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

    def _note(self, msg: str) -> None:
        """One self-report line: through the caller's log sink when given,
        else straight to stderr. Every line carries its own subject."""
        if self._log is not None:
            self._log(msg)
        else:
            print(msg, file=sys.stderr)

    def _report_listening(self) -> None:
        """Registration accepted is on the record at startup (doctrine)."""
        self._registered_at = time.monotonic()
        self._note("focus gate: listening (RegisterEvent accepted)")

    def _maybe_report_silence(self) -> None:
        """A refusal on a listener that registered but never heard a
        focused event names the silence — once, not per refusal. Without
        a paste attempt the line never fires: an idle lane has nothing to
        explain (doctrine 2026-12-08, born from the b13 silence hunt)."""
        reg = self._registered_at
        if (reg is None or self._focused_seen or self._silence_reported
                or time.monotonic() - reg < SILENCE_REPORT_S):
            return
        self._silence_reported = True
        self._note(f"focus gate: registered, 0 focused events seen in "
                   f"{SILENCE_REPORT_S:.0f} s - toolkits may not route to "
                   f"this connection")

    # -- the cached answer the paste path reads -------------------------------

    def check(self, app_id: str | None = None) -> tuple[bool, str]:
        """One paste attempt through the gate. Every refusal on a listener
        that has heard nothing for SILENCE_REPORT_S s gets the silence
        watchdog line (once) — see _maybe_report_silence."""
        self._paste_attempts += 1
        allowed, reason = self._check_inner(app_id)
        if not allowed:
            self._maybe_report_silence()
        return allowed, reason

    def _check_inner(self, app_id: str | None = None) -> tuple[bool, str]:
        """(allowed, reason) for one paste attempt. The verdict is the
        cache; ALLOW is re-verified at paste time with ONE GetState round
        trip on the cached source (owner ruling 2026-12-08): the paste
        needs FOCUSED present and DEFUNCT/STALE absent on that read, and a
        raise/timeout/dead object refuses naming the reason. Every refusal
        names its reason (decision-18 #3: UNKNOWN refuses, visibly).
        `app_id` is the focused window class the paste chord would use; the
        allow list matches it through identity.match — exact lower-cased id
        then reverse-DNS short name — and force-allows pasting whenever the
        focus object reports STATE_FOCUSED (default: konsole)."""
        with self._lock:
            if self._error is not None:
                return False, f"{REASON_DOWN} ({self._error})"
            verdict = self._verdict
        if verdict is None:
            return False, REASON_NO_EVENT
        if verdict.seq < self._arrivals():
            return False, REASON_STALE
        force = (app_id is not None
                 and verdict.role != PASSWORD_ROLE  # password refuses first
                 and identity.match({a: a for a in self._allow_apps},
                                    app_id) is not None
                 and _state(verdict.states, STATE_FOCUSED))
        if not (verdict.editable or force):
            return False, verdict.reason
        try:
            states = self._recheck(verdict.source)
        except Exception as e:  # a dead or hung object never gets a paste
            return False, f"{REASON_RECHECK} ({e.__class__.__name__}: {e})"
        if _state(states, STATE_DEFUNCT):
            return False, REASON_DEFUNCT
        if _state(states, STATE_STALE):
            return False, REASON_STALE_OBJ
        if not _state(states, STATE_FOCUSED):
            return False, REASON_NO_FOCUS
        return True, ""

    def _recheck_states_sync(self, source: str) -> list[int]:
        """One GetState on the cached source, awaited from the caller's
        thread onto the listener's loop (the a11y connection lives there —
        the same thread rule the verdict reads follow)."""
        loop, bus = self._loop, self._bus
        if loop is None or bus is None:
            raise RuntimeError("focus listener is not connected")
        fut = asyncio.run_coroutine_threadsafe(self._states_read(source),
                                               loop)
        return fut.result(2 * QUERY_TIMEOUT_S)

    async def _states_read(self, source: str) -> list[int]:
        bus_name, path = source.split(" ", 1)
        msg = _gate_call(ACCESSIBLE_INTERFACE, "GetState", bus_name, path)
        reply = await asyncio.wait_for(self._bus.call(msg), QUERY_TIMEOUT_S)
        return list(reply.body[0]) if reply and reply.body else []

    def verdict(self) -> Verdict | None:
        """The current cache entry (telemetry/probes; None when empty)."""
        with self._lock:
            return self._verdict

    def clear(self) -> None:
        """Drop the cache — KWin restart (identity.clear's mirror: the old
        KWin is gone, whatever focused is a guess) and test setup."""
        with self._lock:
            self._verdict = None

    def seed(self, verdict: Verdict) -> None:
        """Install a verdict directly (test seam for an injected focus
        cache; production fills the cache only through signals)."""
        with self._lock:
            self._verdict = verdict

    # -- loop-thread internals -------------------------------------------------

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # bus died mid-run: degrade to refuse-all
            with self._lock:
                self._error = f"focus listener died ({e.__class__.__name__}: {e})"
            if self._ready.is_set():
                self._note(self._error + " — every paste will refuse")
        finally:
            self._ready.set()
            loop.close()

    def _call(self, destination: str, path: str, interface: str, member: str,
              signature: str | None = None, body: list | None = None):
        kw = {}
        if signature is not None:
            kw["signature"], kw["body"] = signature, body or []
        return Message(message_type=MessageType.METHOD_CALL,
                       destination=destination, path=path,
                       interface=interface, member=member, **kw)

    async def _a11y_address(self) -> str:
        """The a11y bus address, from org.a11y.Bus GetAddress on the session
        bus (atspi._ADDRESS_ARGV's call, over the connection we already own
        — decision-18: one dbus-fast lane, no busctl on this path)."""
        sess = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            reply = await asyncio.wait_for(
                sess.call(self._call(A11Y_BUS_SERVICE, A11Y_BUS_PATH,
                                     A11Y_BUS_INTERFACE, "GetAddress")),
                QUERY_TIMEOUT_S * 10)
        finally:
            try:
                sess.disconnect()
            except OSError:
                pass
        return reply.body[0]

    async def _serve(self) -> None:
        try:
            address = await self._a11y_address()
        except Exception as e:
            with self._lock:
                self._error = (f"no accessibility bus address "
                               f"({e.__class__.__name__}: {e})")
            self._note(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        try:
            bus = await MessageBus(bus_address=address).connect()
        except Exception as e:
            with self._lock:
                self._error = f"cannot connect to the a11y bus ({e.__class__.__name__}: {e})"
            self._note(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        self._bus = bus
        # dbus delivers signals only to connections that asked: the match
        # rule + add_message_handler pair, same as identity.Service uses for
        # NameOwnerChanged (interface+member filter, any sender).
        await bus.call(self._call("org.freedesktop.DBus",
                                  "/org/freedesktop/DBus",
                                  "org.freedesktop.DBus", "AddMatch", "s",
                                  # Bare signal rule, no interface/member
                                  # filter: measured on both stack guests
                                  # (b13 triage 2026-12-08), a filtered rule
                                  # passes Gecko(Firefox)'s signals but the
                                  # Qt/GTK bridges' StateChanged signals
                                  # never arrive for a connection that
                                  # registered after the app did. _on_message
                                  # filters in code.
                                  ["type='signal'"]))
        bus.add_message_handler(self._on_message)
        reply = await bus.call(self._call(REGISTRY_SERVICE, REGISTRY_PATH,
                                          REGISTRY_INTERFACE, "RegisterEvent",
                                          "sas", [FOCUS_EVENT, [], ""]))
        if reply is not None and reply.message_type == MessageType.ERROR:
            with self._lock:
                self._error = (f"RegisterEvent({FOCUS_EVENT!r}) refused "
                               f"({reply.body[0] if reply.body else '?'})")
            self._note(f"focus gate: {self._error} — every paste will refuse")
            self._ready.set()
            return
        with self._lock:
            self._error = None
        self._report_listening()
        self._ready.set()
        self._stop_requested = asyncio.Event()
        await self._stop_requested.wait()
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection (identity.py's case)
            self._note(f"disconnect ({e.__class__.__name__}: {e})")

    def _on_message(self, msg: Message) -> None:
        """Loop thread: StateChanged signals only, focused=true only. Two
        emit shapes exist on the wire (measured 2026-12-08, bench
        probe_focus.py): the Qt bridge sends (s state, i enabled, i count, v
        (so) context, a{sv} props) and the atk bridge sends
        (s category, s state, b enabled, v (so) context) — parse both.
        The focused-true accept increments the silence watchdog's counter
        used by _maybe_report_silence."""
        if (msg.message_type != MessageType.SIGNAL
                or msg.member != "StateChanged"
                or msg.interface != EVENT_INTERFACE
                or not msg.body or len(msg.body) < 4):
            return
        state, enabled, context = None, False, msg.body[3]
        if isinstance(msg.body[1], str) and msg.body[2] is not None:
            state, enabled = msg.body[1], bool(msg.body[2])  # atk shape
        elif msg.body[0] == "focused":
            state, enabled = "focused", bool(msg.body[1])    # Qt shape
        if state != "focused" or not enabled:
            return
        source = _context_source(context)
        if source is None:
            # Measured 2026-12-08 (bench probe): the atk/Gecko bridge sends
            # the context variant as (i)0 — no object reference — but the
            # signal itself carries the object on its PATH field with the
            # app as SENDER. That pair is the gate's fallback source.
            if (isinstance(msg.sender, str) and msg.sender.startswith(":")
                    and isinstance(msg.path, str) and msg.path.startswith("/")):
                source = (msg.sender, msg.path)
        if source is None:
            return
        self._focused_seen += 1  # loop thread: feeds the silence watchdog
        self._eval_seq += 1  # loop thread: the last focus event wins
        seq = self._eval_seq
        asyncio.ensure_future(self._evaluate(source, seq))

    async def _evaluate(self, source: tuple[str, str], seq: int) -> None:
        """Three single-property reads of the event's source object; the
        verdict lands in the cache unless a NEWER focus event already won."""
        bus_name, path = source
        try:
            verdict = await self.verdict_for(self._bus, bus_name, path,
                                             self._arrivals())
        except Exception as e:  # never let a read kill the listener
            verdict = Verdict(False, f"{REASON_QUERY} "
                                     f"({e.__class__.__name__}: {e})",
                              "", [], [], f"{bus_name} {path}",
                              self._arrivals())
        if seq != self._eval_seq:
            return  # focus moved while the queries ran — the newer wins
        with self._lock:
            self._verdict = verdict
        if not self._first_seen:
            self._first_seen = True
            self._note(f"focus gate: first focused event from {bus_name} "
                       f"(role {verdict.role!r})")

    @staticmethod
    async def verdict_for(bus, bus_name: str, path: str,
                          seq: int) -> Verdict:
        """Run GetRoleName/GetState/GetInterfaces on (bus_name, path) and
        ladder the answer. A raise/timeout does NOT fail open: the verdict
        comes back negative with REASON_QUERY/REASON_OFF_BUS naming it."""
        latencies: dict[str, float] = {}
        role = ""
        states: list[int] = []
        interfaces: list[str] = []
        error: str | None = None
        for member, key in (("GetRoleName", "role"), ("GetState", "state"),
                            ("GetInterfaces", "ifaces")):
            t0 = time.monotonic()
            try:
                msg = _gate_call(ACCESSIBLE_INTERFACE, member, bus_name, path)
                reply = await asyncio.wait_for(bus.call(msg), QUERY_TIMEOUT_S)
                latencies[key] = (time.monotonic() - t0) * 1000.0
                value = reply.body[0] if reply.body else None
                if member == "GetRoleName":
                    role = str(value)
                elif member == "GetState":
                    states = list(value)
                else:
                    interfaces = list(value)
            except Exception as e:
                latencies[key] = (time.monotonic() - t0) * 1000.0
                error = f"{e.__class__.__name__}: {e}"
                break
        if error is not None:
            reason = (REASON_OFF_BUS if _is_absent(error) else
                      f"{REASON_QUERY} ({error})")
            return Verdict(False, reason, role, states, interfaces,
                           f"{bus_name} {path}", seq)
        editable, reason = verdict_from(role, states, interfaces)
        verdict = Verdict(editable, reason, role, states, interfaces,
                          f"{bus_name} {path}", seq)
        verdict.latencies = latencies
        return verdict


def _gate_call(interface: str, member: str, destination: str, path: str):
    """Method call for the three verdict reads (no args, plain Message —
    the focusgate module owns its message construction exactly once)."""
    return Message(message_type=MessageType.METHOD_CALL,
                   destination=destination, path=path,
                   interface=interface, member=member)


def _is_absent(error_text: str) -> bool:
    """The error names a bus-level absence (app not on the a11y bus) rather
    than a hung/raised call — the two UNKNOWN classes the refusal line
    distinguishes."""
    return any(t in error_text for t in
               ("ServiceUnknown", "NameHasNoOwner", "Does not exist",
                "Disconnect", "NoReply"))


def _context_source(context):
    """The event context, whatever wrapper the binding returned: the
    (service, path) pair of the object that gained focus, else None."""
    value = getattr(context, "value", context)  # dbus_fast Variant unwrap
    if (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[0], str) and isinstance(value[1], str)):
        if value[0].startswith(":") or value[1].startswith("/"):
            return value[0], value[1]
    return None
