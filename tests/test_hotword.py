#!/usr/bin/env python

from __future__ import annotations

import array
import contextlib
import io
import math
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
import reactivex as rx
from reactivex import operators as op
from reactivex.disposable import CompositeDisposable
from reactivex.subject import BehaviorSubject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linux_voice_access.tray as tray_mod
from linux_voice_access import activation, decide, events
from linux_voice_access import daemon as daemon_mod
from linux_voice_access import executors, session as session_mod, statusbus, toast
from linux_voice_access.debuglog import open_line_writer
from linux_voice_access.daemon import (
    HOTWORD_TARGETS,
    ActivationReply,
    activation_hotword_config,
    make_deliver,
    make_gate_match,
)
from linux_voice_access.session import LiveSession
from linux_voice_access.grammar import Command, CommandMap, load_map
from linux_voice_access.stt.engines import SAMPLE_RATE

from _support import FakeRec, FakeVad, wait_until

REPO = Path(__file__).resolve().parents[1]


WAKE_PHRASES = (
    "voice access activate",
    "activate voice access",
    "turn on voice access",
    "voice access turn on",
)
SLEEP_PHRASES = (
    "voice access deactivate",
    "deactivate voice access",
    "turn off voice access",
    "voice access turn off",
)

WAKE_CMD = Command(
    say="voice access activate",
    raw="voice access activate",
    action="hotword",
    target="wake",
    aliases=WAKE_PHRASES[1:],
)
SLEEP_CMD = Command(
    say="voice access deactivate",
    raw="voice access deactivate",
    action="hotword",
    target="sleep",
    aliases=SLEEP_PHRASES[1:],
)
PAGE_DOWN = Command(say="page down", raw="page down", action="keys", target="Next")
MAP = CommandMap(
    path=Path("/test/hotword.toml"),
    sha256="x",
    commands=(PAGE_DOWN, WAKE_CMD, SLEEP_CMD),
)

ASLEEP_REFUSED = events.DeliveryRoute.ASLEEP_REFUSED


def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    total = int(dur_s * SAMPLE_RATE)
    return array.array(
        "h",
        (int(level * math.sin(2 * math.pi * freq * step / SAMPLE_RATE)) for step in range(total)),
    ).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


class StubEngine:
    def __init__(self, texts, gate=None, entered=None, gates=None) -> None:
        self._texts = iter(texts)
        self._gate = gate
        self._entered = entered
        self._gates = gates
        self._calls = 0

    def transcribe(self, source) -> str:
        gate = self._gate
        if self._gates is not None and self._calls < len(self._gates):
            gate = self._gates[self._calls]
        self._calls += 1
        if self._entered is not None:
            self._entered.set()
        if gate is not None:
            gate.wait(10)
        return next(self._texts, "")


class FakeLock:
    def __init__(self) -> None:
        self.poll: bool | None = False

    def is_locked(self) -> bool | None:
        return self.poll


class RecDbg:
    enabled = False

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.context: dict = {}
        self._bus = open_line_writer(self, until=rx.never())

    def event(self, name: str, **fields) -> None:
        self.events.append((name, fields))

    def frame(self, frame: bytes) -> None:
        pass


class _ParkedThreads:
    def __init__(self, parked: list) -> None:
        self._parked = parked

    def Event(self) -> threading.Event:  # noqa: N802 - the swap must answer to threading.Event
        parked = self._parked

        class _Parked(threading.Event):
            def wait(self, timeout=None):
                parked.append(self)
                return super().wait(timeout)

        return _Parked()

    def __getattr__(self, name):
        return getattr(threading, name)


