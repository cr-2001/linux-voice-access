#!/usr/bin/env python
"""Session-bus status API: snapshot, signals, self-report, never-crash.

Run: python tests/test_statusbus.py (fake loop/timer/clock for the lane
logic; the live transport runs under dbus-run-session).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import statusbus, tray

SRC = Path(__file__).resolve().parents[1] / "src"


class FakeTimer:
    """The watchdog seam: no thread, and the test decides when the timeout
    expires."""

    created: ClassVar[list[FakeTimer]] = []

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action
        self.cancelled = False
        self.started = False
        FakeTimer.created.append(self)

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if not self.cancelled:
            self.action()


class FakeLoop:
    """Runs every call_soon_threadsafe hand-off synchronously — the shape
    of an idle loop thread from the caller's side."""

    def call_soon_threadsafe(self, callback, *args) -> None:
        callback(*args)


class ClosedLoop(FakeLoop):
    """The loop closed under the publisher (stop in flight, service thread
    gone): the exact RuntimeError asyncio raises there."""

    def call_soon_threadsafe(self, callback, *args) -> None:
        raise RuntimeError("Event loop is closed")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_service() -> tuple[statusbus.Service, list[str], Clock]:
    """A Service wired for the emit pipeline without a broker: a fake loop
    and a declared (never-exported) interface, so every step up to the bus
    socket runs. (test_the_service_publishes_all_three_signals... covers
    the socket itself.)"""
    FakeTimer.created = []
    logs: list[str] = []
    clock = Clock()
    service = statusbus.Service(log=logs.append, clock=clock, timer_factory=FakeTimer)
    service._loop = FakeLoop()
    service._interface = statusbus._make_interface(service.snapshot)
    return service, logs, clock


# --- snapshot and the interface contract --------------------------------------


def test_the_snapshot_starts_at_the_resting_state_and_reflects_every_published_transition():
    service, logs, _clock = make_service()
    assert service.snapshot() == ("idle", "default", "", ""), (
        "a daemon start is idle, in default mode, with no segment yet"
    )
    service.capture_state_changed("rec")
    service.mode_changed("command")
    service.segment_shown("page down", "command")
    assert service.snapshot() == ("rec", "command", "page down", "command"), (
        "GetStatus answers the latest of every transition"
    )
    assert tuple(tray._STATES) == statusbus.CAPTURE_STATES, (
        "the capture-state vocabulary IS the tray's own state names"
    )
    assert "page down" not in " | ".join(logs), "publishing logs no segment text"


def test_the_interface_answers_get_status_with_four_strings_and_declares_the_three_signal_signatures():
    interface = statusbus._make_interface(
        lambda: ("think", "dictation", "hello there", "dictation")
    )
    meta = type(interface).GetStatus.__dict__["__DBUS_METHOD"]
    assert meta.out_signature == "ssss", "GetStatus answers four strings"
    assert tuple(meta.fn(interface)) == ("think", "dictation", "hello there", "dictation"), (
        "the answer is the snapshot in contract order"
    )
    declared = {
        statusbus.SIGNAL_CAPTURE_STATE: "s",
        statusbus.SIGNAL_MODE: "s",
        statusbus.SIGNAL_SEGMENT: "ss",
    }
    for member, signature in declared.items():
        signal = type(interface).__dict__[member].__dict__["__DBUS_SIGNAL"]
        assert signal.signature == signature, f"{member} carries {signature}"


# --- the self-report lines ------------------------------------------------------


def test_the_lane_logs_the_first_signal_sent_exactly_once_and_names_only_the_member():
    service, logs, _clock = make_service()
    service.capture_state_changed("rec")
    service.mode_changed("command")
    service.segment_shown("page down", "command")
    firsts = [line for line in logs if "first signal sent" in line]
    assert firsts == ["first signal sent: CaptureStateChanged"], (
        "one line, the first member only — no payload words"
    )


