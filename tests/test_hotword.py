#!/usr/bin/env python
"""tests/test_hotword.py — the VS-35 hotword wake lane, synthetic proof.

Run:  <venv>/bin/python -m pytest tests/test_hotword.py  (fakes only: the
LiveSession runs on the recorder/VAD/engine doubles from _support, the
screen-lock guard is a fake gate with the delivery ruling patched the way
the other daemon suites patch it, and deliver runs behind the
paste/focus/executor seams tests/test_commands.py uses).

Proven:
  1. [activation].hotword_enabled: absent -> true (the shipped default),
     explicit false is read as false, a non-bool raises at startup;
  2. deliver() with the gate closed (asleep) refuses every command and
     dictation result — no executor, no paste — logging one named refusal
     line per closed-gate period and counting the rest; the words said
     never reach the line;
  3. each of the four wake phrases passes the closed gate and routes to
     the wake door; each of the four sleep phrases routes to the sleep
     door when the gate is open; wake/sleep phrases never paste and never
     reach executors.run, which refuses the action by contract;
  4. decide.utterance_route returns the reserved "hotword" kind from every
     router mode and never while locked; make_gate_match treats the
     phrases as reserved like the mode switches;
  5. the LiveSession doors: press_asleep opens the session with the gate
     closed and the tray saying "asleep"; wake opens the gate on the SAME
     session (one recorder, no VAD re-reset); enter_asleep closes it again
     with the recorder still live; while the lane is on a disarm lands
     asleep, and the full stop still reaches mic_off; with the lane off
     press/release behave exactly like the pre-lane daemon;
  6. the LockGate refuses a spoken wake on a locked desktop exactly like a
     key press: one refused wake logs its reason, writes the "wake" event,
     keeps the gate closed and the session intact, and the wake after the
     unlock opens it; an asleep session the lock killed re-opens ASLEEP on
     the unlock edge;
  7. the handoff races: a key press and a spoken wake arriving together
     wake exactly once; a sleep phrase landing while the worker holds a
     mid-dictation transcript makes that transcript die at the routing
     gate (refused, not pasted late) and the session keeps running; a
     refused wake stays refused and the next one opens exactly one
     session;
  8. the threaded end to end: while asleep a "page down" segment changes
     nothing, the wake-phrase segment arms delivery, and the next
     segment's text pastes;
  9. the surfaces: "asleep" is in the tray and status-bus vocabularies,
     its icon is the amber megaphone, its mic card is unmuted, and the
     silence watchdog does not claim the asleep state as armed.
"""

from __future__ import annotations

import array
import contextlib
import io
import math
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linux_voice_access.tray as tray_mod
from linux_voice_access import decide
from linux_voice_access import daemon as daemon_mod
from linux_voice_access import executors, statusbus, toast
from linux_voice_access.daemon import (
    HOTWORD_TARGETS,
    HotwordGate,
    LiveSession,
    activation_hotword_config,
    make_deliver,
    make_gate_match,
)
from linux_voice_access.grammar import Command, CommandMap, load_map
from linux_voice_access.stt.engines import SAMPLE_RATE

from _support import FakeRec, FakeVad, wait_until

REPO = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- fixtures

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


def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    """Sine 'speech': loud enough for the fake VAD's amplitude rule."""
    total = int(dur_s * SAMPLE_RATE)
    return array.array(
        "h",
        (int(level * math.sin(2 * math.pi * freq * step / SAMPLE_RATE)) for step in range(total)),
    ).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


class StubEngine:
    """transcribe((sr, samples)) -> the next scripted text; entered/gate
    let a test hold the worker inside transcribe() (sleep-mid-dictation)."""

    def __init__(self, texts, gate=None, entered=None) -> None:
        self._texts = iter(texts)
        self._gate = gate
        self._entered = entered

    def transcribe(self, source) -> str:
        if self._entered is not None:
            self._entered.set()
        if self._gate is not None:
            self._gate.wait(10)
        return next(self._texts, "")


class FakeLock:
    """Duck-typed LockGate: one cached answer, never a thread."""

    def __init__(self) -> None:
        self.poll: bool | None = False

    def is_locked(self) -> bool | None:
        return self.poll


class RecDbg:
    """Records the debug events the lane emits without touching a disk."""

    enabled = False

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.context: dict = {}

    def event(self, name: str, **fields) -> None:
        self.events.append((name, fields))

    def frame(self, frame: bytes) -> None:
        pass


