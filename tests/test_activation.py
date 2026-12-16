#!/usr/bin/env python
"""Bound activation and the single toggle brain: adapter, handler, wire.

Run: python tests/test_activation.py (fake daemon/ptt; transport under
dbus-run-session).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.activation as activation
import voicectl.daemon as daemon

SRC = Path(__file__).resolve().parents[1] / "src"
DAEMON_PY = SRC / "voicectl" / "daemon.py"

from _support import check, summary  # noqa: E402


# --- 1. [ptt].source config reader ------------------------------------------

def write_toml(body: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=".toml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    return Path(name)


def test_ptt_source_defaults_to_listener_and_refuses_illegal_values_naming_the_key_and_legal_values():
    check("constant default", activation.DEFAULT_SOURCE == "listener")
    # An explicit (or $VOICECTL_CONFIG-pointed) file that does not exist
    # is an error; only the repo voicectl.toml fallback is optional.
    missing = Path(tempfile.mkdtemp()) / "absent.toml"
    try:
        activation.ptt_source(missing)
        check("explicit missing config file raises FileNotFoundError", False)
    except FileNotFoundError:
        check("explicit missing config file raises FileNotFoundError", True)
    check("no [ptt] table -> default listener",
          activation.ptt_source(write_toml("[stt]\nengine = 'x'\n"))
          == "listener")
    check("[ptt].source listener stays listener",
          activation.ptt_source(write_toml('[ptt]\nsource = "listener"\n'))
          == "listener")
    check("[ptt].source shortcut reads shortcut",
          activation.ptt_source(write_toml('[ptt]\nsource = "shortcut"\n'))
          == "shortcut")
    try:
        activation.ptt_source(write_toml('[ptt]\nsource = "hold"\n'))
        check("invalid source raises", False)
    except ValueError as e:
        msg = str(e)
        check("invalid source raises naming key + legal values",
              "[ptt].source" in msg and "hold" in msg
              and "listener" in msg and "shortcut" in msg)
    try:
        activation.ptt_source(write_toml("[ptt]\nsource = 7\n"))
        check("non-string source raises too", False)
    except ValueError:
        check("non-string source raises too", True)
    cfg = write_toml('[ptt]\nsource = "shortcut"\n')
    old = os.environ.get("VOICECTL_CONFIG")
    os.environ["VOICECTL_CONFIG"] = str(cfg)
    try:
        check("VOICECTL_CONFIG consulted when no explicit path",
              activation.ptt_source() == "shortcut")
    finally:
        if old is None:
            del os.environ["VOICECTL_CONFIG"]
        else:
            os.environ["VOICECTL_CONFIG"] = old


# --- 2. make_toggle: the daemon's press/release pair as Toggle -------------

class FakeDaemon:
    """press/release pair with call counters and one-shot flags, plus the
    reality bit the closures flip: press True = session open, False = the
    lockgate refused; release stops the session, and reality clears even
    when release raises, like a teardown that got far enough. session_open
    mirrors daemon.run(): the LiveSession reader gate in live mode, the
    session dict's rec slot otherwise."""

    def __init__(self) -> None:
        self.press_calls = 0
        self.release_calls = 0
        self.refuse_next = False
        self.boom_next = False
        self.open = False

    def press(self) -> bool:
        self.press_calls += 1
        refuse, self.refuse_next = self.refuse_next, False
        if refuse:
            return False
        self.open = True
        return True

    def release(self) -> None:
        self.release_calls += 1
        self.open = False
        if self.boom_next:
            self.boom_next = False
            raise RuntimeError("boom")

    def session_open(self) -> bool:
        return self.open