class Seams:
    def __init__(self, frames, texts, lock=None, enabled=True):
        self.frames = frames
        self.texts = texts
        self.lock = lock
        self.enabled = enabled
        self.allowed = True  # the delivery_allowed ruling
        self.recs: list[FakeRec] = []
        self.vads: list[FakeVad] = []
        self.states: list[str] = []  # displayed capture states, transitions only
        self.logs: list[str] = []
        self.pastes: list[str] = []
        self.runs: list = []
        self.deliveries: list = []  # Deliver events on the bus
        self.intents: list = []  # ActivationIntent events on the bus
        self.dbg = RecDbg()
        self._value: str | None = None  # tracked activation value (lane memory)
        self.engine_gate: threading.Event | None = None
        self.engine_entered: threading.Event | None = None
        self.engine_gates: list | None = None
        self.run_entered: threading.Event | None = None
        self.run_hold: threading.Event | None = None
        self.live: LiveSession | None = None
        self._saved = {}
        self._subs = CompositeDisposable()

    def _new_rec(self) -> FakeRec:
        rec = FakeRec(self.frames)
        self.recs.append(rec)
        return rec

    def make_session(self, paste=None):
        vad = FakeVad(4800)
        self.vads.append(vad)
        engine = StubEngine(self.texts, self.engine_gate, self.engine_entered, self.engine_gates)
        self.live = LiveSession(
            engine=engine,
            paste=paste if paste is not None else self.pastes.append,
            emit=lambda text: None,
            recorder=self._new_rec,
            stream_vad=lambda: vad,
            log=self.logs.append,
            lock_gate=self.lock,
            dbg=self.dbg,
        )
        return self.live

    def make_deliver(self):
        return make_deliver(
            MAP,
            750,
            "ctrl+v",
            {},
            dbg=self.dbg,
            lock_gate=self.lock,
        )

    def wire_deliver(self):
        deliver = self.make_deliver()
        return self.make_session(paste=deliver), deliver

    def press(self) -> bool:
        reply = ActivationReply()
        events.publish(events.ActivationIntent(intent=events.IntentAction.WAKE, reply=reply))
        reply.done.wait(5)
        events.drain()  # settles the transition the lane published in its answer
        return reply.line == activation.ARMED

    def release(self) -> None:
        reply = ActivationReply()
        events.publish(events.ActivationIntent(intent=events.IntentAction.RELEASE, reply=reply))
        reply.done.wait(5)
        events.drain()

    def lock_desktop(self, locked: bool) -> None:
        if self.lock is not None:
            self.lock.poll = locked
        events.publish(events.ScreenLocked(value=locked))
        events.drain()

    def _activation_action(self, intent) -> str:
        sess = self.live
        if intent is events.IntentAction.RELEASE:
            if sess is not None and self.enabled and self._value == "on":
                events.publish(events.ActivationChanged(value="asleep"))
            else:
                if sess is not None:
                    sess.release()
                events.publish(events.ActivationChanged(value="off"))
            return activation.DISARMED
        if sess is None or not sess.press():
            return activation.REFUSED
        events.publish(events.ActivationChanged(value="on"))
        return activation.ARMED

    def _run_intent(self, evt) -> None:
        reply = evt.reply
        line = activation.ERROR_PREFIX + "lane failure"
        with contextlib.suppress(Exception):
            line = self._activation_action(evt.intent)
        if reply is not None:
            reply.line = line
            reply.done.set()

    def _displayed(self, pair) -> str:
        state, act = pair
        if act.value == "asleep" and state.state in ("rec", "think"):
            return "asleep"
        return state.state

    def _activation(self, pair) -> None:
        was, now = pair
        if now.value == "asleep":
            self.logs.append("hotword: asleep")
        elif now.value == "on" and was.value == "asleep":
            self.logs.append("hotword: listening — the wake phrase")

    def delivery_ruling(self, gate, wm_class):
        if self.allowed:
            return True, ""
        return False, "locked-poll"

    def _run_seam(self, cmd, app_class, **kwargs):
        self.runs.append((cmd, app_class))
        if self.run_entered is not None:
            self.run_entered.set()
        if self.run_hold is not None:
            self.run_hold.wait(10)

    def __enter__(self):
        for mod, name in (
            (daemon_mod, "paste_text"),
            (daemon_mod, "focused_window_class"),
            (daemon_mod, "overview_active"),
            (daemon_mod, "delivery_allowed"),
            (session_mod, "focused_window_class"),
            (session_mod, "delivery_allowed"),
            (executors, "run"),
        ):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon_mod.paste_text = lambda text, **kwargs: self.pastes.append(text)
        daemon_mod.focused_window_class = lambda: "konsole"
        daemon_mod.overview_active = lambda: False
        daemon_mod.delivery_allowed = self.delivery_ruling
        session_mod.focused_window_class = lambda: "konsole"
        session_mod.delivery_allowed = self.delivery_ruling
        executors.run = self._run_seam
        events.publish(events.ActivationChanged(value="asleep" if self.enabled else "off"))
        events.drain()
        self._subs.add(
            events.activation_changed.subscribe(lambda event: setattr(self, "_value", event.value)),
        )
        self._subs.add(
            events.deliver.subscribe(self.deliveries.append),
        )
        self._subs.add(
            events.activation_intent.pipe(op.observe_on(daemon_mod.SESSION_SCHEDULER)).subscribe(
                self._run_intent
            ),
        )
        self._subs.add(
            events.activation_intent.subscribe(lambda evt: self.intents.append(evt.intent)),
        )
        self._subs.add(
            events.screen_locked.pipe(
                op.distinct_until_changed(),
                op.pairwise(),
                op.filter(lambda edge: edge[1].value),
            ).subscribe(
                lambda _edge: events.publish(
                    events.ActivationIntent(intent=events.IntentAction.RELEASE)
                )
            ),
        )
        self._subs.add(
            events.activation_changed.pipe(op.distinct_until_changed(), op.pairwise()).subscribe(
                self._activation
            ),
        )
        self._subs.add(
            events.mic_arm_state_changed.pipe(
                op.combine_latest(events.activation_changed),
                op.map(self._displayed),
                op.skip(1),
            ).subscribe(self.states.append),
        )
        return self

    def __exit__(self, *exc):
        if self.live is not None:
            with contextlib.suppress(Exception):
                self.live.teardown()
        self._subs.dispose()
        events.publish(events.ActivationChanged(value="off"))
        events.publish(events.ScreenLocked(value=False))
        events.drain()
        for (mod, name), fn_value in self._saved.items():
            setattr(mod, name, fn_value)
        return False


