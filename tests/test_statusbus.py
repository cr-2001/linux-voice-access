#!/usr/bin/env python


from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import (
    atspi,
    confirm,
    daemon,
    events,
    executors,
    focusgate,
    statusbus,
    toast,
    tray,
)
from linux_voice_access.grammar import load_map
import pytest
from reactivex.disposable import BooleanDisposable
from reactivex.scheduler.scheduler import Scheduler

SRC = Path(__file__).resolve().parents[1] / "src"


class FakeTimer:
    """A lane schedules its watchdog timer pending, so started is set at
    creation; the test fires or disposes it."""

    created: ClassVar[list[FakeTimer]] = []

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action
        self.cancelled = False
        self.started = True
        FakeTimer.created.append(self)

    def dispose(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if not self.cancelled:
            self.action()


class FakeLane(Scheduler):
    """The scheduler seam: schedule runs the action inline (the reply-slot
    call answers on the spot), and schedule_relative hands back the
    FakeTimer the test fires or the service disposes. The Scheduler base
    carries the conversions reactivex' operators ask a scheduler for."""

    @property
    def now(self) -> datetime:
        return datetime.now(UTC)

    def schedule(self, action, state=None) -> BooleanDisposable:
        action(self, state)
        return BooleanDisposable()

    def schedule_relative(self, duetime, action, state=None) -> FakeTimer:
        return FakeTimer(duetime, lambda *_args: action(self, state))

    def schedule_absolute(self, duetime, action, state=None) -> FakeTimer:
        delay = max(0.0, (duetime - self.now).total_seconds())
        return self.schedule_relative(delay, action, state)


class NeverLane(Scheduler):
    """A timer lane that never fires: the quiet gate's arms only expire
    through the test's own cancel."""

    @property
    def now(self) -> datetime:
        return datetime.now(UTC)

    def schedule(self, action, state=None) -> BooleanDisposable:
        return BooleanDisposable()

    def schedule_relative(self, duetime, action, state=None) -> BooleanDisposable:
        return BooleanDisposable()

    def schedule_absolute(self, duetime, action, state=None) -> BooleanDisposable:
        return BooleanDisposable()


class FakeLoop:
    def call_soon_threadsafe(self, callback, *args) -> None:
        callback(*args)


class ClosedLoop(FakeLoop):
    def call_soon_threadsafe(self, callback, *args) -> None:
        raise RuntimeError("Event loop is closed")


class SignalEmits:
    """The interface seam: records every signal member the lane emits, in
    order, and answers with the body the declared signal would carry."""

    def __init__(self) -> None:
        self.emitted: list[tuple[str, ...]] = []

    @property
    def segments(self) -> list[tuple[str, str]]:
        return [(emit[1], emit[2]) for emit in self.emitted if emit[0] == statusbus.SIGNAL_SEGMENT]

    def CaptureStateChanged(self, state) -> str:  # noqa: N802 - the D-Bus member name
        self.emitted.append((statusbus.SIGNAL_CAPTURE_STATE, state))
        return state

    def ModeChanged(self, mode) -> str:  # noqa: N802 - the D-Bus member name
        self.emitted.append((statusbus.SIGNAL_MODE, mode))
        return mode

    def SegmentShown(self, text, kind) -> tuple[str, str]:  # noqa: N802 - the member name
        self.emitted.append((statusbus.SIGNAL_SEGMENT, text, kind))
        return text, kind


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_service() -> tuple[statusbus.Service, SignalEmits, list[str], Clock]:
    FakeTimer.created = []
    logs: list[str] = []
    clock = Clock()
    service = statusbus.Service(log=logs.append, clock=clock, scheduler=FakeLane())
    service._loop = FakeLoop()
    emits = SignalEmits()
    service._interface = emits
    return service, emits, logs, clock


def open_status_consumer(service: statusbus.Service) -> None:
    """The wiring under test: the signals are a subscription of the bus
    kinds. The bus starts from the pair a daemon start seeds, so the state
    stream's first emission is the resting pair the consumer skips."""
    events.publish(events.ActivationChanged(value="off"))
    events.publish(events.MicArmStateChanged(state="idle"))
    events.drain()
    _open_subs.append(service.open_consumer())


def publish_capture_state(state: str) -> None:
    events.publish(events.MicArmStateChanged(state=state))
    events.drain()


def publish_mode(mode: str) -> None:
    events.publish(events.RouterModeChanged(mode=mode))
    events.drain()


def publish_segment(text: str, kind: str) -> None:
    events.publish(events.SegmentShown(text=text, kind=kind, confirmed=False))
    events.drain()


def test_the_snapshot_starts_at_the_resting_state_and_reflects_every_published_transition():
    service, _emits, logs, _clock = make_service()
    assert service.snapshot() == ("idle", "default", "", ""), (
        "a daemon start is idle, in default mode, with no segment yet"
    )
    open_status_consumer(service)
    publish_capture_state("rec")
    publish_mode("command")
    publish_segment("page down", "command")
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


def test_the_lane_logs_the_first_signal_sent_exactly_once_and_names_only_the_member():
    service, _emits, logs, _clock = make_service()
    open_status_consumer(service)
    publish_capture_state("rec")
    publish_mode("command")
    publish_segment("page down", "command")
    firsts = [line for line in logs if "first signal sent" in line]
    assert firsts == ["first signal sent: CaptureStateChanged"], (
        "one line, the first member only — no payload words"
    )


def test_the_silence_watchdog_names_a_stalled_mic_live_streak_once_and_rearms_on_the_next_signal():
    service, _emits, logs, clock = make_service()
    open_status_consumer(service)
    publish_capture_state("idle")
    assert FakeTimer.created == [], "a publish with the mic at rest arms no watchdog"
    publish_capture_state("rec")
    assert len(FakeTimer.created) == 1 and FakeTimer.created[0].started, (
        "the mic-live publish arms the watchdog"
    )
    timer = FakeTimer.created[0]
    assert timer.interval == statusbus.NO_EVENT_TIMEOUT_S, "the window is the contract constant"
    timer.fire()
    assert not any("no status signal" in line for line in logs), (
        "a deadline answer racing a recent signal names nothing"
    )
    clock.advance(statusbus.NO_EVENT_TIMEOUT_S + 1.0)
    timer.fire()
    assert not any("no status signal" in line for line in logs), (
        "the answered deadline is consumed: the timeout answers once"
    )
    publish_segment("page down", "command")
    assert len(FakeTimer.created) == 2, "the next signal re-arms the watchdog"
    clock.advance(statusbus.NO_EVENT_TIMEOUT_S + 1.0)
    FakeTimer.created[1].fire()
    silent = [line for line in logs if "no status signal" in line]
    assert len(silent) == 1 and "rec" in silent[0], (
        "the stalled armed streak names itself exactly once, state and all"
    )
    FakeTimer.created[1].fire()
    assert len([line for line in logs if "no status signal" in line]) == 1, (
        "the same streak never repeats the line"
    )
    publish_segment("page up", "command")
    assert len(FakeTimer.created) == 3, "and a live streak keeps a fresh deadline"
    clock.advance(statusbus.NO_EVENT_TIMEOUT_S + 1.0)
    FakeTimer.created[2].fire()
    assert len([line for line in logs if "no status signal" in line]) == 2, (
        "a fresh silent streak gets its own line"
    )


def test_an_absent_or_closed_bus_lane_downgrades_to_one_warning_line_per_streak_and_never_raises():
    service, _emits, logs, _clock = make_service()
    service._loop = None
    service._interface = None
    open_status_consumer(service)
    publish_capture_state("rec")
    publish_segment("hello there", "dictation")
    warnings = [line for line in logs if "not sent" in line]
    assert len(warnings) == 1 and "CaptureStateChanged" in warnings[0], (
        "an absent lane names itself once per miss streak"
    )
    assert "hello there" not in " | ".join(logs), "even the warning carries no segment text"
    assert service.snapshot() == ("rec", "default", "hello there", "dictation"), (
        "the snapshot stays the daemon's truth even with no bus"
    )
    service._loop = FakeLoop()
    service._interface = SignalEmits()
    publish_mode("command")
    assert len([line for line in logs if "not sent" in line]) == 1, (
        "a signal that lands ends the miss streak quietly"
    )
    service._loop = ClosedLoop()
    publish_mode("dictation")
    publish_mode("command")
    warnings = [line for line in logs if "not sent" in line]
    assert len(warnings) == 2 and "RuntimeError" in warnings[1], (
        "the closed loop names its error class once; the caller never sees the raise"
    )
    assert service.snapshot()[1] == "command", "publishing kept updating through the dead lane"


PEER = r"""
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import linux_voice_access.events as events
import linux_voice_access.statusbus as statusbus
from linux_voice_access.lane import call_lane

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
        events.publish(events.MicArmStateChanged(state="rec")),
        events.publish(events.RouterModeChanged(mode="dictation")),
        events.publish(events.SegmentShown(text="page down", kind="command",
                                           confirmed=False)),
        events.publish(events.MicArmStateChanged(state="idle")),
        events.drain(),
        call_lane(svc._lane, lambda: None, 10),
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
    svc.open_consumer()
    try:
        code = asyncio.run(drive(svc))
    finally:
        svc.stop()
    # A publish after the name went back must not raise (the daemon's
    # worker thread outruns the teardown).
    events.publish(events.SegmentShown(text="after the bus went away",
                                       kind="dictation", confirmed=False))
    events.drain()
    call_lane(svc._lane, lambda: None, 10)
    print("PEER late-publish survived")
    return code


sys.exit(main())
"""


def session_bus_env() -> dict[str, str]:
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
    env = session_bus_env()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from linux_voice_access import statusbus, events; "
            "from linux_voice_access.lane import call_lane; "
            "svc = statusbus.Service(); "
            "err = svc.start(); "
            "print('no-bus err:', err); "
            "svc.open_consumer(); "
            "events.publish(events.MicArmStateChanged(state='rec')); "
            "events.drain(); "
            "call_lane(svc._lane, lambda: None, 10); "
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


def map_with(*entries: str) -> Path:
    directory = Path(tempfile.mkdtemp())
    body = "version = 1\n"
    for entry in entries:
        body += "\n[[command]]\n" + entry
    path = directory / "commands.toml"
    path.write_text(body, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (directory / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return load_map(path)


@contextlib.contextmanager
def patched(**attrs):
    saved = []
    for name, value in attrs.items():
        module_name, attribute = name.rsplit(".", 1)
        module = sys.modules[module_name]
        saved.append((module, attribute, getattr(module, attribute)))
        setattr(module, attribute, value)
    try:
        yield
    finally:
        for module, attribute, value in reversed(saved):
            setattr(module, attribute, value)


class GatePanelSurface:
    def __init__(self) -> None:
        self.shown: list[dict] = []
        self.cleared = 0

    def show(self, panel) -> bool:
        self.shown.append(panel)
        return True

    def hide(self) -> bool:
        self.cleared += 1
        return True


_open_subs: list = []


def watch_segments(sink: list[tuple[str, str, bool]]) -> None:
    """Record every SegmentShown kind these deliveries publish, marker
    included — a plain subscription of the kind, like any other consumer."""
    _open_subs.append(
        events.segment_shown.subscribe(
            on_next=lambda evt: sink.append((evt.text, evt.kind, evt.confirmed))
        )
    )


def surface_wiring() -> tuple[SignalEmits, list[dict[str, object]]]:
    """The two segment surfaces exactly as the daemon wires them: a real
    status service emitting through the lane seam, and a real toast gate with
    the command kind on. Both are bus subscriptions, so a published segment
    has reached both by the time drain() returns."""
    service = statusbus.Service(log=lambda _line: None, scheduler=FakeLane())
    service._loop = FakeLoop()
    emits = SignalEmits()
    service._interface = emits
    _open_subs.append(service.open_consumer())
    cards: list[dict[str, object]] = []
    gate = toast.ModeToast(
        show=lambda card: (cards.append(card), True)[1],
        hide=lambda: True,
        log=lambda _line: None,
        command_toasts=True,
        scheduler=FakeLane(),
    )
    _open_subs.append(gate.open_consumer())
    return emits, cards


@pytest.fixture(autouse=True)
def _dispose_bus_subs():
    yield
    while _open_subs:
        _open_subs.pop().dispose()


def quiet_gate(surface: GatePanelSurface):
    return confirm.ConfirmGate(
        show=surface.show,
        hide=surface.hide,
        timer_lane=NeverLane(),
        log=lambda _line: None,
    )


def test_a_confirmation_fired_command_publishes_marked_and_paints_no_toast():
    cmap = map_with(
        'say = "close window"\naction = "keys"\ntarget = "ctrl+w"\nconfirm = true\n',
        'say = "page down"\naction = "keys"\ntarget = "Next"\n',
    )
    run_calls: list[str] = []

    def fake_run(cmd, app, **kwargs):
        run_calls.append(cmd.say)

    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(
        cmap,
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
    )
    with (
        patched(**{"linux_voice_access.executors.run": fake_run}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("page down")
        deliver("close window")
        deliver("yes")
        deliver("close window")
        deliver("no")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [
        ("page down", statusbus.KIND_COMMAND, False),
        ("close window", statusbus.KIND_COMMAND, True),
    ], (
        "the confirmed delivery publishes with the marker set; the arms and the `no` "
        "publish nothing; neither confirmation word is ever echoed"
    )
    assert emits.segments == [
        ("page down", statusbus.KIND_COMMAND),
        ("close window", statusbus.KIND_COMMAND),
    ], "the bus still receives the confirmed command, unchanged (text, kind)"
    assert [card["heading"] for card in cards] == ["page down"], (
        "only the unconfirmed command paints a card"
    )
    assert run_calls == ["page down", "close window"], "the stored command fired once, on `yes`"
    assert surface.shown[0]["gesture"] == 'say YES  or  "confirm close window"'
    assert len(surface.shown) == 2 and surface.cleared == 2, "both dialogs drawn and cleared"


def test_a_confirmation_fired_paste_publishes_dictation_marked_without_a_card():
    class UnknownCaretGate:
        def paste_allowed(self, app):
            return False, focusgate.REASON_NO_EVENT

    pasted: list[str] = []

    def fake_paste(text, **kwargs):
        pasted.append(text)

    calls: list[tuple[str, str, bool]] = []
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(
        map_with(),
        750,
        "ctrl+v",
        {},
        paste_gate=UnknownCaretGate(),
        confirm_gate=quiet_gate(GatePanelSurface()),
    )
    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("hello there")
        events.drain()  # nothing queued may surface after the next action
        assert calls == [], "arming the paste publishes nothing"
        deliver("yes")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [("hello there", statusbus.KIND_DICTATION, True)], (
        "the confirmed paste publishes its segment with the marker set"
    )
    assert emits.segments == [("hello there", statusbus.KIND_DICTATION)], (
        "the bus receives the confirmed paste unchanged"
    )
    assert cards == [], "a dictation never paints, confirmed or not"
    assert pasted == ["hello there"], "the stored paste ran once, on `yes`"


class MatchingHub:
    def node_state(self, node):
        return node.name, node.role


CLICK_ARG_TOML = 'say = "click"\naction = "atspi"\ntarget = "click"\nargs = true\n'


def test_a_blocklisted_atspi_click_arms_silently_and_yes_publishes_marked():
    close_node = atspi.UINode("Close", "push button", ("Press",), "tool bar", object())

    def refuse_run(cmd, app, **kwargs):
        raise atspi.ConfirmRequiredError(close_node, "close")

    fired: list[str] = []

    def fake_fire(node, *, keyboard=None, trace=None):
        fired.append(node.name)
        return f"fired {node.name!r}"

    def failing_fire(node, *, keyboard=None, trace=None):
        raise RuntimeError("activation refused")

    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(
        map_with(CLICK_ARG_TOML),
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
    )
    gate_seams = {
        "linux_voice_access.executors.run": refuse_run,
        "linux_voice_access.executors.fire_confirmed": fake_fire,
        "linux_voice_access.executors.get_hub": lambda: MatchingHub(),
    }
    with (
        patched(**gate_seams),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
        events.drain()  # nothing queued may surface after the next action
        assert calls == [], "the atspi arm publishes nothing: the dialog is the outcome"
        assert surface.shown[0]["gesture"] == 'say YES  or  "confirm close"'
        deliver("yes")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, True)], (
        "the confirmed click publishes once, marked, with the fired phrase and the "
        "dialog's own word in the widget's dictation quotes"
    )
    assert emits.segments == [("click \u201cclose\u201d", statusbus.KIND_COMMAND)], (
        "the bus receives the confirmed click, unchanged (text, kind)"
    )
    assert cards == [], "the confirmed click paints no card"
    assert fired == ["Close"], "the stored element fired, not a fresh match"

    with (
        patched(**{**gate_seams, "linux_voice_access.executors.fire_confirmed": failing_fire}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
        deliver("yes")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, True)], (
        "a confirmed click that failed to fire publishes nothing"
    )
    assert cards == [], "and paints no card either"


def test_an_atspi_command_publishes_when_its_outcome_is_known():
    calls: list[tuple[str, str, bool]] = []
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(map_with(CLICK_ARG_TOML), 750, "ctrl+v", {})

    def ok_run(cmd, app, **kwargs):
        pass

    with (
        patched(**{"linux_voice_access.executors.run": ok_run}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, False)], (
        "a non-confirming atspi success publishes unmarked, kind command, with the "
        "spoken name quoted"
    )
    assert [card["heading"] for card in cards] == ["click \u201cclose\u201d"], (
        "unconfirmed still toasts"
    )
    assert emits.segments == [("click \u201cclose\u201d", statusbus.KIND_COMMAND)], (
        "the status signal carries the same composed line, kind included"
    )

    calls.clear()
    cards.clear()

    def failing_run(cmd, app, **kwargs):
        raise RuntimeError("the app refused the activation")

    with (
        patched(**{"linux_voice_access.executors.run": failing_run}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, False)], (
        "an atspi failure without confirmation still publishes the outcome, quoted arg included"
    )


SWITCH_ARG_TOML = 'say = "switch to"\naction = "focus_window"\nargs = true\n'
PAGE_TOML = 'say = "page down"\naction = "keys"\ntarget = "Next"\n'
CLOSE_ARG_TOML = 'say = "close"\naction = "keys"\ntarget = "ctrl+w"\nargs = true\nconfirm = true\n'


def test_a_command_with_an_argument_publishes_its_verb_with_the_argument_quoted():
    calls: list[tuple[str, str, bool]] = []
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(
        map_with(SWITCH_ARG_TOML, PAGE_TOML),
        750,
        "ctrl+v",
        {},
    )
    with (
        patched(**{"linux_voice_access.executors.run": lambda cmd, app, **kwargs: None}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("switch to dolphin")
        deliver("page down")
    events.drain()  # the pump has dispatched everything these deliveries published
    assert calls == [
        ("switch to \u201cdolphin\u201d", statusbus.KIND_COMMAND, False),
        ("page down", statusbus.KIND_COMMAND, False),
    ], (
        "the verb row shows its spoken argument inside the curly quotes the widget wears "
        "for dictation; an argument-free phrase publishes exactly as it did before"
    )
    assert emits.segments == [
        ("switch to \u201cdolphin\u201d", statusbus.KIND_COMMAND),
        ("page down", statusbus.KIND_COMMAND),
    ], "the bus line is the same composed text"
    assert [card["heading"] for card in cards] == [
        "switch to \u201cdolphin\u201d",
        "page down",
    ], "the unconfirmed cards show the same composed text"


class ChipsUp:
    mode = executors.PICK_MODE


def test_a_shown_number_answered_against_the_chips_publishes_the_digit_quoted():
    calls: list[tuple[str, str, bool]] = []
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(map_with(CLICK_ARG_TOML), 750, "ctrl+v", {})
    hint_seams = {
        "linux_voice_access.executors.hint_session": lambda: ChipsUp(),
        "linux_voice_access.executors.run": lambda cmd, app, **kwargs: None,
    }
    with (
        patched(**hint_seams),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("three")
    events.drain()  # the pump has dispatched the segment event
    assert calls == [("click \u201c3\u201d", statusbus.KIND_COMMAND, False)], (
        "the number word answered against the chips reaches the publish as the digit it "
        "addressed, quoted like any other argument"
    )
    assert [card["heading"] for card in cards] == ["click \u201c3\u201d"], "it toasts too"
    assert emits.segments == [("click \u201c3\u201d", statusbus.KIND_COMMAND)], (
        "and the status signal carries the same quoted digit"
    )


def test_a_confirmed_command_publishes_its_quoted_argument_marked():
    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(
        map_with(CLOSE_ARG_TOML),
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
    )
    with (
        patched(**{"linux_voice_access.executors.run": lambda cmd, app, **kwargs: None}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("close tab")
        events.drain()  # nothing queued may surface after the next action
        assert calls == [], "the arm publishes nothing"
        deliver("yes")
    events.drain()  # the pump has dispatched the confirmed segment event
    assert calls == [("close \u201ctab\u201d", statusbus.KIND_COMMAND, True)], (
        "the confirmed lane composes the same line as the direct one, with the marker set"
    )
    assert emits.segments == [("close \u201ctab\u201d", statusbus.KIND_COMMAND)], (
        "the status signal still receives the confirmed command"
    )
    assert cards == [], "a confirmed delivery paints no card"


def test_dictation_publishes_its_words_unchanged():
    pasted: list[str] = []
    calls: list[tuple[str, str, bool]] = []
    watch_segments(calls)
    emits, cards = surface_wiring()
    deliver = daemon.make_deliver(map_with(), 750, "ctrl+v", {})

    def fake_paste(text, **kwargs):
        pasted.append(text)

    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("hello there")
    events.drain()  # the pump has dispatched the dictation segment event
    assert calls == [("hello there", statusbus.KIND_DICTATION, False)], (
        "a dictation segment stays the pasted words verbatim: the quotes are added by the "
        "widget for that kind, so the command composer never runs on this lane"
    )
    assert pasted == ["hello there"], "the same text was pasted"
    assert emits.segments == [("hello there", statusbus.KIND_DICTATION)], (
        "the status signal forwards the unconfirmed line verbatim, kind included"
    )
    assert cards == [], "and the card's own kind gate keeps a dictation off the overlay"