def test_the_toggle_brain_presses_and_releases_by_reading_reality_so_every_door_shares_one_state():
    d = FakeDaemon()
    toggle = activation.make_toggle(d.press, d.release, d.session_open)
    check("closed + press True -> armed", toggle() == "armed")
    check("press fired exactly once", d.press_calls == 1 and d.release_calls == 0)
    check("second toggle: reality open -> release + disarmed",
          toggle() == "disarmed")
    check("release fired exactly once, press not again",
          d.press_calls == 1 and d.release_calls == 1)
    # The decision reads reality (the fake daemon's bit), not a door-local
    # flag: a session the physical key opened is stopped by this door too.
    d.open = True  # the Ptt key opened the session
    check("session opened by the physical door: this toggle reads reality "
          "-> release + disarmed (no second brain)",
          toggle() == "disarmed" and d.release_calls == 2)
    # press() returning False means the gate refused, not that a session
    # closed, so the reply is the refusal line, never 'disarmed'.
    d.refuse_next = True
    check("refused press -> refused line (press() False = refusal, not "
          "'disarmed' — VS-13 semantics)",
          toggle() == "refused: screen locked")
    check("a refusal opened nothing: next toggle presses again, no release",
          (d.press_calls, d.release_calls) == (2, 2) and toggle() == "armed"
          and (d.press_calls, d.release_calls) == (3, 2))
    # release raising strands nothing: there is no flag, reality is the
    # state, and the fake's release cleared it before raising, so the next
    # toggle opens a fresh session instead of hammering a dead stop.
    d.boom_next = True
    try:
        toggle()
        check("raising release propagates to the Service wrapper", False)
    except RuntimeError:
        pass
    check("no flag to strand: next toggle re-reads reality -> presses "
          "again, no stranding in stop",
          (d.press_calls, d.release_calls) == (3, 3) and toggle() == "armed")
    # Gate parity by construction: the daemon injects ONE adapter built
    # from its own press/release closures and its own session_open split,
    # and the tray menu and the D-Bus handler run the same wrapper around
    # it. Pinned as text: wiring a different call site fails here.
    dtxt = DAEMON_PY.read_text(encoding="utf-8")
    check("daemon.py builds the ONE toggle brain from the listener's own "
          "closures + the reality predicate, at exactly one call site",
          "activation.make_toggle(press, release, session_open)" in dtxt
          and dtxt.count("activation.make_toggle(") == 1)
    check("both doors take the same sync_toggle object (tray menu + "
          "activation Service, wrapped by the tested seam)",
          'sync_toggle = build_synced_toggle(toggle, lambda: parts.get("ptt"))' in dtxt
          and "on_toggle=sync_toggle" in dtxt
          and "_start_tray(TRAY_NAME, on_kill, sync_toggle)" in dtxt)
    check("run() builds the physical trigger through the tested seam",
          "ptt = build_trigger(args, press, release)" in dtxt)


# --- 3. Service handler: raises become an error: reply, never a crash ------