def call_deliver(deliver, text: str) -> str:
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        deliver(text)
    return err.getvalue()


def refusal_facts(harness) -> list:
    return [delivery for delivery in harness.deliveries if delivery.route is ASLEEP_REFUSED]


def test_the_reader_defaults_the_lane_on_reads_false_verbatim_and_rejects_nonsense():
    with tempfile.TemporaryDirectory() as tmp_dir:
        absent = Path(tmp_dir) / "absent.toml"  # key absent: default true
        absent.write_text("# no activation table here\n", encoding="utf-8")
        assert activation_hotword_config(absent) is True, "absent key: default ON"
        off = Path(tmp_dir) / "off.toml"
        off.write_text("[activation]\nhotword_enabled = false\n", encoding="utf-8")
        assert activation_hotword_config(off) is False, "explicit false reads false"
        bad = Path(tmp_dir) / "bad.toml"
        bad.write_text('[activation]\nhotword_enabled = "yes"\n', encoding="utf-8")
        with pytest.raises(ValueError, match="hotword_enabled"):
            activation_hotword_config(bad)


def test_asleep_refuses_every_utterance_as_a_bare_fact_on_the_bus():
    with Seams(frames=[], texts=[]) as harness:
        deliver = harness.make_deliver()
        first = call_deliver(deliver, "page down")
        second = call_deliver(deliver, "write a haiku about rivers")
        third = call_deliver(deliver, "voice access deactivate")
        events.drain()
        assert first == second == third == "", "the refusal lane writes no stderr"
        assert harness.pastes == [] and harness.runs == [], "asleep: no paste, no executor"
        refused = refusal_facts(harness)
        assert len(refused) == 3, (
            "one Deliver fact per refused utterance — even the sleep "
            "phrase is refused while asleep: it is not a wake phrase"
        )
        for fact in refused:
            assert fact.reason == "hotword gate closed"
            assert (
                fact.cmd is None
                and fact.app is None
                and fact.error is None
                and fact.arg is None
                and fact.paste_text is None
            ), "the fact carries nothing but the route and the reason: never the words said"


@pytest.mark.parametrize("phrase", WAKE_PHRASES)
def test_each_wake_phrase_passes_the_closed_gate_and_nothing_else_routes(phrase):
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        deliver = harness.make_deliver()
        harness.make_session()
        call_deliver(deliver, phrase)
        assert wait_until(lambda: events.activation_changed.value.value == "on", timeout=8), (
            f"{phrase!r}: the intent lane pressed and claimed the gate"
        )
        events.drain()
        assert harness.live.is_open, f"{phrase!r}: the session opened through the intent lane"
        assert harness.pastes == [] and harness.runs == [], (
            f"{phrase!r}: never pasted, never executed"
        )
        assert harness.deliveries == [], f"{phrase!r}: the wake is no delivery and no refusal"
        harness.live.teardown()