def test_the_silence_watchdog_names_a_stalled_mic_live_streak_once_and_rearms_on_the_next_signal():
    service, logs, clock = make_service()
    service.capture_state_changed("idle")
    assert FakeTimer.created == [], "a publish with the mic at rest arms no watchdog"
    service.capture_state_changed("rec")
    assert len(FakeTimer.created) == 1 and FakeTimer.created[0].started, (
        "the mic-live publish arms the watchdog"
    )
    timer = FakeTimer.created[0]
    assert timer.interval == statusbus.NO_EVENT_TIMEOUT_S, "the window is the contract constant"
    timer.fire()
    assert not any("no status signal" in line for line in logs), (
        "a watchdog that fires before the window elapsed names nothing"
    )
    clock.advance(statusbus.NO_EVENT_TIMEOUT_S + 1.0)
    timer.fire()
    silent = [line for line in logs if "no status signal" in line]
    assert len(silent) == 1 and "rec" in silent[0], (
        "the stalled armed streak names itself exactly once, state and all"
    )
    timer.fire()
    assert len([line for line in logs if "no status signal" in line]) == 1, (
        "the same streak never repeats the line"
    )
    service.segment_shown("page down", "command")
    assert len(FakeTimer.created) == 2, "the next signal re-arms the watchdog"
    clock.advance(statusbus.NO_EVENT_TIMEOUT_S + 1.0)
    FakeTimer.created[1].fire()
    assert len([line for line in logs if "no status signal" in line]) == 2, (
        "a fresh silent streak gets its own line"
    )


# --- the never-crash rule ---------------------------------------------------------


def test_an_absent_or_closed_bus_lane_downgrades_to_one_warning_line_per_streak_and_never_raises():
    service, logs, _clock = make_service()
    service._loop = None
    service._interface = None
    service.capture_state_changed("rec")
    service.segment_shown("hello there", "dictation")
    warnings = [line for line in logs if "not sent" in line]
    assert len(warnings) == 1 and "CaptureStateChanged" in warnings[0], (
        "an absent lane names itself once per miss streak"
    )
    assert "hello there" not in " | ".join(logs), "even the warning carries no segment text"
    assert service.snapshot() == ("rec", "default", "hello there", "dictation"), (
        "the snapshot stays the daemon's truth even with no bus"
    )
    service._loop = FakeLoop()
    service._interface = statusbus._make_interface(service.snapshot)
    service.mode_changed("command")
    assert len([line for line in logs if "not sent" in line]) == 1, (
        "a signal that lands ends the miss streak quietly"
    )
    service._loop = ClosedLoop()
    service.mode_changed("dictation")
    service.mode_changed("command")
    warnings = [line for line in logs if "not sent" in line]
    assert len(warnings) == 2 and "RuntimeError" in warnings[1], (
        "the closed loop names its error class once; the caller never sees the raise"
    )
    assert service.snapshot()[1] == "command", "publishing kept updating through the dead lane"


# --- the live transport -----------------------------------------------------------