class Seams:
    """The production calls around LiveSession and deliver, recorded, plus
    the run()-shaped wiring: one gate, deliver as the worker's paste sink,
    and an on_hotword door that drives the session the way the daemon
    does. Exits restore every patch."""

    def __init__(self, frames, texts, lock=None, enabled=True):
        self.frames = frames
        self.texts = texts
        self.lock = lock
        self.enabled = enabled
        self.allowed = True  # the delivery_allowed ruling
        self.recs: list[FakeRec] = []
        self.vads: list[FakeVad] = []
        self.states: list[str] = []
        self.logs: list[str] = []
        self.pastes: list[str] = []
        self.runs: list = []
        self.doors: list[str] = []
        self.dbg = RecDbg()
        self.gate = HotwordGate(enabled)
        self.engine_gate: threading.Event | None = None
        self.engine_entered: threading.Event | None = None
        self.live: LiveSession | None = None
        self._saved = {}

    def _new_rec(self) -> FakeRec:
        rec = FakeRec(self.frames)
        self.recs.append(rec)
        return rec

    def make_session(self, paste=None):
        vad = FakeVad(4800)
        self.vads.append(vad)
        engine = StubEngine(self.texts, self.engine_gate, self.engine_entered)
        self.live = LiveSession(
            set_state=self.states.append,
            engine=engine,
            paste=paste if paste is not None else self.pastes.append,
            emit=lambda text: None,
            recorder=self._new_rec,
            stream_vad=lambda: vad,
            log=self.logs.append,
            lock_gate=self.lock,
            hotword=self.gate,
            dbg=self.dbg,
        )
        return self.live

    def make_deliver(self):
        return make_deliver(
            MAP,
            750,
            "ctrl+v",
            {},
            hotword=self.gate,
            on_hotword=self._door,
        )

    def _door(self, name: str) -> None:
        """The run()-wiring twin of the spoken wake/sleep doors."""
        self.doors.append(name)
        if self.live is None:
            return
        if name == "wake":
            self.live.wake()
        elif self.gate.enabled:
            self.live.enter_asleep()
        else:
            self.live.release()

    def wire_deliver(self):
        """The real wiring: the worker's paste sink IS deliver, deliver's
        hotword door drives this session."""
        return self.make_session(paste=self.make_deliver())

    def delivery_ruling(self, gate, wm_class):
        if self.allowed:
            return True, ""
        return False, "locked-poll"

    def __enter__(self):
        for mod, name in (
            (daemon_mod, "paste_text"),
            (daemon_mod, "focused_window_class"),
            (daemon_mod, "overview_active"),
            (daemon_mod, "delivery_allowed"),
            (executors, "run"),
        ):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon_mod.paste_text = lambda text, **kwargs: self.pastes.append(text)
        daemon_mod.focused_window_class = lambda: "konsole"
        daemon_mod.overview_active = lambda: False
        daemon_mod.delivery_allowed = self.delivery_ruling
        executors.run = lambda cmd, app_class, **kwargs: self.runs.append((cmd, app_class))
        return self

    def __exit__(self, *exc):
        for (mod, name), fn_value in self._saved.items():
            setattr(mod, name, fn_value)
        return False


def call_deliver(deliver, text: str) -> str:
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        deliver(text)
    return err.getvalue()


# ----------------------------------------------- 1. the config reader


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


# ------------------------------------------- 2. the closed routing gate


def test_asleep_refuses_the_command_and_the_dictation_with_one_named_line_each_period():
    with Seams(frames=[], texts=[]) as harness:
        deliver = harness.make_deliver()
        harness.gate.asleep = True
        first = call_deliver(deliver, "page down")
        second = call_deliver(deliver, "write a haiku about rivers")
        third = call_deliver(deliver, "voice access deactivate")
        assert harness.pastes == [] and harness.runs == [], "asleep: no paste, no executor"
        assert "asleep — utterance refused" in first, "the first refusal is named"
        assert "asleep — utterance refused" not in second, "the rest are counted, not printed"
        assert "asleep — utterance refused" not in third, (
            "even the sleep phrase is refused while asleep: it is not a wake phrase"
        )
        assert harness.gate.refusals == 3, "every refusal counted"
        for line in (first, second, third):
            assert "haiku" not in line and "page down" not in line, (
                "the refusal lines never carry the words said"
            )