@pytest.mark.parametrize("phrase", SLEEP_PHRASES)
def test_each_sleep_phrase_closes_the_routing_gate_with_the_gate_open(phrase):
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        harness.make_session()
        assert harness.press() is True  # listening
        deliver = harness.make_deliver()
        call_deliver(deliver, phrase)
        assert wait_until(lambda: events.activation_changed.value.value == "asleep", timeout=8), (
            f"{phrase!r}: the release intent closed the routing gate"
        )
        events.drain()
        assert harness.live.is_open, "the capture stays live behind the closed gate"
        assert harness.pastes == [] and harness.runs == [], (
            f"{phrase!r}: daemon-owned, not executable"
        )
        assert [delivery.target for delivery in harness.deliveries] == ["sleep"], (
            f"{phrase!r}: the switch is accounted on the bus"
        )
        harness.live.teardown()


def test_a_wake_phrase_said_while_listening_is_consumed_not_executed():
    with Seams(frames=[], texts=[]) as harness:
        events.publish(events.ActivationChanged(value="on"))  # listening
        events.drain()
        deliver = harness.make_deliver()
        call_deliver(deliver, "voice access activate")
        events.drain()
        assert [delivery.target for delivery in harness.deliveries] == ["wake"], (
            "the open router still accounts the reserved phrase"
        )
        assert harness.pastes == [] and harness.runs == [], (
            "it is never dictation and never an action"
        )
        assert events.activation_changed.value.value == "on", (
            "a wake phrase said while listening sends no intent and changes nothing"
        )


def test_executors_run_refuses_the_hotword_action_by_contract():
    with pytest.raises(RuntimeError, match="daemon-owned"):
        executors.run(WAKE_CMD, "konsole")


def test_an_arm_down_replays_no_utterance():
    with Seams(frames=[], texts=[]) as harness:
        deliver = harness.make_deliver()
        events.publish(events.ActivationChanged(value="on"))  # listening
        events.drain()
        call_deliver(deliver, "page down")
        events.drain()
        assert len(harness.runs) == 1, "the command ran once"
        call_deliver(deliver, "voice access activate")  # the consumed switch
        events.drain()
        assert [delivery.route for delivery in harness.deliveries] == [
            events.DeliveryRoute.COMMAND,
            events.DeliveryRoute.HOTWORD,
        ], "the command accounted, the switch accounted, the page-down pair never re-fired"
        events.publish(events.ActivationChanged(value="asleep"))
        events.drain()
        assert events.activation_changed.value.value == "asleep", (
            "the arm-down re-entered no switch: under combine_latest the "
            "wake-phrase pair re-emits here and re-claims 'on'"
        )
        events.publish(events.ActivationChanged(value="on"))  # a full toggle
        events.drain()
        assert len(harness.runs) == 1 and harness.pastes == [], (
            "the toggle re-executed and re-pasted nothing"
        )
        assert [delivery.route for delivery in harness.deliveries] == [
            events.DeliveryRoute.COMMAND,
            events.DeliveryRoute.HOTWORD,
        ], "and re-accounted nothing: no replayed refusal, no replayed switch"


@pytest.mark.parametrize("mode", [None, "command", "default", "dictation"])
@pytest.mark.parametrize("phrase", [WAKE_PHRASES[0], SLEEP_PHRASES[0]])
def test_the_hotword_kind_is_recognized_from_every_router_mode(mode, phrase):
    decision = decide.utterance_route(phrase, MAP, mode)
    assert decision.kind == "hotword", f"{phrase!r} under {mode} mode"
    assert decision.hotword == ("wake" if phrase in WAKE_PHRASES else "sleep")


