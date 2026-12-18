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

from linux_voice_access import activation
from linux_voice_access import daemon

SRC = Path(__file__).resolve().parents[1] / "src"
DAEMON_PY = SRC / "linux_voice_access" / "daemon.py"


# --- 1. [ptt].source config reader ------------------------------------------


def write_toml(body: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=".toml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    return Path(name)


def test_ptt_source_defaults_to_listener_and_refuses_illegal_values_naming_the_key_and_legal_values():
    assert activation.DEFAULT_SOURCE == "listener", "constant default"
    # An explicit (or $LINUX_VOICE_ACCESS_CONFIG-pointed) file that does not exist
    # is an error; only the repo linux-voice-access.toml fallback is optional.
    missing = Path(tempfile.mkdtemp()) / "absent.toml"
    try:
        activation.ptt_source(missing)
        raise AssertionError("explicit missing config file raises FileNotFoundError")
    except FileNotFoundError:
        assert True, "explicit missing config file raises FileNotFoundError"
    assert activation.ptt_source(write_toml("[stt]\nengine = 'x'\n")) == "listener", (
        "no [ptt] table -> default listener"
    )
    assert activation.ptt_source(write_toml('[ptt]\nsource = "listener"\n')) == "listener", (
        "[ptt].source listener stays listener"
    )
    assert activation.ptt_source(write_toml('[ptt]\nsource = "shortcut"\n')) == "shortcut", (
        "[ptt].source shortcut reads shortcut"
    )
    try:
        activation.ptt_source(write_toml('[ptt]\nsource = "hold"\n'))
        raise AssertionError("invalid source raises")
    except ValueError as e:
        msg = str(e)
        assert (
            "[ptt].source" in msg and "hold" in msg and "listener" in msg and "shortcut" in msg
        ), "invalid source raises naming key + legal values"
    try:
        activation.ptt_source(write_toml("[ptt]\nsource = 7\n"))
        raise AssertionError("non-string source raises too")
    except ValueError:
        assert True, "non-string source raises too"
    cfg = write_toml('[ptt]\nsource = "shortcut"\n')
    old = os.environ.get("LINUX_VOICE_ACCESS_CONFIG")
    os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(cfg)
    try:
        assert activation.ptt_source() == "shortcut", (
            "LINUX_VOICE_ACCESS_CONFIG consulted when no explicit path"
        )
    finally:
        if old is None:
            del os.environ["LINUX_VOICE_ACCESS_CONFIG"]
        else:
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = old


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
    assert toggle() == "armed", "closed + press True -> armed"
    assert d.press_calls == 1 and d.release_calls == 0, "press fired exactly once"
    assert toggle() == "disarmed", "second toggle: reality open -> release + disarmed"
    assert d.press_calls == 1 and d.release_calls == 1, (
        "release fired exactly once, press not again"
    )
    # The decision reads reality (the fake daemon's bit), not a door-local
    # flag: a session the physical key opened is stopped by this door too.
    d.open = True  # the Ptt key opened the session
    assert toggle() == "disarmed" and d.release_calls == 2, (
        "session opened by the physical door: this toggle reads reality "
        "-> release + disarmed (no second brain)"
    )
    # press() returning False means the gate refused, not that a session
    # closed, so the reply is the refusal line, never 'disarmed'.
    d.refuse_next = True
    assert toggle() == "refused: screen locked", (
        "refused press -> refused line (press() False = refusal, not 'disarmed' — VS-13 semantics)"
    )
    assert (
        (d.press_calls, d.release_calls) == (2, 2)
        and toggle() == "armed"
        and (d.press_calls, d.release_calls) == (3, 2)
    ), "a refusal opened nothing: next toggle presses again, no release"
    # release raising strands nothing: there is no flag, reality is the
    # state, and the fake's release cleared it before raising, so the next
    # toggle opens a fresh session instead of hammering a dead stop.
    d.boom_next = True
    try:
        toggle()
        raise AssertionError("raising release propagates to the Service wrapper")
    except RuntimeError:
        pass
    assert (d.press_calls, d.release_calls) == (3, 3) and toggle() == "armed", (
        "no flag to strand: next toggle re-reads reality -> presses again, no stranding in stop"
    )
    # Gate parity by construction: the daemon injects ONE adapter built
    # from its own press/release closures and its own session_open split,
    # and the tray menu and the D-Bus handler run the same wrapper around
    # it. Pinned as text: wiring a different call site fails here.
    dtxt = DAEMON_PY.read_text(encoding="utf-8")
    assert (
        "activation.make_toggle(press, release, session_open)" in dtxt
        and dtxt.count("activation.make_toggle(") == 1
    ), (
        "daemon.py builds the ONE toggle brain from the listener's own "
        "closures + the reality predicate, at exactly one call site"
    )
    assert (
        'sync_toggle = build_synced_toggle(toggle, lambda: parts.get("ptt"))' in dtxt
        and "on_toggle=sync_toggle" in dtxt
        and "_start_tray(TRAY_NAME, on_kill, sync_toggle)" in dtxt
    ), (
        "both doors take the same sync_toggle object (tray menu + "
        "activation Service, wrapped by the tested seam)"
    )
    assert "ptt = build_trigger(args, press, release)" in dtxt, (
        "run() builds the physical trigger through the tested seam"
    )


# --- 3. Service handler: raises become an error: reply, never a crash ------


def test_every_raise_inside_the_toggle_handler_becomes_an_error_reply_instead_of_a_crash():
    if activation._dbus_import_error is not None:  # pragma: no cover
        raise AssertionError("dbus-fast importable")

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
    meta = type(activation._make_interface(boom)).Toggle.__dict__["__DBUS_METHOD"]
    iface = activation._make_interface(boom)
    assert meta.fn(iface).startswith("error: RuntimeError:"), (
        "callback raise -> error: reply with the exception class, no propagation"
    )
    assert meta.out_signature == "s", "exported out signature is the string the client reads"
    iface0 = activation._make_interface(None)
    assert type(iface0).Toggle.__dict__["__DBUS_METHOD"].fn(iface0).startswith("error: "), (
        "no handler wired -> error: reply, not AttributeError"
    )
    # press_ok opens (the predicate flips open), so the second Toggle
    # reaches release, which raises.
    open_state = {"open": False}

    def press_ok() -> bool:
        open_state["open"] = True
        return True

    def is_open() -> bool:
        return open_state["open"]

    iface2 = activation._make_interface(activation.make_toggle(press_ok, boom_release, is_open))
    meta2 = type(iface2).Toggle.__dict__["__DBUS_METHOD"]
    assert meta2.fn(iface2) == "armed", "armed before the storm"
    assert meta2.fn(iface2).startswith("error: RuntimeError: release exploded"), (
        "raising release -> error: reply (make_toggle propagates, Toggle catches)"
    )
    iface3 = activation._make_interface(boom_toggle)
    assert (
        type(iface3).Toggle.__dict__["__DBUS_METHOD"].fn(iface3)
        == "error: RuntimeError: toggle exploded"
    ), "raising toggle() -> error: reply"
    # A raising session_open predicate (a daemon bug inside the state
    # access) surfaces as the error: reply like any other raise; Toggle
    # never dies and no press/release fires for it.
    iface4 = activation._make_interface(activation.make_toggle(press_ok, boom_release, boom_open))
    assert (
        type(iface4).Toggle.__dict__["__DBUS_METHOD"].fn(iface4)
        == "error: RuntimeError: session_open exploded"
    ), (
        "raising session_open -> error: reply (the predicate is part of "
        "the brain; Service catches its raise)"
    )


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
    assert st() == "armed" and ptt.calls == ["engage"], (
        "armed toggle -> engage_session (the key's next press is the stop)"
    )
    assert st() == "disarmed" and ptt.calls == ["engage", "disarm"], "disarmed toggle -> disarm"
    assert st() == "refused: screen locked" and ptt.calls == ["engage", "disarm", "disarm"], (
        "refused toggle -> disarm too (the gate must not sit armed)"
    )
    # With source "shortcut" there is no listener at all; the seam no-ops
    # and the reply still passes through.
    st2 = daemon.build_synced_toggle(lambda: "armed", lambda: None)
    assert st2() == "armed", "no Ptt (shortcut source) -> no sync call, reply untouched"
    # A raising toggle propagates to the door's own catcher with no gate
    # call: with no definite result there is nothing to sync.
    ptt2 = FakePtt()

    def boom_toggle() -> str:
        raise RuntimeError("toggle exploded")

    st3 = daemon.build_synced_toggle(boom_toggle, lambda: ptt2)
    try:
        st3()
        raise AssertionError("raising toggle propagates instead of syncing a guess")
    except RuntimeError:
        pass
    assert ptt2.calls == [], "raising toggle: no gate call, no swallowed crash"


# --- 4. shortcut source => no listener built at all (AC#2) ------------------


def test_build_trigger_returns_no_physical_key_for_the_shortcut_source_and_a_ptt_for_the_listener_source():
    def noop() -> bool:
        return True

    t = daemon.build_trigger(SimpleNamespace(ptt_source="shortcut", key="pause"), noop, noop)
    assert t is None, (
        "[ptt].source shortcut -> build_trigger returns None (the Ptt is "
        "never constructed — one press, exactly one toggle)"
    )
    t = daemon.build_trigger(SimpleNamespace(ptt_source="listener", key="f13"), noop, noop)
    assert isinstance(t, daemon.Ptt) and t.key_name == "f13", (
        "listener -> the Ptt is built (not started; pynput stays lazy)"
    )
    t = daemon.build_trigger(SimpleNamespace(key="pause"), noop, noop)
    assert isinstance(t, daemon.Ptt) and t.key_name == "pause", (
        "hand-built Namespace without ptt_source defaults to listener"
    )


# --- 5. pynput purity + headless import -------------------------------------

IMPORT_RE = re.compile(r"^\s*(from|import)\s+\S*(pynput|linux-voice-access\.ptt|\.ptt)\b", re.MULTILINE)


def test_importing_activation_without_display_or_bus_never_touches_pynput():
    src = (SRC / "linux_voice_access" / "activation.py").read_text(encoding="utf-8")
    assert IMPORT_RE.search(src) is None, (
        "activation.py imports nothing from pynput or linux_voice_access.ptt"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("DISPLAY", "WAYLAND_DISPLAY") and k != "DBUS_SESSION_BUS_ADDRESS"
    }
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(SRC)!r}); import linux_voice_access.activation",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    assert proc.returncode == 0 and "Traceback" not in proc.stderr, (
        f"import linux_voice_access.activation works with no DISPLAY and no bus (rc {proc.returncode})"
    )