def test_the_closed_period_ends_with_one_counted_summary():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        deliver = harness.make_deliver()  # captures the same gate the session gets
        sess = harness.make_session()
        harness.gate.asleep = True  # simulate: asleep with audio already refused
        call_deliver(deliver, "page down")
        call_deliver(deliver, "hello there")
        assert harness.gate.refusals == 2
        sess.press_asleep()  # the asleep door ends the previous period...
        summary = [line for line in harness.logs if "asleep period ended" in line]
        # ... press_asleep opens on a fresh period: the old count is named.
        assert len(summary) == 1 and "2 utterances refused" in summary[0], (
            "the period ends with one counted summary, on the session's own log"
        )
        assert sess.wake() is True
        assert [line for line in harness.logs if "asleep period ended" in line] == summary, (
            "the fresh period had nothing to report"
        )
        sess.teardown()


# --------------------------------------------- 3. the reserved phrases


@pytest.mark.parametrize("phrase", WAKE_PHRASES)
def test_each_wake_phrase_passes_the_closed_gate_and_nothing_else_routes(phrase):
    with Seams(frames=[], texts=[]) as harness:
        deliver = harness.make_deliver()
        harness.gate.asleep = True
        log = call_deliver(deliver, phrase)
        assert harness.doors == ["wake"], f"{phrase!r}: routes to the wake door"
        assert harness.pastes == [] and harness.runs == [], (
            f"{phrase!r}: never pasted, never executed"
        )
        assert harness.gate.refusals == 0, f"{phrase!r}: the wake is not a refusal"
        assert "asleep — utterance refused" not in log, f"{phrase!r}: passes the gate"


@pytest.mark.parametrize("phrase", SLEEP_PHRASES)
def test_each_sleep_phrase_routes_to_the_sleep_door_with_the_gate_open(phrase):
    with Seams(frames=[], texts=[]) as harness:
        harness.gate.asleep = False
        deliver = harness.make_deliver()
        log = call_deliver(deliver, phrase)
        assert harness.doors == ["sleep"], f"{phrase!r}: routes to the sleep door"
        assert harness.pastes == [] and harness.runs == [], (
            f"{phrase!r}: daemon-owned, not executable"
        )
        assert "hotword switch to" not in log, f"{phrase!r}: a real target, not a typo"


def test_a_wake_phrase_said_while_listening_is_consumed_not_executed():
    with Seams(frames=[], texts=[]) as harness:
        harness.gate.asleep = False
        deliver = harness.make_deliver()
        call_deliver(deliver, "voice access activate")
        assert harness.doors == ["wake"], "the open router still routes the reserved phrase"
        assert harness.pastes == [] and harness.runs == [], (
            "it is never dictation and never an action"
        )


def test_executors_run_refuses_the_hotword_action_by_contract():
    with pytest.raises(RuntimeError, match="daemon-owned"):
        executors.run(WAKE_CMD, "konsole")


# --------------------------------- 4. the router and the gate predicate


@pytest.mark.parametrize("mode", [None, "command", "default", "dictation"])
@pytest.mark.parametrize("phrase", [WAKE_PHRASES[0], SLEEP_PHRASES[0]])
def test_the_hotword_kind_is_recognized_from_every_router_mode(mode, phrase):
    decision = decide.utterance_route(phrase, MAP, mode)
    assert decision.kind == "hotword", f"{phrase!r} under {mode} mode"
    assert decision.hotword == ("wake" if phrase in WAKE_PHRASES else "sleep")


def test_a_locked_desktop_blocks_even_the_wake_phrase():
    decision = decide.utterance_route(WAKE_PHRASES[0], MAP, None, locked=True)
    assert decision.kind == "blocked", "never wake through the lock"


def test_the_gate_match_treats_wake_and_sleep_as_reserved_switches():
    router_mode = daemon_mod.RouterMode("dictation")
    gate_match = make_gate_match(MAP, router_mode)
    assert gate_match("voice access activate"), "asleep dictation mode still hears the wake phrase"
    assert gate_match("voice access deactivate"), "and the reserved sleep phrase"
    assert not gate_match("page down"), "dictation mode keeps demoting ordinary commands"


# ------------------------------------------------------ 5. the doors


def test_press_asleep_opens_the_pipeline_with_the_gate_closed():
    with Seams(frames=[silence(0.2)] * 20, texts=[]) as harness:
        sess = harness.make_session()
        assert sess.press_asleep() is True
        assert harness.states[-1] == "asleep", "the tray says asleep, not rec"
        assert sess.is_open and sess.asleep
        assert any("hotword: asleep" in line for line in harness.logs), "the line names itself"
        sess.teardown()