def test_a_locked_desktop_blocks_even_the_wake_phrase():
    with Seams(frames=[], texts=[]) as harness:
        harness.make_session()
        harness.lock_desktop(True)
        deliver = harness.make_deliver()
        call_deliver(deliver, WAKE_PHRASES[0])
        events.drain()
        assert events.IntentAction.WAKE not in harness.intents, (
            "never wake through the lock: the refused wake sends no intent"
        )
        assert events.activation_changed.value.value != "on", "the refused wake claims nothing"
        assert harness.deliveries == [], "the refusal is no delivery"
        blocked = [fields for name, fields in harness.dbg.events if name == "locked"]
        assert (
            len(blocked) == 1
            and blocked[0]["action"] == "blocked"
            and blocked[0]["reason"] == "screen locked"
        ), "one locked fact, the stream's own reason, never the words said"
        harness.live.teardown()


def test_the_gate_match_treats_wake_and_sleep_as_reserved_switches():
    events.seed(events.RouterModeChanged(mode="dictation"))
    try:
        gate_match = make_gate_match(MAP)
        assert gate_match("voice access activate"), (
            "asleep dictation mode still hears the wake phrase"
        )
        assert gate_match("voice access deactivate"), "and the reserved sleep phrase"
        assert not gate_match("page down"), "dictation mode keeps demoting ordinary commands"
    finally:
        events.seed(events.RouterModeChanged(mode="default"))


def test_a_disarm_lands_asleep_and_only_the_next_full_stop_reaches_mic_off():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        sess = harness.make_session()
        assert harness.press() is True
        assert harness.states[-1] == "rec", "the door claimed listening"
        harness.release()  # lane on: the mic stays live, the gate closes
        assert sess.is_open, "disarm = asleep while the lane is on"
        assert harness.states[-1] == "asleep", "the closed gate shows as asleep"
        assert harness.recs[0].stops == 0, "the recorder keeps running behind the closed gate"
        assert any("hotword: asleep" in line for line in harness.logs), "the line names itself"
        harness.release()  # asleep + a second full stop closes the mic (the
        assert not sess.is_open and harness.recs[0].stops == 1
        assert harness.states[-1] == "idle", "mic_off finally says idle"
        sess.teardown()


def test_a_press_from_asleep_is_the_wake_door_on_the_same_session():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        sess = harness.make_session()
        harness.press()
        harness.release()  # asleep
        harness.states.clear()
        harness.logs.clear()
        assert harness.press() is True
        assert sess.is_open, "the gate opened, the session stayed"
        assert harness.states[-1] == "rec", "waking shows the listening state"
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, (
            "one recorder, never a second"
        )
        assert harness.vads[0].resets == 1, "the first press's reset, not another session's"
        listening_logs = [line for line in harness.logs if "listening — the wake phrase" in line]
        assert len(listening_logs) == 1, "the wake is announced once"
        sess.teardown()


def test_the_lane_off_lanes_the_doors_exactly_like_the_pre_lane_daemon():
    with Seams(frames=[silence(0.2)] * 40, texts=[], enabled=False) as harness:
        sess = harness.make_session()
        assert events.activation_changed.value.value == "off", (
            "a disabled lane never sleeps: the seed is off"
        )
        assert harness.press() is True
        assert harness.states[-1] == "rec", "no asleep remap with the lane off"
        harness.release()
        assert not sess.is_open and harness.recs[0].stops == 1, "release is the full close it was"
        assert harness.states[-1] == "idle"
        assert events.activation_changed.value.value == "off"
        sess.teardown()


def test_the_lane_off_wake_phrase_arms_through_the_intent_lane_too():
    with Seams(frames=[silence(0.2)] * 40, texts=[], enabled=False) as harness:
        sess = harness.make_session()
        deliver = harness.make_deliver()
        call_deliver(deliver, "voice access activate")
        assert wait_until(lambda: events.activation_changed.value.value == "on", timeout=8), (
            "the wake intent claimed 'on' with the lane off"
        )
        events.drain()
        assert sess.is_open, "the press ran through the intent lane like any wake"
        assert harness.pastes == [] and harness.runs == [], "still a switch, never an effect"
        sess.teardown()


