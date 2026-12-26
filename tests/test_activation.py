#!/usr/bin/env python
"""Bound activation and the single toggle brain: adapter, handler, wire.

Run: python tests/test_activation.py (fake daemon; transport under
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import activation, daemon, events

SRC = Path(__file__).resolve().parents[1] / "src"
DAEMON_PY = SRC / "linux_voice_access" / "daemon.py"


# --- 1. make_toggle: the daemon's press/release pair as Toggle -------------


class FakeDaemon:
    """press/release pair with call counters and one-shot flags, plus the
    reality bit the closures flip: press True = session open, False = the
    lockgate refused; release stops the session, and reality clears even
    when release raises, like a teardown that got far enough. session_open
    mirrors daemon.run(): the LiveSession reader gate."""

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
    # flag: a session another door opened is stopped by this door too.
    d.open = True  # another door opened the session
    assert toggle() == "disarmed" and d.release_calls == 2, (
        "session opened by another door: this toggle reads reality "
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
        "daemon.py builds the ONE toggle brain from its own "
        "closures + the reality predicate, at exactly one call site"
    )
    assert (
        "_start_tray(TRAY_NAME, on_kill, toggle)" in dtxt
        and "activation.Service(on_toggle=toggle)" in dtxt
    ), "both doors take the same toggle object (tray menu + activation Service)"


# --- 2. the lane's state stream: the Toggle answer and the next read -------


def test_a_toggle_answer_moves_the_state_stream_so_the_next_toggle_never_double_presses():
    class FakeLive:
        def __init__(self) -> None:
            self.press_calls = 0
            self.release_calls = 0
            self.refuse = False

        def press(self) -> bool:
            self.press_calls += 1
            return not self.refuse

        def release(self) -> None:
            self.release_calls += 1

    # The drill shape: unlock, Toggle arms ("armed"), the very next Toggle
    # disarms. The claim must move events.activation_changed on the lane's
    # own frame, together with the reply line the door answers with — a
    # truth visible only after a pump catch-up lets the door's session_open
    # read the pre-claim state and the second Toggle presses the
    # already-armed session: "armed" twice where "armed" then "disarmed"
    # belongs.
    events.seed(events.ActivationChanged(value="off"))
    live = FakeLive()
    action, session_open = daemon.make_activation_lane({"live": live}, hotword_enabled=False)
    toggle = activation.make_toggle(
        lambda: action(events.IntentAction.WAKE) == activation.ARMED,
        lambda: action(events.IntentAction.RELEASE),
        session_open,
    )
    assert toggle() == activation.ARMED
    assert session_open(), (
        "the reply line is only true once the door's predicate agrees: "
        "the claim moves the stream as it is made, not after a pump catch-up"
    )
    assert toggle() == activation.DISARMED
    assert not session_open() and (live.press_calls, live.release_calls) == (1, 1), (
        "with the hotword lane off, a release closes the session outright"
    )

    # With the hotword lane on, releasing while listening closes only the
    # routing gate: the stream answers asleep, the capture survives for
    # the wake phrase, and the next toggle wakes (presses), not releases.
    hot = FakeLive()
    hot_action, hot_open = daemon.make_activation_lane({"live": hot}, hotword_enabled=True)
    assert hot_action(events.IntentAction.WAKE) == activation.ARMED
    assert hot_action(events.IntentAction.RELEASE) == activation.DISARMED
    assert not hot_open() and hot.release_calls == 0

    # A refused WAKE records nothing: the reply says refused, the stream
    # stays closed, and the next Toggle presses again.
    events.seed(events.ActivationChanged(value="off"))
    refused = FakeLive()
    refused.refuse = True
    refused_action, refused_open = daemon.make_activation_lane(
        {"live": refused}, hotword_enabled=False
    )
    assert refused_action(events.IntentAction.WAKE) == activation.REFUSED
    assert not refused_open(), "a refused press records nothing"
    # A press that raced the kill switch refuses the same way.
    killed_action, killed_open = daemon.make_activation_lane(
        {"live": FakeLive(), "killed": True}, hotword_enabled=True
    )
    assert killed_action(events.IntentAction.WAKE) == activation.REFUSED
    assert not killed_open()
    # The transitions rode the real bus, so the published states sit in the
    # state kind for every later subscriber: close the loop back to "off"
    # and let it land before the next test reads the bus.
    rest_action, rest_open = daemon.make_activation_lane(
        {"live": FakeLive()}, hotword_enabled=False
    )
    assert rest_action(events.IntentAction.RELEASE) == activation.DISARMED
    assert not rest_open()
    events.drain()  # let the published transitions settle before the next test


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


# --- 4. pynput purity + headless import -------------------------------------

IMPORT_RE = re.compile(r"^\s*(from|import)\s+\S*pynput\b", re.MULTILINE)


def test_importing_activation_without_display_or_bus_never_touches_pynput():
    src = (SRC / "linux_voice_access" / "activation.py").read_text(encoding="utf-8")
    assert IMPORT_RE.search(src) is None, "activation.py imports nothing from pynput"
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


# --- 5. transport under dbus-run-session ---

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
    assert (
        "toggle:" in out and "org.linuxvoiceaccess.Activation" in out and "Traceback" not in out
    ), "visible one-liner naming the service and the daemon, no traceback"