def test_wake_opens_the_gate_on_the_same_session_not_a_second_one():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        sess = harness.make_session()
        sess.press_asleep()
        harness.states.clear()
        assert sess.wake() is True
        assert not sess.asleep and sess.is_open, "the gate opened, the session stayed"
        assert harness.states[-1] == "rec", "waking publishes the listening state"
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, "one recorder, never a second"
        assert harness.vads[0].resets == 1, "press_asleep's reset, not another session's"
        listening_logs = [line for line in harness.logs if "listening — the wake phrase" in line]
        assert len(listening_logs) == 1, "the wake is announced once"
        sess.teardown()


def test_enter_asleep_closes_the_gate_with_the_recorder_still_live():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        sess = harness.make_session()
        sess.press()  # a door press: listening
        assert harness.states[-1] == "rec"
        sess.enter_asleep()
        assert sess.asleep and sess.is_open, "asleep, not off"
        assert harness.states[-1] == "asleep", "the closed gate shows as asleep"
        assert harness.recs[0].stops == 0 and not harness.recs[0].stopped, (
            "the recorder keeps running behind the closed gate"
        )
        sess.teardown()


def test_a_disarm_lands_asleep_and_only_the_next_full_stop_reaches_mic_off():
    with Seams(frames=[silence(0.2)] * 40, texts=[]) as harness:
        sess = harness.make_session()
        sess.press()
        sess.release()  # lane on: the mic stays live, the gate closes
        assert sess.is_open and sess.asleep, "disarm = asleep while the lane is on"
        assert harness.recs[0].stops == 0 and harness.states[-1] == "asleep"
        sess.release()  # the second full stop: asleep + release closes the
        # mic (the toggle brain presses to wake from asleep instead; this
        # is the defensive stop path, like kill/exit)
        assert not sess.is_open and harness.recs[0].stops == 1
        assert harness.states[-1] == "idle", "mic_off finally says idle"


def test_the_lane_off_lanes_the_doors_exactly_like_the_pre_lane_daemon():
    with Seams(frames=[silence(0.2)] * 40, texts=[], enabled=False) as harness:
        sess = harness.make_session()
        assert harness.gate.enabled is False and harness.gate.asleep is False, (
            "a disabled lane never sleeps on its own"
        )
        assert sess.press() is True
        assert harness.states[-1] == "rec", "no asleep remap with the lane off"
        sess.release()
        assert not sess.is_open and harness.recs[0].stops == 1, "release is the full close it was"
        assert harness.states[-1] == "idle"
        assert sess.press_asleep() is True, "even an asleep press opens listening"
        assert not sess.asleep, "the lane refuses to sleep with the feature off"
        sess.release()


# ------------------------------------------------ 6. the lock refusal


def test_a_locked_desktop_refuses_the_wake_and_the_wake_after_the_unlock_works():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 60, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        sess.press_asleep()
        harness.allowed = False  # the desktop locks: the guard now refuses
        assert sess.wake() is False, "the wake is refused like a key press would be"
        assert sess.asleep and sess.is_open, "the refusal leaves the asleep session intact"
        assert harness.states[-1] == "asleep", "the tray never blinks to listening"
        refused = [line for line in harness.logs if "wake refused" in line]
        assert len(refused) == 1 and "locked-poll" in refused[0], "one named refusal line"
        wake_events = [fields for name, fields in harness.dbg.events if name == "wake"]
        assert len(wake_events) == 1 and wake_events[0]["allowed"] is False, (
            "the refusal lands as a wake event"
        )
        harness.allowed = True
        assert sess.wake() is True, "the wake after the unlock opens the gate"
        assert not sess.asleep
        sess.teardown()


def test_the_unlock_edge_reopens_an_asleep_session_still_asleep():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 200, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        assert sess.press_asleep() is True
        lock.poll = True  # the desktop locks: the frame loop aborts
        assert wait_until(lambda: not sess.is_open and harness.states[-1] == "idle"), (
            "the lock tears the asleep session down like any session"
        )
        lock.poll = False
        sess.rearm_after_unlock()
        assert sess.is_open and sess.asleep, "the re-armed session re-opens ASLEEP"
        assert harness.states[-1] == "asleep", "and the tray says so"
        assert len(harness.recs) == 2 and harness.recs[1].stops == 0, "a new recorder, running"
        sess.teardown()


# --------------------------------------------------- 7. the races