def test_a_locked_desktop_blocks_the_wake_and_the_wake_after_the_unlock_works():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 60, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        harness.allowed = False  # the desktop locks: the delivery guard refuses
        call_deliver(harness.make_deliver(), "voice access activate")
        events.drain()
        assert events.activation_changed.value.value == "asleep", (
            "a locked utterance never reaches the switch: no wake through the lock"
        )
        assert not sess.is_open, "a refused wake builds no recorder"
        assert harness.states == [], "the tray never blinks to listening"
        assert refusal_facts(harness) == [], "the lock guard answers, not the gate"
        blocked = [fields for name, fields in harness.dbg.events if name == "locked"]
        assert len(blocked) == 1 and blocked[0]["reason"] == "locked-poll", (
            "the guard's blocked route accounts the locked wake attempt"
        )
        harness.allowed = True
        call_deliver(harness.make_deliver(), "voice access activate")
        assert wait_until(lambda: events.activation_changed.value.value == "on", timeout=8)
        events.drain()
        assert sess.is_open, "the wake after the unlock opens the gate"
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, "exactly one session"
        sess.teardown()


def test_a_locked_press_is_refused_and_never_claims_a_state():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 60, texts=[], lock=lock) as harness:
        harness.make_session()
        harness.allowed = False  # the lock guard refuses: press reports no session
        assert harness.press() is False, "the press is refused like a key press would be"
        assert events.activation_changed.value.value == "asleep", (
            "a door never claims a state it did not create"
        )
        refused = [fields for name, fields in harness.dbg.events if name == "gate_decision"]
        assert len(refused) == 1 and refused[0]["allowed"] is False, (
            "the refusal lands as one gate decision event"
        )
        harness.allowed = True
        assert harness.press() is True, "the press after the unlock opens the session"
        assert events.activation_changed.value.value == "on"
        harness.live.teardown()


def test_the_lock_edge_disarms_exactly_like_the_disarm_door():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 200, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        assert harness.press() is True
        harness.lock_desktop(True)  # the guard's confirmed lock edge
        assert wait_until(lambda: events.activation_changed.value.value == "asleep", timeout=8), (
            "the lock edge ran the lane's gate-close, like the key's disarm"
        )
        events.drain()  # the claim's projections have landed
        assert sess.is_open, "the lock closes the gate, it does not stop the session"
        assert harness.recs[0].stops == 0, "the recorder keeps running, like on disarm"
        assert harness.states[-1] == "asleep", "the surfaces show the closed gate"
        assert lock.poll is True, "the guard twin moved with the stream"
        harness.lock_desktop(False)  # the unlock confirms
        events.drain()
        assert events.activation_changed.value.value == "asleep", (
            "no auto-rearm: the unlock claims nothing"
        )
        assert harness.states[-1] == "asleep", "and it moves no surface"
        assert harness.press() is True, "the user's door re-arms"
        assert events.activation_changed.value.value == "on"
        sess.teardown()


def test_the_lock_edge_on_an_asleep_session_is_the_full_stop():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 200, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        harness.press()
        harness.release()  # asleep, session live
        harness.states.clear()
        harness.lock_desktop(True)  # the lock edge acts as the stop door
        assert wait_until(lambda: events.activation_changed.value.value == "off", timeout=8), (
            "asleep + lock ran the lane's full close, like the stop door"
        )
        events.drain()  # the claim's projections have landed
        assert not sess.is_open, "asleep + lock closes the mic, like asleep + stop"
        assert harness.recs[0].stops == 1, "the recorder was stopped by the disarm"
        assert harness.states[-1] == "idle", "the surfaces show idle"
        harness.lock_desktop(False)  # the unlock confirms: it opens nothing
        events.drain()
        time.sleep(0.1)  # a quiet interval: any auto-resume would show by now
        assert not sess.is_open and harness.states[-1] == "idle", (
            "the unlock reopens nothing — no auto-resume"
        )
        assert harness.press() is True, "the user's press opens the session"
        assert len(harness.recs) == 2 and harness.recs[1].starts == 1, (
            "a new recorder, the wake door working after the unlock"
        )
        sess.teardown()