def test_every_raise_inside_the_toggle_handler_becomes_an_error_reply_instead_of_a_crash():
    if activation._DBUS_IMPORT_ERROR is not None:  # pragma: no cover
        check("dbus-fast importable", False)
        return

    def boom() -> str:
        raise RuntimeError("handler exploded")

    def boom_release() -> None:
        raise RuntimeError("release exploded")

    def boom_toggle() -> str:
        raise RuntimeError("toggle exploded")

    def boom_open() -> bool:
        raise RuntimeError("session_open exploded")

    # The @method wrapper dbus_fast puts on the class discards return
    # values on direct calls, so unit tests call the raw handler
    # _Method.fn; the wire path (test_the_service_answers_the_stored_qdbus_call_over_a_live_bus_and_survives_every_raise) asserts the real replies
    # end to end.
    meta = type(activation._make_interface(boom)).Toggle.__dict__[
        "__DBUS_METHOD"]
    iface = activation._make_interface(boom)
    check("callback raise -> error: reply with the exception class, no "
          "propagation",
          meta.fn(iface).startswith("error: RuntimeError:"))
    check("exported out signature is the string the client reads",
          meta.out_signature == "s")
    iface0 = activation._make_interface(None)
    check("no handler wired -> error: reply, not AttributeError",
          type(iface0).Toggle.__dict__["__DBUS_METHOD"].fn(iface0)
          .startswith("error: "))
    # press_ok opens (the predicate flips open), so the second Toggle
    # reaches release, which raises.
    open_state = {"open": False}

    def press_ok() -> bool:
        open_state["open"] = True
        return True

    def is_open() -> bool:
        return open_state["open"]

    iface2 = activation._make_interface(
        activation.make_toggle(press_ok, boom_release, is_open))
    meta2 = type(iface2).Toggle.__dict__["__DBUS_METHOD"]
    check("armed before the storm", meta2.fn(iface2) == "armed")
    check("raising release -> error: reply (make_toggle propagates, "
          "Toggle catches)",
          meta2.fn(iface2).startswith("error: RuntimeError: release exploded"))
    iface3 = activation._make_interface(boom_toggle)
    check("raising toggle() -> error: reply",
          type(iface3).Toggle.__dict__["__DBUS_METHOD"].fn(iface3)
          == "error: RuntimeError: toggle exploded")
    # A raising session_open predicate (a daemon bug inside the state
    # access) surfaces as the error: reply like any other raise; Toggle
    # never dies and no press/release fires for it.
    iface4 = activation._make_interface(
        activation.make_toggle(press_ok, boom_release, boom_open))
    check("raising session_open -> error: reply (the predicate is part of "
          "the brain; Service catches its raise)",
          type(iface4).Toggle.__dict__["__DBUS_METHOD"].fn(iface4)
          == "error: RuntimeError: session_open exploded")


# --- 3b. build_synced_toggle: every non-physical toggle keeps the gate ---

