#!/usr/bin/env python
"""tests/test_activation.py — VS-33 bound activation + VS-38 single toggle
brain, headless proof.

Sections: (1) [ptt].source config reader (default / listener / shortcut /
invalid fails like ptt_mode), (2) the make_toggle adapter — the daemon's
press/release pair plus the session_open predicate (VS-38: the decision
reads live session state, no per-door flag) mapped to
armed/disarmed/refused with each callback fired exactly once (gate parity
is by construction: daemon.py builds ONE make_toggle(press, release,
session_open) and feeds the same sync_toggle wrapper to the activation
Service and the tray — section 2 pins those texts),
(3) the Service handler: a callback that raises yields an error: reply,
never a crash — including a raising session_open predicate (VS-38),
(3b) daemon.build_synced_toggle: after armed -> Ptt engage_session, after
disarmed/refused -> disarm, no listener (shortcut) -> no sync,
(4) shortcut source => the Ptt listener is never
constructed (daemon.build_trigger seam — the AC#2 double-toggle hazard),
(5) the activation module imports no pynput and imports clean headless,
(6) the transport under dbus-run-session: a real Service + real client
calls (raw wire message, then production activation.client_toggle),
replies asserted, state flipping, refusal, error lines and the predicate
raise surviving a live session, plus the `toggle` CLI subcommand's
no-daemon walk (exit 2, visible line, no traceback). Plain script (house
style): PYTHONPATH=src .venv/bin/python tests/test_activation.py, exit 0
+ footer on pass.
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

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


# --- 1. [ptt].source config reader ------------------------------------------

def write_toml(body: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=".toml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    return Path(name)


def t_config():
    check("constant default", activation.DEFAULT_SOURCE == "listener")
    # VS-103 single search-order semantics (config.load_table): an explicit
    # (or $VOICECTL_CONFIG-pointed) file that does not exist is an error;
    # only the repo voicectl.toml fallback is optional.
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
    # invalid: an error naming the key and both legal values, like ptt_mode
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
    # search order (config.load_table): $VOICECTL_CONFIG when no arg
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
    reality bit the closures actually flip: press True = session open
    (reality says open), False = the lockgate refused (VS-13), release
    stops the session — reality clears even when release raises, like a
    teardown that got far enough. session_open mirrors daemon.run()'s
    split: the LiveSession reader gate in live mode, the session dict's
    rec slot in non-live."""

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


def t_adapter():
    d = FakeDaemon()
    toggle = activation.make_toggle(d.press, d.release, d.session_open)
    check("closed + press True -> armed", toggle() == "armed")
    check("press fired exactly once", d.press_calls == 1 and d.release_calls == 0)
    check("second toggle: reality open -> release + disarmed",
          toggle() == "disarmed")
    check("release fired exactly once, press not again",
          d.press_calls == 1 and d.release_calls == 1)
    # ONE brain from reality (VS-38): the bit lives in the fake daemon, so
    # a session the OTHER door (the physical key) opened is stopped by this
    # door too — the old internal flag answered "armed" and no-op'd a
    # release into a session it never opened.
    d.open = True  # pretend the Ptt key opened the session
    check("session opened by the physical door: this toggle reads reality "
          "-> release + disarmed (no second brain)",
          toggle() == "disarmed" and d.release_calls == 2)
    # press() returning False means the gate REFUSED (VS-13) — not "a
    # session closed" — so the reply is the refusal line, never 'disarmed'.
    d.refuse_next = True
    check("refused press -> refused line (press() False = refusal, not "
          "'disarmed' — VS-13 semantics)",
          toggle() == "refused: screen locked")
    check("a refusal opened nothing: next toggle presses again, no release",
          (d.press_calls, d.release_calls) == (2, 2) and toggle() == "armed"
          and (d.press_calls, d.release_calls) == (3, 2))
    # release raising must strand nothing: there is no flag, reality is the
    # state, and the fake's release cleared it before raising — so the next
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
    # Gate parity by construction (AC#1): the daemon injects THIS adapter
    # fed by the daemon's own press/release closures and its own
    # session_open split — the very ones the pynput listener drives — and
    # the tray menu and the D-Bus handler run the SAME wrapper around it.
    # Pinned as text: a refactor wiring something else (or a second
    # make_toggle call site) now fails here.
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

def t_handler_errors():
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
    # values on direct calls (identity.py's void Set is why that never
    # surfaced there), so the raw handler _Method.fn keeps is what unit
    # tests call; the wire path uses the same fn (t_transport asserts the
    # real replies end to end).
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
    # A make_toggle over reality: press_ok opens (predicate flips open),
    # so the second Toggle goes to release — which raises.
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
    # VS-38: the reality predicate itself raising (a daemon bug inside
    # LiveSession/session-dict access) surfaces over the wire as the
    # error: line like any other raise — Toggle() never dies, and no
    # press/release fires for it.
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


def t_synced_toggle():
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
    # [ptt].source "shortcut": no listener at all — the seam no-ops like
    # the VS-13 lambdas, and the reply still passes through.
    st2 = daemon.build_synced_toggle(lambda: "armed", lambda: None)
    check("no Ptt (shortcut source) -> no sync call, reply untouched",
          st2() == "armed")
    # A raising toggle propagates to the door's own catcher with NO gate
    # call: with no definite result there is nothing to sync the gate to.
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

def t_trigger_seam():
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


def t_purity():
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
        boom_open[0] = True                       # the reality predicate raising (VS-38)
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


def t_transport():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        check("dbus-run-session available (/usr/bin/dbus-run-session)", False)
        return
    peer = Path(tempfile.mkdtemp()) / "activation_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k != "DBUS_SESSION_BUS_ADDRESS"}
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, str(peer), str(SRC),
         activation.BUS_NAME, activation.OBJECT_PATH, activation.INTERFACE,
         activation.METHOD],
        capture_output=True, text=True, timeout=90, env=env)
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
    # the CLI walk the card's acceptance names: `toggle` with NO daemon on
    # the bus -> visible error line, exit 2, no traceback
    env2 = dict(env, PYTHONPATH=str(SRC))
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, "-m", "voicectl.daemon",
         "toggle"],
        capture_output=True, text=True, timeout=60, env=env2)
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    check(f"toggle CLI with no daemon -> exit 2 (got {proc.returncode})",
          proc.returncode == 2)
    check("visible one-liner naming the service and the daemon, no traceback",
          "toggle:" in out and "org.voicectl.Activation" in out
          and "Traceback" not in out)


for test in (t_config, t_adapter, t_handler_errors, t_synced_toggle,
             t_trigger_seam, t_purity, t_transport):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