def test_a_key_press_and_a_spoken_wake_arriving_together_wake_exactly_once():
    with Seams(frames=[silence(0.2)] * 60, texts=[]) as harness:
        sess = harness.make_session()
        deliver = harness.make_deliver()
        harness.press()
        harness.release()  # asleep on the live session
        harness.logs.clear()
        start = threading.Barrier(2)
        results: list[tuple[str, object]] = []

        def run_raced(name, door_call):
            start.wait(5)
            results.append((name, door_call()))

        press_thread = threading.Thread(target=run_raced, args=("press", harness.press))
        wake_thread = threading.Thread(
            target=run_raced,
            args=("wake", lambda: call_deliver(deliver, "voice access activate")),
        )
        press_thread.start()
        wake_thread.start()
        press_thread.join(5)
        wake_thread.join(5)
        assert sorted(results) == [("press", True), ("wake", "")], "both doors completed"
        assert wait_until(lambda: events.activation_changed.value.value == "on", timeout=8), (
            "the wake happened"
        )
        events.drain()
        listening_logs = [line for line in harness.logs if "listening — the wake phrase" in line]
        assert len(listening_logs) == 1, "exactly one wake happened"
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, "still exactly one session"
        sess.teardown()


def test_a_queued_effect_refuses_at_the_closed_gate_while_work_already_handed_to_a_subprocess_finishes():
    parked = []
    with Seams(frames=[], texts=[]) as harness:
        deliver = harness.make_deliver()
        harness.run_entered = threading.Event()
        harness.run_hold = threading.Event()
        events.publish(events.ActivationChanged(value="asleep"))
        events.drain()
        call_deliver(deliver, "page down")
        events.drain()
        assert harness.runs == [] and harness.pastes == [], "the closed gate ran nothing"
        assert len(refusal_facts(harness)) == 1, "the gate refused it, once, as a fact"
        daemon_mod.threading = _ParkedThreads(parked)
        try:
            events.publish(events.ActivationChanged(value="on"))
            events.drain()
            utterance_1 = threading.Thread(target=deliver, args=("page down",))
            utterance_1.start()
            assert harness.run_entered.wait(5), "the first effect is inside the executor"
            utterance_2 = threading.Thread(target=deliver, args=("write a haiku about rivers",))
            utterance_2.start()
            assert wait_until(lambda: len(parked) == 2, timeout=5), (
                "both deliver calls parked: the second utterance was accepted "
                "and its effect queued behind the held executor"
            )
            events.publish(events.ActivationChanged(value="asleep"))
            assert events.drain(10), "the off edge dispatched while it was queued"
            assert not parked[1].is_set() and harness.pastes == [], (
                "the closed gate fires nothing while the lane thread is held — "
                "the queued utterance neither runs nor is answered early"
            )
            harness.run_hold.set()
            utterance_1.join(10)
            utterance_2.join(10)
        finally:
            harness.run_hold.set()  # free the lane thread whatever failed above
            daemon_mod.threading = threading
        assert not utterance_1.is_alive() and not utterance_2.is_alive()
        events.drain()  # the queued refusal's bus fact has landed
        assert len(harness.runs) == 1, (
            "only the effect already inside the executor ran — the queued "
            "utterance reached the lane with the gate closed and never started"
        )
        assert harness.pastes == [], "the refused utterance never pasted"
        assert len(refusal_facts(harness)) == 2, (
            "the closed gate refused both utterances, once each: the queued "
            "one is a refusal fact, not silence"
        )
        events.publish(events.ActivationChanged(value="on"))
        events.drain()
        assert len(harness.runs) == 1 and harness.pastes == [], (
            "re-arming replays nothing: the refused utterance left the gate"
        )


def test_asleep_refuses_a_command_segment_and_changes_nothing():
    frames = [burst(0.4), silence(0.4)]
    hold = threading.Event()
    with Seams(frames=frames, texts=["page down"]) as harness:
        harness.engine_gates = [hold]  # the segment is ready before the doors move
        sess, _deliver = harness.wire_deliver()
        assert harness.press() is True
        harness.release()  # the disarm lands asleep, the worker keeps running
        hold.set()  # only now the transcription reaches the gate: asleep, deterministically
        assert wait_until(lambda: refusal_facts(harness) != [], timeout=8), (
            "the asleep 'page down' segment dies at the gate, as one bus fact"
        )
        events.drain()
        assert harness.pastes == [] and harness.runs == [], "nothing executed while asleep"
        assert sess.is_open, "the refusal changed nothing"
        assert events.activation_changed.value.value == "asleep"
        sess.teardown()


