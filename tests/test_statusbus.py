#!/usr/bin/env python
"""Session-bus status API: snapshot, signals, self-report, never-crash.

The delivery lane's two consumers are pinned here too: the bus sees every
published segment, and the command toast skips the deliveries the
confirmation lane fired.

Run: python tests/test_statusbus.py (fake loop/timer/clock for the lane
logic; the live transport runs under dbus-run-session).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import atspi, confirm, daemon, executors, focusgate, statusbus, tray
from linux_voice_access.grammar import load_map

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


# --- the delivery lane: bus vs toast, direct vs confirmed --------------------


def map_with(*entries: str) -> Path:
    """Write a reviewed map + its audit file and load it — the audit chain
    has to stay real: load_map refuses bytes it cannot match."""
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
    """Set module attributes named "module.attr" and put the originals back
    on the way out."""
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


class HeldTimer:
    """The ConfirmGate timer seam: no thread, nothing expires on its own."""

    def __init__(self, interval, action) -> None:
        self.action = action

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        pass


class GatePanelSurface:
    """The confirmation surface seam: records the shown dialogs and the
    clears, answers draw and clear."""

    def __init__(self) -> None:
        self.shown: list[dict] = []
        self.cleared = 0

    def show(self, panel) -> bool:
        self.shown.append(panel)
        return True

    def hide(self) -> bool:
        self.cleared += 1
        return True


class BusRecorder:
    """The status bus stand-in: records segment_shown(text, kind), the wire
    shape the panel widget must keep seeing."""

    def __init__(self) -> None:
        self.published: list[tuple[str, str]] = []

    def segment_shown(self, text, kind) -> None:
        self.published.append((text, kind))


class ToastRecorder:
    """The toast stand-in: records every show_segment call the adapter made."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def show_segment(self, text, kind) -> bool:
        self.shown.append((text, kind))
        return True


def daemon_wiring(bus, toast, calls):
    """The daemon's on_segment adapter (daemon.py) in headless shape: the
    bus gets every segment, the toast card only what the confirmation lane
    did not fire."""

    def on_segment(text, kind, confirmed):
        calls.append((text, kind, confirmed))
        bus.segment_shown(text, kind)
        if not confirmed:
            toast.show_segment(text, kind)

    return on_segment