def test_a_key_press_and_a_spoken_wake_arriving_together_wake_exactly_once():
    with Seams(frames=[silence(0.2)] * 60, texts=[]) as harness:
        sess = harness.make_session()
        sess.press_asleep()
        start = threading.Barrier(2)
        results: list[bool] = []

        def run_door(door_fn):
            start.wait(5)
            results.append(door_fn())

        press_thread = threading.Thread(target=run_door, args=(sess.press,))
        wake_thread = threading.Thread(target=run_door, args=(sess.wake,))
        press_thread.start()
        wake_thread.start()
        press_thread.join(5)
        wake_thread.join(5)
        assert results == [True, True], "both doors report a listening daemon"
        assert not sess.asleep
        listening_logs = [line for line in harness.logs if "listening — the wake phrase" in line]
        assert len(listening_logs) == 1, "exactly one wake happened"
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, "still exactly one session"
        sess.teardown()


def test_a_sleep_phrase_during_a_dictation_kills_that_transcript_at_the_gate():
    entered = threading.Event()
    hold = threading.Event()
    frames = [burst(0.4), silence(0.4)]
    with Seams(frames=frames, texts=["the dictated words"]) as harness:
        harness.engine_entered, harness.engine_gate = entered, hold
        sess = harness.wire_deliver()  # the worker's paste IS deliver
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            sess.press()  # listening
            assert entered.wait(5), "the worker holds the transcript mid-engine"
            sess.enter_asleep()  # the sleep phrase lands mid-dictation
            hold.set()
            assert wait_until(
                lambda: "asleep — utterance refused" in stderr_buf.getvalue(), timeout=8
            ), "the in-flight transcript is refused at the routing gate"
        assert harness.pastes == [], "the dictated words never reach any paste path"
        assert sess.is_open and sess.asleep, "the session keeps running asleep"
        sess.teardown()


def test_a_refused_wake_opens_exactly_one_session_once_the_unlock_lands():
    lock = FakeLock()
    with Seams(frames=[silence(0.2)] * 60, texts=[], lock=lock) as harness:
        sess = harness.make_session()
        harness.allowed = False
        assert sess.wake() is False, "wake with no session, locked: refused"
        assert harness.recs == [], "a refused wake builds no recorder"
        harness.allowed = True
        assert sess.wake() is True
        assert len(harness.recs) == 1 and harness.recs[0].starts == 1, "exactly one session after"
        assert not sess.asleep, "the lane-on wake arrives listening"
        sess.teardown()


# ------------------------------------------- 8. the threaded end to end


def test_asleep_refuses_a_command_segment_and_changes_nothing():
    frames = [burst(0.4), silence(0.4)]
    with Seams(frames=frames, texts=["page down"]) as harness:
        sess = harness.wire_deliver()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            sess.press_asleep()
            assert wait_until(
                lambda: "asleep — utterance refused" in stderr_buf.getvalue(), timeout=8
            ), "the asleep 'page down' segment dies at the gate"
        assert harness.pastes == [] and harness.runs == [], "nothing executed while asleep"
        assert sess.is_open and sess.asleep, "the refusal changed nothing"
        sess.teardown()


def test_the_wake_phrase_segment_arms_delivery_and_the_next_segment_pastes():
    frames = [burst(0.4), silence(0.4), burst(0.4), silence(0.4)]
    with Seams(frames=frames, texts=["Voice Access Activate", "hello world"]) as harness:
        sess = harness.wire_deliver()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            sess.press_asleep()
            assert wait_until(lambda: not sess.asleep, timeout=8), "the wake segment opened the gate"
            assert any("listening — the wake phrase" in line for line in harness.logs), (
                "the wake names itself"
            )
            assert wait_until(lambda: "hello world" in " ".join(harness.pastes), timeout=8), (
                "after the wake, dictation flows"
            )
        sess.teardown()


# ------------------------------------------------------ 9. surfaces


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


def test_the_shipped_map_carries_all_eight_hotword_phrases_verbatim():
    shipped = load_map(REPO / "grammar" / "commands.toml")
    for phrase in WAKE_PHRASES:
        cmd = shipped.match_command(phrase)
        assert cmd is not None and cmd.action == "hotword" and cmd.target == "wake", phrase
    for phrase in SLEEP_PHRASES:
        cmd = shipped.match_command(phrase)
        assert cmd is not None and cmd.action == "hotword" and cmd.target == "sleep", phrase
    assert HOTWORD_TARGETS == ("wake", "sleep")