def test_the_wake_phrase_segment_arms_delivery_and_the_next_segment_pastes():
    frames = [burst(0.4), silence(0.4), burst(0.4), silence(0.4)]
    hold = threading.Event()
    hold2 = threading.Event()
    with Seams(frames=frames, texts=["Voice Access Activate", "hello world"]) as harness:
        harness.engine_gates = [hold, hold2]
        sess, _deliver = harness.wire_deliver()
        assert harness.press() is True
        harness.release()  # asleep with the worker live
        hold.set()  # the wake phrase now reaches the closed gate
        assert wait_until(lambda: events.activation_changed.value.value == "on", timeout=8), (
            "the wake segment's intent claimed the gate"
        )
        assert any("listening — the wake phrase" in line for line in harness.logs), (
            "the wake names itself"
        )
        events.drain()  # the claim's projections have landed: the deliver lane pairs "on"
        hold2.set()  # segment 2 rides the gate the pump already carried open
        assert wait_until(lambda: "hello world" in " ".join(harness.pastes), timeout=8), (
            "after the wake, dictation flows"
        )
        sess.teardown()


def test_the_surfaces_all_carry_the_asleep_state_visually_distinctly():
    assert "asleep" in tray_mod._STATES, "the tray knows the state"
    assert tuple(tray_mod._STATES) == statusbus.CAPTURE_STATES, (
        "tray and status bus share one vocabulary"
    )
    assert "asleep" not in statusbus.ARMED_CAPTURE_STATES, (
        "an asleep pipeline's silence is its by-design quiet, not a watchdog alarm"
    )
    image = tray_mod._state_image("asleep")
    assert image.height == 44 and image.width >= image.height, "the HiDPI asleep asset"
    box = image.getbbox()
    assert (box[3] - box[1]) / image.height >= 0.9, "the glyph fills the canvas"
    mid = image.getpixel(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))
    assert mid[0] > 180 and 110 < mid[1] < 200 and mid[2] < 110, (
        f"asleep is amber, distinct from gray idle, got {mid[:3]}"
    )
    heading, _detail, muted, _hold = toast.MIC_EVENTS["asleep"]
    assert heading == "Asleep" and muted is False, (
        "the mic card says asleep and never claims a muted mic"
    )


def test_the_state_streams_replay_their_declared_initial_value():
    for stream in (
        events.activation_changed,
        events.mic_arm_state_changed,
        events.router_mode_changed,
    ):
        assert isinstance(stream, BehaviorSubject), f"{type(stream.value).__name__} replays"
        assert stream.value is not None, f"{type(stream.value).__name__} has an initial value"
    assert isinstance(events.stop_requested, BehaviorSubject), (
        "the stop is state, so a late joiner sees it"
    )
    assert events.stop_requested.value.value is False, "declared initial value"
    stop_edge = events.stop_requested.pipe(op.filter(lambda event: event.value))
    seen = []
    ended = []
    events.segment_shown.pipe(op.take_until(stop_edge)).subscribe(
        seen.append, on_completed=lambda: ended.append(True)
    )
    events.publish(events.SegmentShown(text="shown", kind="dictation", confirmed=False))
    events.drain()
    assert len(seen) == 1 and ended == [], "the replayed False never ends a guarded subscription"
    events.publish(events.StopRequested(value=True))
    events.drain()
    assert ended == [True], "the True value ends the guard"
    events.publish(events.SegmentShown(text="after the stop", kind="dictation", confirmed=False))
    events.drain()
    assert len(seen) == 1, "nothing crosses after the stop"
    late_seen = []
    events.segment_shown.pipe(op.take_until(stop_edge)).subscribe(late_seen.append)
    events.publish(events.SegmentShown(text="late", kind="dictation", confirmed=False))
    events.drain()
    assert late_seen == [], "a subscription made after the stop joins at True and ends at once"
    events.publish(events.StopRequested(value=False))
    events.drain()


def test_the_shipped_map_carries_all_eight_hotword_phrases_verbatim():
    shipped = load_map(REPO / "grammar" / "commands.toml")
    for phrase in WAKE_PHRASES:
        cmd = shipped.match_command(phrase)
        assert cmd is not None and cmd.action == "hotword" and cmd.target == "wake", phrase
    for phrase in SLEEP_PHRASES:
        cmd = shipped.match_command(phrase)
        assert cmd is not None and cmd.action == "hotword" and cmd.target == "sleep", phrase
    assert HOTWORD_TARGETS == ("wake", "sleep")