class FakePtt:
    """Records the two gate seams, the way Ptt flips _active."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def engage_session(self) -> None:
        self.calls.append("engage")

    def disarm(self) -> None:
        self.calls.append("disarm")


def test_the_synced_toggle_engages_the_physical_gate_on_armed_and_disarms_it_on_disarmed_or_refused():
    ptt = FakePtt()
    results = iter([activation.ARMED, activation.DISARMED, activation.REFUSED])
    st = daemon.build_synced_toggle(lambda: next(results), lambda: ptt)
    check("armed toggle -> engage_session (the key's next press is the stop)",
          st() == "armed" and ptt.calls == ["engage"])
    check("disarmed toggle -> disarm",
          st() == "disarmed" and ptt.calls == ["engage", "disarm"])
    check("refused toggle -> disarm too (the gate must not sit armed)",
          st() == "refused: screen locked"
          and ptt.calls == ["engage", "disarm", "disarm"])
    # With source "shortcut" there is no listener at all; the seam no-ops
    # and the reply still passes through.
    st2 = daemon.build_synced_toggle(lambda: "armed", lambda: None)
    check("no Ptt (shortcut source) -> no sync call, reply untouched",
          st2() == "armed")
    # A raising toggle propagates to the door's own catcher with no gate
    # call: with no definite result there is nothing to sync.
    ptt2 = FakePtt()

    def boom_toggle() -> str:
        raise RuntimeError("toggle exploded")

    st3 = daemon.build_synced_toggle(boom_toggle, lambda: ptt2)
    try:
        st3()
        check("raising toggle propagates instead of syncing a guess", False)
    except RuntimeError:
        pass
    check("raising toggle: no gate call, no swallowed crash",
          ptt2.calls == [])


# --- 4. shortcut source => no listener built at all (AC#2) ------------------

def test_build_trigger_returns_no_physical_key_for_the_shortcut_source_and_a_ptt_for_the_listener_source():
    d = FakeDaemon()

    def noop() -> bool:
        return True

    t = daemon.build_trigger(SimpleNamespace(ptt_source="shortcut",
                                             key="pause"), noop, noop)
    check("[ptt].source shortcut -> build_trigger returns None (the Ptt is "
          "never constructed — one press, exactly one toggle)", t is None)
    t = daemon.build_trigger(SimpleNamespace(ptt_source="listener",
                                             key="f13"), noop, noop)
    check("listener -> the Ptt is built (not started; pynput stays lazy)",
          isinstance(t, daemon.Ptt) and t.key_name == "f13")
    t = daemon.build_trigger(SimpleNamespace(key="pause"), noop, noop)
    check("hand-built Namespace without ptt_source defaults to listener",
          isinstance(t, daemon.Ptt) and t.key_name == "pause")


# --- 5. pynput purity + headless import -------------------------------------

IMPORT_RE = re.compile(r"^\s*(from|import)\s+\S*(pynput|voicectl\.ptt|\.ptt)\b",
                       re.MULTILINE)


def test_importing_activation_without_display_or_bus_never_touches_pynput():
    src = (SRC / "voicectl" / "activation.py").read_text(encoding="utf-8")
    check("activation.py imports nothing from pynput or voicectl.ptt",
          IMPORT_RE.search(src) is None)
    env = {k: v for k, v in os.environ.items()
           if k not in ("DISPLAY", "WAYLAND_DISPLAY") and k != "DBUS_SESSION_BUS_ADDRESS"}
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; from pathlib import Path; "
         "sys.path.insert(0, %r); import voicectl.activation" % str(SRC)],
        capture_output=True, text=True, timeout=60, env=env)
    check("import voicectl.activation works with no DISPLAY and no bus "
          f"(rc {proc.returncode})",
          proc.returncode == 0 and "Traceback" not in proc.stderr)


# --- 6. transport under dbus-run-session ------------------------------------

PEER = r'''
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import voicectl.activation as activation

SVC, PATH, IFACE, MEMBER = sys.argv[2:6]

state = {"open": False}
press_calls = [0]
release_calls = [0]
refuse = [False]
boom = [False]
boom_open = [False]


def press():
    press_calls[0] += 1
    refuse_now, refuse[0] = refuse[0], False
    if refuse_now:
        return False
    state["open"] = True
    return True


def release():
    release_calls[0] += 1
    state["open"] = False
    if boom[0]:
        boom[0] = False
        raise RuntimeError("boom")


def session_open():
    if boom_open[0]:
        boom_open[0] = False
        raise RuntimeError("session_open exploded")
    return state["open"]


async def raw_toggle_from_shortcut_runner():
    """Issue EXACTLY the call the stored qdbus line turns into: a method
    call Toggle() with no arguments on SVC/PATH/IFACE/MEMBER."""
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    msg = Message(message_type=MessageType.METHOD_CALL, destination=SVC,
                  path=PATH, interface=IFACE, member=MEMBER)
    reply = await bus.call(msg)
    await asyncio.sleep(0.05)
    bus.disconnect()
    assert reply.message_type == MessageType.METHOD_RETURN, reply
    return reply.body[0]


def main():
    svc = activation.Service(on_toggle=activation.make_toggle(press, release, session_open))
    err = svc.start()
    if err:
        print(f"PEER FAIL: service start: {err}")
        return 1
    try:
        r1 = asyncio.run(raw_toggle_from_shortcut_runner())
        r2 = activation.client_toggle()          # the production client
        r3 = activation.client_toggle()
        r4 = activation.client_toggle()
        refuse[0] = True
        r5 = activation.client_toggle()
        r6 = activation.client_toggle()
        boom[0] = True                            # release() raising
        r7 = activation.client_toggle()
        r8 = activation.client_toggle()           # still alive after the error
        boom_open[0] = True                       # the reality predicate raising
        r9 = activation.client_toggle()
        r10 = activation.client_toggle()          # predicate alive: open -> stop
    finally:
        svc.stop()
    ok = (
        r1 == "armed"
        and r2 == (0, "disarmed")
        and r3 == (0, "armed")
        and r4 == (0, "disarmed")
        and r5 == (0, "refused: screen locked")
        and r6 == (0, "armed")
        and r7[0] == 0 and r7[1].startswith("error: RuntimeError: boom")
        and r8 == (0, "armed")
        and r9 == (0, "error: RuntimeError: session_open exploded")
        and r10 == (0, "disarmed")
        # each Toggle fired exactly one callback: 5 presses (r1, r3, r5
        # the refused attempt, r6, r8), 4 releases (r2, r4, r7 raising,
        # r10); r9 fired neither — the predicate raise precedes both
        and press_calls[0] == 5 and release_calls[0] == 4
    )
    print(f"PEER raw={r1!r} seq={[r2, r3, r4, r5, r6, r7, r8, r9, r10]} "
          f"presses={press_calls[0]} releases={release_calls[0]}")
    print("PEER OK" if ok else "PEER FAIL: replies/counts off")
    return 0 if ok else 1


sys.exit(main())
'''


def session_bus_env() -> dict[str, str]:
    """The parent environment minus the inherited session bus: each run
    below gets a private bus from dbus-run-session."""
    return {k: v for k, v in os.environ.items()
            if k != "DBUS_SESSION_BUS_ADDRESS"}


def test_the_service_answers_the_stored_qdbus_call_over_a_live_bus_and_survives_every_raise():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        check("dbus-run-session available (/usr/bin/dbus-run-session)", False)
        return
    peer = Path(tempfile.mkdtemp()) / "activation_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, str(peer), str(SRC),
         activation.BUS_NAME, activation.OBJECT_PATH, activation.INTERFACE,
         activation.METHOD],
        capture_output=True, text=True, timeout=90, env=session_bus_env())
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    check(f"peer served Toggle over dbus-run-session (rc {proc.returncode})",
          proc.returncode == 0 and "PEER OK" in out)
    check("raw wire call (the stored qdbus line) replies 'armed', callback "
          "fired exactly once", "PEER raw='armed'" in out
          and "presses=5 releases=4" in out)
    check("client flips state every Toggle: armed/disarmed/armed...",
          "'disarmed'" in out and "'refused: screen locked'" in out
          and "error: RuntimeError: boom" in out)
    check("raising session_open predicate -> error: reply over the live "
          "bus, service still answers the next Toggle (VS-38)",
          "error: RuntimeError: session_open exploded" in out
          and "(0, 'disarmed')]" in out)


def test_the_toggle_cli_exits_2_with_a_visible_error_when_no_daemon_owns_the_bus():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        raise RuntimeError("dbus-run-session is not installed")
    env = dict(session_bus_env(), PYTHONPATH=str(SRC))
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, "-m", "voicectl.daemon",
         "toggle"],
        capture_output=True, text=True, timeout=60, env=env)
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    check(f"toggle CLI with no daemon -> exit 2 (got {proc.returncode})",
          proc.returncode == 2)
    check("visible one-liner naming the service and the daemon, no traceback",
          "toggle:" in out and "org.voicectl.Activation" in out
          and "Traceback" not in out)


for test in (test_ptt_source_defaults_to_listener_and_refuses_illegal_values_naming_the_key_and_legal_values,
             test_the_toggle_brain_presses_and_releases_by_reading_reality_so_every_door_shares_one_state,
             test_every_raise_inside_the_toggle_handler_becomes_an_error_reply_instead_of_a_crash,
             test_the_synced_toggle_engages_the_physical_gate_on_armed_and_disarms_it_on_disarmed_or_refused,
             test_build_trigger_returns_no_physical_key_for_the_shortcut_source_and_a_ptt_for_the_listener_source,
             test_importing_activation_without_display_or_bus_never_touches_pynput,
             test_the_service_answers_the_stored_qdbus_call_over_a_live_bus_and_survives_every_raise,
             test_the_toggle_cli_exits_2_with_a_visible_error_when_no_daemon_owns_the_bus):
    print(f"--- {test.__name__}")
    test()

print()
summary()