PEER = r'''
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import linux_voice_access.statusbus as statusbus

MATCH = "type='signal',interface='%s'" % statusbus.INTERFACE


async def drive(svc):
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    seen = []

    def on_message(msg):
        if msg.message_type == MessageType.SIGNAL and msg.interface == statusbus.INTERFACE:
            seen.append((msg.member, tuple(msg.body)))

    bus.add_message_handler(on_message)

    async def broker(member):
        msg = Message(message_type=MessageType.METHOD_CALL,
                      destination="org.freedesktop.DBus",
                      path="/org/freedesktop/DBus",
                      interface="org.freedesktop.DBus",
                      member=member, signature="s", body=[MATCH])
        await bus.call(msg)

    async def read_status():
        msg = Message(message_type=MessageType.METHOD_CALL,
                      destination=statusbus.BUS_NAME, path=statusbus.OBJECT_PATH,
                      interface=statusbus.INTERFACE, member=statusbus.METHOD)
        reply = await bus.call(msg)
        assert reply.message_type == MessageType.METHOD_RETURN, reply
        return tuple(reply.body)

    await broker("AddMatch")
    status_before = await read_status()
    # Publishes arrive from a foreign thread, exactly like the daemon's
    # reader and worker threads.
    worker = threading.Thread(target=lambda: (
        svc.capture_state_changed("rec"),
        svc.mode_changed("dictation"),
        svc.segment_shown("page down", "command"),
        svc.capture_state_changed("idle"),
    ))
    worker.start()
    worker.join()
    await asyncio.sleep(0.5)  # let the broker deliver every signal
    status_after = await read_status()
    await broker("RemoveMatch")
    bus.disconnect()
    ok = (
        status_before == ("idle", "default", "", "")
        and status_after == ("idle", "dictation", "page down", "command")
        and seen == [
            (statusbus.SIGNAL_CAPTURE_STATE, ("rec",)),
            (statusbus.SIGNAL_MODE, ("dictation",)),
            (statusbus.SIGNAL_SEGMENT, ("page down", "command")),
            (statusbus.SIGNAL_CAPTURE_STATE, ("idle",)),
        ]
    )
    print("PEER signals=%d" % len(seen))
    print("PEER OK" if ok else "PEER FAIL: before=%r after=%r seen=%r"
          % (status_before, status_after, seen))
    return 0 if ok else 1


def main():
    svc = statusbus.Service()
    err = svc.start()
    if err:
        print("PEER FAIL: start: %s" % err)
        return 1
    try:
        code = asyncio.run(drive(svc))
    finally:
        svc.stop()
    # A publish after the name went back must not raise (the daemon's
    # worker thread outruns the teardown).
    svc.segment_shown("after the bus went away", "dictation")
    print("PEER late-publish survived")
    return code


sys.exit(main())
'''


def session_bus_env() -> dict[str, str]:
    """The parent environment minus the inherited session bus: each run
    below gets a private bus from dbus-run-session."""
    return {name: value for name, value in os.environ.items() if name != "DBUS_SESSION_BUS_ADDRESS"}


def test_the_service_publishes_all_three_signals_over_a_live_bus_and_survives_a_publish_after_stop():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        raise AssertionError("dbus-run-session available (/usr/bin/dbus-run-session)")
    peer = Path(tempfile.mkdtemp()) / "statusbus_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, str(peer), str(SRC)],
        capture_output=True,
        text=True,
        timeout=90,
        env=session_bus_env(),
    )
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    assert proc.returncode == 0 and "PEER OK" in out, (
        f"peer served and published over dbus-run-session (rc {proc.returncode})"
    )
    assert "PEER signals=4" in out, "all three signals reached the subscriber in order"
    assert "registered on the session bus" in out, "the lane logs its registration"
    assert "first signal sent: CaptureStateChanged" in out, "the first emission logs itself"
    assert "late-publish survived" in out, "publishing after stop() does not raise"
    assert "not sent (dictation, 23 chars)" in out, (
        "the post-stop miss warns with kind and character count only"
    )
    assert "page down" not in out and "bus went away" not in out, (
        "no statusbus log line carries segment text"
    )


def test_start_names_the_missing_session_bus_as_its_reason_instead_of_raising():
    # No dbus-run-session wrapper, no DBUS_SESSION_BUS_ADDRESS: nothing to
    # connect to. start() must answer with the reason, and a publish on the
    # dead lane must stay a warning, not a raise.
    env = session_bus_env()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from linux_voice_access import statusbus; "
            "svc = statusbus.Service(); "
            "err = svc.start(); "
            "print('no-bus err:', err); "
            "svc.capture_state_changed('rec'); "
            "print('publish-after-failed-start survived')",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    assert proc.returncode == 0 and "no session bus" in out and "Traceback" not in out, (
        "start() on a box with no session bus returns the reason line"
    )
    assert "publish-after-failed-start survived" in out, "publishing on a failed lane never raises"