def quiet_gate(surface: GatePanelSurface):
    """One real ConfirmGate on the seams above: fake timer, discarded log."""
    return confirm.ConfirmGate(
        show=surface.show,
        hide=surface.hide,
        timer_factory=HeldTimer,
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

    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    deliver = daemon.make_deliver(
        cmap,
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
        on_segment=daemon_wiring(bus, toast, calls),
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
    assert calls == [
        ("page down", statusbus.KIND_COMMAND, False),
        ("close window", statusbus.KIND_COMMAND, True),
    ], (
        "the confirmed delivery publishes with the marker set; the arms and the `no` "
        "publish nothing; neither confirmation word is ever echoed"
    )
    assert bus.published == [
        ("page down", statusbus.KIND_COMMAND),
        ("close window", statusbus.KIND_COMMAND),
    ], "the bus still receives the confirmed command, unchanged (text, kind)"
    assert toast.shown == [
        ("page down", statusbus.KIND_COMMAND)
    ], "only the unconfirmed command paints a card"
    assert run_calls == ["page down", "close window"], "the stored command fired once, on `yes`"
    assert surface.shown[0]["gesture"] == 'say YES  or  "confirm close window"'
    assert len(surface.shown) == 2 and surface.cleared == 2, "both dialogs drawn and cleared"


def test_a_confirmation_fired_paste_publishes_dictation_marked_without_a_card():
    class UnknownCaretGate:
        """The paste gate seam: always refuses with the UNKNOWN verdict the
        confirmation lane asks about."""

        def paste_allowed(self, app):
            return False, focusgate.REASON_NO_EVENT

    pasted: list[str] = []

    def fake_paste(text, **kwargs):
        pasted.append(text)

    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    deliver = daemon.make_deliver(
        map_with(),
        750,
        "ctrl+v",
        {},
        paste_gate=UnknownCaretGate(),
        confirm_gate=quiet_gate(GatePanelSurface()),
        on_segment=daemon_wiring(bus, toast, calls),
    )
    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("hello there")
        assert calls == [], "arming the paste publishes nothing"
        deliver("yes")
    assert calls == [("hello there", statusbus.KIND_DICTATION, True)], (
        "the confirmed paste publishes its segment with the marker set"
    )
    assert bus.published == [
        ("hello there", statusbus.KIND_DICTATION)
    ], "the bus receives the confirmed paste unchanged"
    assert toast.shown == [], "a dictation never paints, confirmed or not"
    assert pasted == ["hello there"], "the stored paste ran once, on `yes`"


class MatchingHub:
    """The executors.get_hub seam: node_state answers with the shown
    element's own (name, role), so the gate's revalidation passes."""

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

    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    deliver = daemon.make_deliver(
        map_with(CLICK_ARG_TOML),
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
        on_segment=daemon_wiring(bus, toast, calls),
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
        assert calls == [], "the atspi arm publishes nothing: the dialog is the outcome"
        assert surface.shown[0]["gesture"] == 'say YES  or  "confirm close"'
        deliver("yes")
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, True)], (
        "the confirmed click publishes once, marked, with the fired phrase and the "
        "dialog's own word in the widget's dictation quotes"
    )
    assert bus.published == [
        ("click \u201cclose\u201d", statusbus.KIND_COMMAND)
    ], "the bus receives the confirmed click, unchanged (text, kind)"
    assert toast.shown == [], "the confirmed click paints no card"
    assert fired == ["Close"], "the stored element fired, not a fresh match"

    with (
        patched(**{**gate_seams, "linux_voice_access.executors.fire_confirmed": failing_fire}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
        deliver("yes")
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, True)], (
        "a confirmed click that failed to fire publishes nothing"
    )
    assert toast.shown == [], "and paints no card either"


def test_an_atspi_command_publishes_when_its_outcome_is_known():
    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    deliver = daemon.make_deliver(
        map_with(CLICK_ARG_TOML), 750, "ctrl+v", {}, on_segment=daemon_wiring(bus, toast, calls)
    )

    def ok_run(cmd, app, **kwargs):
        pass

    with (
        patched(**{"linux_voice_access.executors.run": ok_run}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, False)], (
        "a non-confirming atspi success publishes unmarked, kind command, with the "
        "spoken name quoted"
    )
    assert toast.shown == [
        ("click \u201cclose\u201d", statusbus.KIND_COMMAND)
    ], "unconfirmed still toasts"

    calls.clear()
    toast.shown.clear()

    def failing_run(cmd, app, **kwargs):
        raise RuntimeError("the app refused the activation")

    with (
        patched(**{"linux_voice_access.executors.run": failing_run}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("click close")
    assert calls == [("click \u201cclose\u201d", statusbus.KIND_COMMAND, False)], (
        "an atspi failure without confirmation still publishes the outcome, quoted arg included"
    )


SWITCH_ARG_TOML = 'say = "switch to"\naction = "focus_window"\nargs = true\n'
PAGE_TOML = 'say = "page down"\naction = "keys"\ntarget = "Next"\n'
CLOSE_ARG_TOML = 'say = "close"\naction = "keys"\ntarget = "ctrl+w"\nargs = true\nconfirm = true\n'


def test_a_command_with_an_argument_publishes_its_verb_with_the_argument_quoted():
    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    deliver = daemon.make_deliver(
        map_with(SWITCH_ARG_TOML, PAGE_TOML),
        750,
        "ctrl+v",
        {},
        on_segment=daemon_wiring(bus, toast, calls),
    )
    with (
        patched(**{"linux_voice_access.executors.run": lambda cmd, app, **kwargs: None}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("switch to dolphin")
        deliver("page down")
    assert calls == [
        ("switch to \u201cdolphin\u201d", statusbus.KIND_COMMAND, False),
        ("page down", statusbus.KIND_COMMAND, False),
    ], (
        "the verb row shows its spoken argument inside the curly quotes the widget wears "
        "for dictation; an argument-free phrase publishes exactly as it did before"
    )
    assert bus.published == [
        ("switch to \u201cdolphin\u201d", statusbus.KIND_COMMAND),
        ("page down", statusbus.KIND_COMMAND),
    ], "the bus line is the same composed text"
    assert toast.shown == [
        ("switch to \u201cdolphin\u201d", statusbus.KIND_COMMAND),
        ("page down", statusbus.KIND_COMMAND),
    ], "the unconfirmed cards show the same composed text"


class ChipsUp:
    """The hint-session seam: chips are on screen, so the router answers a
    spoken number with the reviewed click verb and the digit it addresses."""

    mode = executors.PICK_MODE


def test_a_shown_number_answered_against_the_chips_publishes_the_digit_quoted():
    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    deliver = daemon.make_deliver(
        map_with(CLICK_ARG_TOML), 750, "ctrl+v", {}, on_segment=daemon_wiring(bus, toast, calls)
    )
    hint_seams = {
        "linux_voice_access.executors.hint_session": lambda: ChipsUp(),
        "linux_voice_access.executors.run": lambda cmd, app, **kwargs: None,
    }
    with (
        patched(**hint_seams),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("three")
    assert calls == [("click \u201c3\u201d", statusbus.KIND_COMMAND, False)], (
        "the number word answered against the chips reaches the publish as the digit it "
        "addressed, quoted like any other argument"
    )
    assert toast.shown == [("click \u201c3\u201d", statusbus.KIND_COMMAND)], "it toasts too"


def test_a_confirmed_command_publishes_its_quoted_argument_marked():
    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    surface = GatePanelSurface()
    deliver = daemon.make_deliver(
        map_with(CLOSE_ARG_TOML),
        750,
        "ctrl+v",
        {},
        confirm_gate=quiet_gate(surface),
        on_segment=daemon_wiring(bus, toast, calls),
    )
    with (
        patched(**{"linux_voice_access.executors.run": lambda cmd, app, **kwargs: None}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("close tab")
        assert calls == [], "the arm publishes nothing"
        deliver("yes")
    assert calls == [("close \u201ctab\u201d", statusbus.KIND_COMMAND, True)], (
        "the confirmed lane composes the same line as the direct one, with the marker set"
    )
    assert toast.shown == [], "a confirmed delivery paints no card"


def test_dictation_publishes_its_words_unchanged():
    pasted: list[str] = []
    bus = BusRecorder()
    toast = ToastRecorder()
    calls: list[tuple[str, str, bool]] = []
    deliver = daemon.make_deliver(
        map_with(), 750, "ctrl+v", {}, on_segment=daemon_wiring(bus, toast, calls)
    )

    def fake_paste(text, **kwargs):
        pasted.append(text)

    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("hello there")
    assert calls == [("hello there", statusbus.KIND_DICTATION, False)], (
        "a dictation segment stays the pasted words verbatim: the quotes are added by the "
        "widget for that kind, so the command composer never runs on this lane"
    )
    assert pasted == ["hello there"], "the same text was pasted"
    assert toast.shown == [
        ("hello there", statusbus.KIND_DICTATION)
    ], "the adapter forwards the unconfirmed line; the toast's own kind gate is test_toast.py"
