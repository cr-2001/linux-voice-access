"""activation.py — VS-33: bound activation, the Wayland-proof trigger door.

org.voicectl.Activation, served IN the daemon (the identity.py module's
_bus-serve thread pattern and never-crash discipline, minus the KWin
watching), exports one method: Toggle() -> s on OBJECT_PATH/INTERFACE
below. The handler is the daemon's injected callable — the adapter
make_toggle() builds from the daemon's own press/release closures plus
the session-open predicate (VS-38: the decision reads live session state,
not a per-door flag) — so
every armed answer has passed the SAME gates as a physical Pause press:
lockgate refusal fail-closed, tray state, press/locked debug events are
press()/release() internals, not features this module could bypass or
duplicate (gate parity by construction, AC#1; the D-Bus handler thread
is just another foreign press() caller, like the lockgate poll thread
that rearms through press() since VS-13).

Toggle replies one human-readable line — ARMED, DISARMED or
REFUSED — so `qdbus` and the KDE shortcut runner show the state as-is;
the CLI client (client_toggle, behind `python -m voicectl.daemon
toggle`) prints the same line.

Why a D-Bus method and not an evdev read or a second key listener
(decision-6 item 2; docs/research, rec 5: D-Bus-service actions are the
cheapest Wayland insurance): on Wayland only the compositor delivers
keys, so the sanctioned pattern is the desktop's own global shortcut
(kglobalaccel) invoking a command — Handy does exactly this. The stored
command line runs through kglobalacceld's Desktop-Exec argv parser, not
a shell, which is why the documented qdbus line (QDBUS_COMMAND below)
carries no shell features and needs no python startup or environment.
An evdev read would machine-wide-keylog every other key to catch one.

[ptt].source picks the trigger: "listener" (default) keeps the pynput
key listener as today; "shortcut" means the daemon never even constructs
the Ptt object — the shortcut IS the trigger, so one press is exactly
one toggle (the AC#2 double-toggle hazard). The service starts under
BOTH sources: the `toggle` CLI and future Wayland use talk to it either
way, and under "listener" it stays a second door on the same state
machine a key press never reaches. Headless import purity like
identity.py: the dbus-fast imports are wrapped, and this module never
imports pynput or voicectl.ptt at all — a test pins both facts.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import tomllib
from pathlib import Path

# --- the wire contract (tests and the README steps read these literals) ----
BUS_NAME = "org.voicectl.Activation"
OBJECT_PATH = "/Activation"
INTERFACE = "org.voicectl.Activation"
METHOD = "Toggle"  # Toggle(), no args -> one string (see the state lines)

# The exact command line a KDE global shortcut stores: kglobalacceld runs a
# command shortcut's Desktop-Entry Exec line through the desktop-spec argv
# parser (kservicetype/KService exec parsing), NOT a shell — pipes,
# redirections and "&&" in a shortcut never work. qdbus-qt6 is the Fedora
# binary name (the qt6-qttools package ships it as qdbus-qt6); on other
# distros the same tool is plain `qdbus`.
QDBUS_COMMAND = (f"qdbus {BUS_NAME} {OBJECT_PATH} {INTERFACE}.{METHOD}")

# The three reply lines (contract): the two states plus the one refusal a
# press() can report (press() returning False means its lockgate refused —
# VS-13 semantics; a raise inside the handler is the caller's bug and lands
# as the ERROR_PREFIX line instead).
ARMED = "armed"
DISARMED = "disarmed"
REFUSED = "refused: screen locked"
ERROR_PREFIX = "error: "

# [ptt].source — the activation-source switch (VS-33 AC#2). "listener": the
# pynput Ptt owns the key (today's behaviour). "shortcut": the desktop owns
# the key and this service is the only trigger; daemon.build_trigger then
# returns no Ptt at all.
DEFAULT_SOURCE = "listener"
SOURCES = ("listener", "shortcut")
# Repo root: src/voicectl/activation.py -> parents[2]; same [stt] TOML
# carries [ptt] (ptt._REPO_ROOT).
_REPO_ROOT = Path(__file__).resolve().parents[2]

try:  # lazy-but-module-level: importing voicectl.activation never needs a bus
    from dbus_fast import (BusType, Message, MessageType, ReleaseNameReply,
                           RequestNameReply)
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, method

    _DBUS_IMPORT_ERROR: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _DBUS_IMPORT_ERROR = str(e)


def _ptt_table(config_path: Path | None = None) -> dict:
    """The [ptt] table, same search order and file rules as ptt._ptt_table
    (explicit --config, $VOICECTL_CONFIG, repo voicectl.toml, built-in; an
    explicit-but-missing file already failed in load_profile before this is
    consulted). Re-read here instead of imported from ptt.py so this module
    stays importable with no listener machinery attached (and pynput-free by
    construction, which tests/test_activation.py greps for)."""
    cfg = config_path or (Path(os.environ["VOICECTL_CONFIG"])
                          if os.environ.get("VOICECTL_CONFIG") else _REPO_ROOT / "voicectl.toml")
    if not cfg.is_file():
        return {}
    with cfg.open("rb") as fh:
        return tomllib.load(fh).get("ptt", {})


def ptt_source(config_path: Path | None = None) -> str:
    """[ptt].source: DEFAULT_SOURCE ("listener") when unset, else the value
    of [ptt].source; anything outside SOURCES is an error rather than a
    silent fallback — the same rule as ptt_mode: which key path arms the
    mic is a safety behaviour the owner must write down correctly.
    "shortcut" is the VS-33 bound-activation mode (README: bound shortcut
    activation)."""
    source = str(_ptt_table(config_path).get("source", DEFAULT_SOURCE))
    if source not in SOURCES:
        raise ValueError(
            f"[ptt].source {source!r} is not supported: expected "
            f"{' or '.join(repr(s) for s in SOURCES)} — 'listener' runs the "
            "pynput key listener, 'shortcut' arms only via "
            f"{BUS_NAME} (a KDE global shortcut)")
    return source


def make_toggle(on_press, on_release, session_open):
    """Adapt the daemon's press()/release() pair plus the session_open
    predicate into the ONE callable every door injects (VS-38: the D-Bus
    door and the tray menu click share the wrapper the daemon builds, so no
    door owns a toggle bit). The decision reads reality: session_open() ->
    bool is the daemon's own "a capture session is open right now" fact
    (live: LiveSession.is_open, the same reader gate press() uses;
    non-live: the session dict's rec slot), so a session the physical key
    opened is stopped by the next menu click and a door can never claim a
    state it did not create — the old per-toggle flag here was a second
    brain that drifted (arm by key, menu-toggle then no-ops "armed").
    The physical door keeps its own Ptt._active bit (that is its
    auto-repeat gate — ptt._handlers); the daemon syncs it after every
    non-physical toggle (engage_session when it armed, disarm when
    disarmed/refused — the daemon's sync_toggle), the same way the VS-13
    lock-guard seams already sync it.
    on_press() -> bool: True means a session is open afterwards ("armed"),
    False means the daemon's gates REFUSED the press ("refused: screen
    locked" — VS-13: press() returns False on refusal, never for
    "disarmed"; a stop goes through on_release and answers "disarmed").
    A raising on_release propagates (the daemon's release catches its own
    failures, so a raise here is a bug) and the Service turns it into an
    error: line; with no flag to strand, the next Toggle simply re-reads
    reality — every self-end path (capture cap, lock abort, release)
    clears the predicate's source, so the reply converges on the truth."""
    def toggle() -> str:
        if session_open():
            on_release()
            return DISARMED
        if on_press():
            return ARMED
        return REFUSED

    return toggle


class Service:
    """Owns BUS_NAME on the session bus and answers Toggle(), on a
    dedicated asyncio loop thread (identity.Service's shape, less the KWin
    watcher: activation serves, watches nothing). start() never raises:
    every failure comes back as a visible error string and the daemon
    degrades to whatever trigger the source config picked."""

    def __init__(self, on_toggle=None) -> None:
        self._on_toggle = on_toggle
        self._ready = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_requested: asyncio.Event | None = None

    def start(self) -> str | None:
        """Connect, own the name. None on success, else the one-line reason
        (caller logs it; nothing here crash-loops)."""
        if _DBUS_IMPORT_ERROR is not None:
            return (f"dbus-fast not importable ({_DBUS_IMPORT_ERROR}) — "
                    "bound activation disabled")
        self._thread = threading.Thread(target=self._run,
                                        name="voicectl-activation", daemon=True)
        self._thread.start()
        if not self._ready.wait(10.0):
            return "activation service did not reach the bus within 10 s"
        return self._error

    def stop(self) -> None:
        """Release the name cleanly and end the loop thread (idempotent)."""
        loop, stop = self._loop, self._stop_requested
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join(5.0)

    # -- loop-thread internals ---------------------------------------------

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # bus died mid-run: degrade, never kill daemon
            if not self._ready.is_set():
                self._error = f"activation service failed: {e.__class__.__name__}: {e}"
            else:
                print(f"voicectl.activation: service died ({e.__class__.__name__}: {e}) "
                      "— bound activation stopped", file=sys.stderr)
        finally:
            self._ready.set()
            loop.close()

    async def _serve(self) -> None:
        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as e:
            self._error = (f"no session bus ({e.__class__.__name__}) — bound "
                           "activation disabled")
            self._ready.set()
            return
        bus.export(OBJECT_PATH, _make_interface(self._on_toggle))
        reply = await bus.request_name(BUS_NAME)
        if reply != RequestNameReply.PRIMARY_OWNER:
            bus.disconnect()
            self._error = (f"{BUS_NAME} is already owned — a second voicectl "
                           "daemon? This instance will not answer Toggle()")
            self._ready.set()
            return
        self._stop_requested = asyncio.Event()
        self._ready.set()
        await self._stop_requested.wait()
        # Same teardown hardening as identity._serve: a dev-box teardown can
        # close the bus socket under us; one visible line, no future-dump
        # pile — the broker reclaims the name at process exit either way.
        try:
            released = await bus.release_name(BUS_NAME)
        except OSError as e:
            print(f"voicectl.activation: {BUS_NAME} release skipped "
                  f"({e.__class__.__name__}: {e}) — the broker reclaims "
                  "the name at exit", file=sys.stderr)
        else:
            if released != ReleaseNameReply.RELEASED:
                print(f"voicectl.activation: releasing {BUS_NAME} returned "
                      f"{released}", file=sys.stderr)
        try:
            bus.disconnect()
        except OSError as e:  # already-dead connection: nothing left to do
            print(f"voicectl.activation: disconnect ({e.__class__.__name__}: "
                  f"{e})", file=sys.stderr)


def _make_interface(on_toggle=None) -> "ServiceInterface":
    """The exported object: Toggle() runs the injected handler and replies
    its state line. A handler that raises (a daemon bug, not a refusal —
    press() returns False for that) must not kill the loop thread, so it
    comes back as an error: line and one stderr print, the same
    degrade-never-crash rule as everything else here. Defined on call so
    the module imports cleanly without dbus-fast. The __annotations__
    rewrite is needed because PEP 563 (future annotations) would hand
    dbus-fast the quoted source text of the signature."""

    class VoicectlActivation(ServiceInterface):
        def __init__(self) -> None:
            super().__init__(INTERFACE)

    def Toggle(self) -> "s":  # noqa: N802 - the member name
        if on_toggle is None:
            return ERROR_PREFIX + "no toggle handler wired"
        try:
            return str(on_toggle())
        except Exception as e:
            print(f"voicectl.activation: Toggle handler failed "
                  f"({e.__class__.__name__}: {e})", file=sys.stderr)
            return ERROR_PREFIX + f"{e.__class__.__name__}: {e}"

    Toggle.__annotations__ = {"return": "s"}
    VoicectlActivation.Toggle = method()(Toggle)
    return VoicectlActivation()


async def _toggle_once() -> tuple[int, str]:
    """One Toggle() round trip on the session bus. An absent name is a
    broker ERROR reply (the call never hangs in that case), so the caller
    sees (2, reason) instead of a traceback."""
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    try:
        msg = Message(message_type=MessageType.METHOD_CALL,
                      destination=BUS_NAME, path=OBJECT_PATH,
                      interface=INTERFACE, member=METHOD)
        reply = await bus.call(msg)
    finally:
        try:
            bus.disconnect()
        except OSError:  # one-shot CLI: the process is leaving anyway
            pass
    if reply.message_type != MessageType.METHOD_RETURN:
        why = reply.error_name or "unknown D-Bus error"
        detail = reply.body[0] if reply.body and isinstance(reply.body[0], str) else ""
        return 2, (f"{BUS_NAME} is not answering ({why}"
                   f"{': ' + detail if detail else ''}) — is the voicectl "
                   "daemon running?")
    return 0, str(reply.body[0])


def client_toggle(timeout_s: float = 60.0) -> tuple[int, str]:
    """The `toggle` subcommand's transport (VS-33): (exit code, line).
    Exit 0 = the daemon answered (armed/disarmed/refused are all real
    answers); exit 2 = nothing there to answer (no bus, no name, handler
    timeout) with a visible one-liner — never a traceback. A live-mode
    disarm pastes the final segment before answering, the same synchronous
    stop a physical press pays, so the wait is generous."""
    if _DBUS_IMPORT_ERROR is not None:
        return 2, f"dbus-fast not importable ({_DBUS_IMPORT_ERROR})"
    try:
        return asyncio.run(asyncio.wait_for(_toggle_once(), timeout_s))
    except asyncio.TimeoutError:
        return 2, (f"{BUS_NAME}.{METHOD} did not answer within "
                   f"{timeout_s:.0f} s")
    except Exception as e:  # no session bus, or the broker refused us
        return 2, (f"no session bus or {BUS_NAME} unreachable "
                   f"({e.__class__.__name__}: {e})")