# --- 6. transport under dbus-run-session ------------------------------------

PEER = r'''
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import linux_voice_access.activation as activation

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
    return {k: v for k, v in os.environ.items() if k != "DBUS_SESSION_BUS_ADDRESS"}


def test_the_service_answers_the_stored_qdbus_call_over_a_live_bus_and_survives_every_raise():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        raise AssertionError("dbus-run-session available (/usr/bin/dbus-run-session)")
    peer = Path(tempfile.mkdtemp()) / "activation_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    proc = subprocess.run(
        [
            dbus_run_session,
            "--",
            sys.executable,
            str(peer),
            str(SRC),
            activation.BUS_NAME,
            activation.OBJECT_PATH,
            activation.INTERFACE,
            activation.METHOD,
        ],
        capture_output=True,
        text=True,
        timeout=90,
        env=session_bus_env(),
    )
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    assert proc.returncode == 0 and "PEER OK" in out, (
        f"peer served Toggle over dbus-run-session (rc {proc.returncode})"
    )
    assert "PEER raw='armed'" in out and "presses=5 releases=4" in out, (
        "raw wire call (the stored qdbus line) replies 'armed', callback fired exactly once"
    )
    assert (
        "'disarmed'" in out
        and "'refused: screen locked'" in out
        and "error: RuntimeError: boom" in out
    ), "client flips state every Toggle: armed/disarmed/armed..."
    assert "error: RuntimeError: session_open exploded" in out and "(0, 'disarmed')]" in out, (
        "raising session_open predicate -> error: reply over the live "
        "bus, service still answers the next Toggle (VS-38)"
    )


def test_the_toggle_cli_exits_2_with_a_visible_error_when_no_daemon_owns_the_bus():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        raise RuntimeError("dbus-run-session is not installed")
    env = dict(session_bus_env(), PYTHONPATH=str(SRC))
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, "-m", "linux_voice_access.daemon", "toggle"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    assert proc.returncode == 2, f"toggle CLI with no daemon -> exit 2 (got {proc.returncode})"
    assert "toggle:" in out and "org.linuxvoiceaccess.Activation" in out and "Traceback" not in out, (
        "visible one-liner naming the service and the daemon, no traceback"
    )
