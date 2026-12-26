#!/usr/bin/env python
"""tests/test_lockgate.py — screen-lock guard, synthetic proof.

Run:  <venv>/bin/python tests/test_lockgate.py   (plain script, no framework,
matching the bench style)

The container has no logind session, no loginctl, no X and no KDE locker, so
every host touch is injected: the gate's probe is a fake (or a fake
subprocess.run around the real loginctl parser), the focused window class is the
patched focused_window_class seam the other daemon tests already patch (daemon's
and session's),
and LiveSession runs on recorder/VAD/engine doubles like tests/test_rescue.py.

Proven:
  1. poll_locked_hint: exact argv + 2 s timeout, yes/no -> True/False, and every
     failure shape (garbage, empty, non-zero exit, timeout, missing binary,
     killed) -> None with no raise; a custom timeout reaches the subprocess;
  2. the cached-value rule: a poll failure keeps the last confirmed answer, a
     last confirmation older than unknown_after_s becomes unknown (None), a
     later answer restores it, and the flip to unknown is logged once; a raising
     probe is a failure, never a crash;
  3. the poller subscription: start() arms the interval poll (twice arms
     once), stop() disarms it and is idempotent, and a probe that raises
     never kills the poller;
  4. delivery_allowed's whole decision table (9 combinations), including both
     disagree shapes, each of which logs BOTH readings through the gate's
     injected log callable;
  5. press() refuses before the recorder is built (nothing captured, so nothing
     to discard) and puts the capture state back to idle;
 6. the screen lock is a gate stream, not a session event (VS-129 phase 2):
     a lock arriving mid-hold never stops the reader or the worker — the
     session keeps streaming frames and transcribing — but every finished
     utterance is refused at the routing gate as its fact: nothing pastes,
     nothing emits, no deliver event, one locked(blocked) event per
     utterance. The owner's release then closes the still-live session
     normally, and after the unlock the next press opens a fully working
     session: a new recorder, streaming frames, a segment reaching the
     paste seam. An unknown poll is not a lock and closes nothing;
 7. the rescue lane refuses a matched command before the paste, leaves the
    delivered ledger untouched, never reports fired — and still fires when
    unlocked;
 8. make_deliver refuses the keys, paste and overview-typing routes before any
    clipboard write or injection, honours disagree/unknown, and an allowed
    guarded utterance costs exactly one focused-window query;
 9. every refusal lands as a "locked" event that satisfies the real
    debuglog.EVENTS contract, and lock_gate=None changes nothing at all;
 10. press-arrival telemetry: press
     writes a "gate_decision" event (poll, wm_class, allowed, reason) whenever the guard
     is wired, and with no session open DebugLog.event() still persists the
     line, to <capture root>/orphan-events.jsonl — a press-time refusal happens
     BEFORE open_session, which is why the owner's wedged run showed nothing at
     all in any capture;
 11. the field cycle through the daemon press/release seam in voice-detection mode:
     open, the lock lands (the gate closes; the lane's disarm — twin of the
     lock-edge row — ends the session like any disarm), a press while still
     locked is refused, unlock, press opens a NEW session, press closes it —
     no silent stop, no auto-rearm;
 12. the guard's output (the changes stream): every CONFIRMED answer
     different from the last announced one is announced once, a poll failure
     and the stale flip to unknown announce nothing, and a raising handler is
     logged and never kills the poller;
 13. nothing rearms itself: after a refused press the unlock announces
     False and opens nothing — the owner's press is what opens the
     session. (The lane-level lock-disarms-like-a-door tests live in
     tests/test_hotword.py, on the activation lane.)
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon
from linux_voice_access import events
from linux_voice_access import executors
from linux_voice_access import lockgate
from linux_voice_access import session
from linux_voice_access.daemon import make_deliver
from linux_voice_access.session import LiveSession
from linux_voice_access.debuglog import EVENTS, DebugLog, open_line_writer
from linux_voice_access.grammar import Command, CommandMap
import pytest
import reactivex as rx
from reactivex import operators as op
from linux_voice_access.lockgate import (
    DEFAULT_PROBE_TIMEOUT_S,
    LOCKER_WM_CLASS,
    LockGate,
    delivery_allowed,
    poll_locked_hint,
)

from _support import FakeRec, wait_until

# Spellings that are part of the capture contract, spelled out here rather than
# imported: a rename in the shipped code must fail a check, not the import.
ORPHAN_EVENTS = "orphan-events.jsonl"  # DebugLog's sessionless event file
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

# ------------------------------------------------------------------- doubles


class GateSpy:
    """DebugLog-shaped event sink: enabled=True so the daemon's debug branches
    run, and every event(ev, **fields) call is asserted against the REAL
    debuglog.EVENTS contract (an unknown event name or field fails right here,
    so this file also proves the "locked" event is contractual)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.enabled = True
        self.context: dict = {}
        # A line consumer attaches itself, exactly like DebugLog does.
        self._bus = open_line_writer(self, until=rx.never())

    def open_session(self, mode: str, live: bool, cfg) -> str:
        return "s1"

    def close_session(self) -> None:
        pass

    def frame(self, frame: bytes) -> None:
        pass

    def segment_file(self, g: str, pcm: bytes) -> str:
        return f"seg-{g}.wav"

    def event(self, ev: str, **fields) -> None:
        assert ev in EVENTS, ev
        assert set(fields) <= set(EVENTS[ev]), (ev, sorted(fields))
        self.events.append((ev, fields))

    def locked(self) -> list[dict]:
        events.drain()  # the pump has delivered every publish made so far
        return [f for e, f in self.events if e == "locked"]

    def named(self, ev: str) -> list[dict]:
        events.drain()  # the pump has delivered every publish made so far
        return [f for e, f in self.events if e == ev]


class SilentVad:
    """StreamVad stand-in that never emits an utterance: these checks are about
    what must NOT happen, and silence keeps that unambiguous. Kept local — the
    shared FakeVad takes end_n and pops a segment on loud frames, which is the
    opposite of the silence these checks rely on."""

    def __init__(self) -> None:
        self.bounds_out: list = []
        self.resets = 0
        self.closed = 0

    def reset(self) -> None:
        self.resets += 1

    def feed(self, frame: bytes) -> list[list[float]]:
        return []

    def in_utterance(self) -> bool:
        return False

    def flush(self) -> list[float]:
        return []

    def close(self) -> None:
        self.closed += 1


class SpyEngine:
    """Primary engine: records every call — the muted locked session
    proves the worker keeps calling it, while nothing pastes."""

    def __init__(self) -> None:
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        self.sizes.append(len(source[1]))
        return "spoken words"


class ScriptGate:
    """CommandGate seam: one scripted answer, call count recorded."""

    def __init__(self, text: str = "") -> None:
        self.text_out = text
        self.calls = 0

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.calls += 1
        return self.text_out


class FakeCandidate:
    """RescueCandidate shape, for a direct _rescue_route call."""

    def __init__(self) -> None:
        self.samples = [0.0] * 64
        self.burst_start_sample = 0
        self.burst_end_sample = 64
        self.start_sample = 0
        self.stop_sample = 128


class EmittingVad(SilentVad):
    """StreamVad double that completes one utterance after emit_after
    feeds — the recovery assertions need audio to actually come out."""

    def __init__(self, emit_after: int) -> None:
        super().__init__()
        self.emit_after = emit_after
        self.feeds = 0

    def feed(self, frame: bytes) -> list[list[float]]:
        self.feeds += 1
        if self.feeds == self.emit_after:
            return [[0.0] * 320]
        return []


class Seams:
    """Records every production call make_deliver / LiveSession makes toward X
    and the clipboard, and restores the module names on exit."""

    def __init__(self, app: str | None = "konsole", overview: bool = False) -> None:
        self.app = app
        self.overview = overview
        self.focus_calls = 0
        self.pastes: list[tuple] = []
        self.types: list[str] = []
        self.runs: list[tuple] = []
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in (
            (daemon, "paste_text"),
            (daemon, "type_text"),
            (daemon, "focused_window_class"),
            (daemon, "overview_active"),
            (daemon, "text_probe_status"),
            (session, "focused_window_class"),
            (executors, "run"),
        ):
            self._saved[(mod, name)] = getattr(mod, name)

        def focus():
            self.focus_calls += 1
            return self.app

        daemon.focused_window_class = focus
        session.focused_window_class = focus
        daemon.overview_active = lambda: self.overview
        daemon.text_probe_status = lambda: "test"
        daemon.paste_text = lambda text, **kw: self.pastes.append((text, kw))
        daemon.type_text = lambda text, **kw: self.types.append(text)
        executors.run = lambda cmd, app_class, **kw: self.runs.append((cmd, app_class))
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        return False


class FakeCompleted:
    def __init__(self, returncode=0, stdout="", stderr="") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeSubprocess:
    """Stands in for the subprocess MODULE lockgate calls into: run() records
    argv/kwargs and returns or raises the scripted outcome, and SubprocessError
    is the real one because that is what poll_locked_hint catches."""

    SubprocessError = subprocess.SubprocessError

    def __init__(self, outcome) -> None:
        self.outcome = outcome
        self.argv: list[str] = []
        self.kwargs: dict = {}

    def run(self, argv, **kw):
        self.argv, self.kwargs = list(argv), kw
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def gate(probe, logs: list[str] | None = None, **kw) -> LockGate:
    """A gate with a fake probe, an injected log list and no poll armed."""
    return LockGate(probe=probe, log=(logs if logs is not None else []).append, **kw)


def set_probe(g: LockGate, fn) -> None:
    """Swap the injected probe mid-test (the same attribute the constructor
    writes), so one gate can walk through answer -> fail -> expire -> answer."""
    g._probe = fn


CMD = Command(say="page down", raw="page down", action="keys", target="Next", in_={})
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))
EMPTY = CommandMap(path=Path("/test/none.toml"), sha256="")


#: Harness wiring bookkeeping: each gate gets the daemon's ScreenLocked
#: publish subscription exactly once (WeakSet: dies with the gate, so an
#: id reuse across tests cannot silence a later wiring), disposed after
#: each test even when an assert fails — a leaked subscription would join
#: the next test's bus traffic. Sessions get the same guarantee: a test that
#: dies mid-way must not strand a live worker thread into the
#: stranding detectors of this and later files.
_wired_gates: weakref.WeakSet[LockGate] = weakref.WeakSet()
_open_subs: list = []
_open_sessions: list = []


def record_capture_states(sink: list[str]) -> None:
    """Record published capture states into sink: MicArmStateChanged is a
    BehaviorSubject, so the recorder seeds the resting state it would
    replay and skips that replay — the list holds the transitions the
    session publishes from now on. The fixture below disposes the
    subscription."""
    if events.mic_arm_state_changed.value.state != "idle":
        events.publish(events.MicArmStateChanged(state="idle"))
        events.drain()  # the seed must dispatch before the recorder skips its replay
    _open_subs.append(
        events.mic_arm_state_changed.pipe(op.skip(1)).subscribe(
            on_next=lambda evt: sink.append(evt.state)
        )
    )


@pytest.fixture(autouse=True)
def _dispose_bus_subs():
    yield
    while _open_subs:
        _open_subs.pop().dispose()
    while _open_sessions:
        with contextlib.suppress(Exception):
            _open_sessions.pop().teardown()
    events.drain()


def live_session(
    lock_gate,
    *,
    frames=(),
    on_frame=None,
    gate_obj=None,
    gate_match=lambda t: True,
    dbg=None,
    vad_factory=None,
    paste=None,
):
    """A LiveSession on the test_rescue.py double pattern. Each press gets its
    own recorder; the first one is the session the assertions read. `paste`
    overrides the recording sink (the muted-worker checks route the real
    deliver through it)."""
    recs: list[FakeRec] = []

    def make_rec():
        recs.append(FakeRec(frames if not recs else (), on_frame=on_frame))
        return recs[-1]

    if lock_gate is not None and lock_gate not in _wired_gates:
        # The daemon main() wiring: the guard's confirmed answers, through
        # distinct_until_changed, publish the ScreenLocked stream the routing
        # gate reads. Once per gate: a second harness on the same gate must
        # not double-publish.
        _wired_gates.add(lock_gate)
        _open_subs.append(
            lock_gate.changes.subscribe(
                on_next=lambda locked: events.publish(events.ScreenLocked(value=locked))
            )
        )

    states, pastes, emitted, logs = [], [], [], []
    spy = dbg or GateSpy()
    eng = SpyEngine()
    sess = LiveSession(
        engine=eng,
        paste=paste if paste is not None else pastes.append,
        emit=emitted.append,
        gate=gate_obj,
        gate_match=(gate_match if gate_obj else None),
        lock_gate=lock_gate,
        recorder=make_rec,
        stream_vad=vad_factory or SilentVad,
        log=logs.append,
        dbg=spy,
    )
    record_capture_states(states)
    _open_sessions.append(sess)
    return {
        "sess": sess,
        "recs": recs,
        "states": states,
        "pastes": pastes,
        "emitted": emitted,
        "logs": logs,
        "eng": eng,
        "dbg": spy,
    }


# --- 1. the loginctl parser, with subprocess injected -----------------------


def with_fake_run(outcome, probe_timeout: float | None = None):
    """Call the real poll_locked_hint against a fake subprocess.run."""
    fake = FakeSubprocess(outcome)
    real = lockgate.subprocess
    lockgate.subprocess = fake  # type: ignore[attr-defined]
    try:
        value = poll_locked_hint() if probe_timeout is None else poll_locked_hint(probe_timeout)
    finally:
        lockgate.subprocess = real
    return value, fake


def test_the_probe_reads_loginctl_locked_hint_and_treats_every_command_failure_as_unknown():
    value, fake = with_fake_run(FakeCompleted(stdout="yes\n"))
    assert fake.argv == ["loginctl", "show-session", "auto", "-p", "LockedHint", "--value"], (
        "loginctl argv is exactly the LockedHint query"
    )
    assert fake.kwargs.get("timeout") == DEFAULT_PROBE_TIMEOUT_S == 2.0, (
        "the default poll timeout is 2 s"
    )
    assert value is True, "LockedHint=yes means locked"
    assert with_fake_run(FakeCompleted(stdout="no\n"))[0] is False, "LockedHint=no means unlocked"
    assert with_fake_run(FakeCompleted(stdout="  NO \n"))[0] is False, (
        "output casing and whitespace tolerated"
    )
    assert (
        with_fake_run(FakeCompleted(stdout="no"), probe_timeout=0.5)[1].kwargs.get("timeout") == 0.5
    ), "a custom timeout reaches the subprocess"
    for name, outcome in (
        ("garbage output", FakeCompleted(stdout="maybe")),
        ("empty output", FakeCompleted(stdout="")),
        ("non-zero exit", FakeCompleted(returncode=1, stdout="yes")),
        ("timeout", subprocess.TimeoutExpired(cmd="loginctl", timeout=2.0)),
        ("loginctl missing", FileNotFoundError("no loginctl")),
        ("a killed poll", subprocess.CalledProcessError(-9, "loginctl")),
    ):
        value, _ = with_fake_run(outcome)
        assert value is None, f"{name} is a poll failure (None), not a crash"


# --- 2. cached value: keep-last, expiry, restore ----------------------------


def test_poll_failures_keep_the_last_confirmed_state_until_the_expiry_turns_it_unknown():
    answers = iter([True])
    g = gate(lambda: next(answers, None))
    assert g.is_locked() is None and g.is_unknown(), "unknown before the first confirmation"
    broken = gate(lambda: (_ for _ in ()).throw(RuntimeError("boom")), logs=(raise_logs := []))
    assert broken.poll_once() is None and broken.is_unknown(), (
        "a raising probe is a failure, never a raise out"
    )
    assert len(raise_logs) == 1 and "RuntimeError" in raise_logs[0], (
        "a raising probe is logged with its exception"
    )
    assert g.poll_once() is True, "poll_once returns the new cached value"

    kept = gate(lambda: True, unknown_after_s=10.0)
    kept.poll_once()
    set_probe(kept, lambda: None)
    for _ in range(3):
        kept.poll_once()
    assert kept.is_locked() is True and not kept.is_unknown(), (
        "poll failures keep the last confirmed value"
    )

    expiring = gate(lambda: False, unknown_after_s=0.01)
    expiring.poll_once()
    assert expiring.poll_once() is False, "a confirmation inside the window is still trusted"
    set_probe(expiring, lambda: None)
    time.sleep(0.03)
    assert expiring.poll_once() is None and expiring.is_unknown(), (
        "a confirmation older than unknown_after_s becomes unknown"
    )
    set_probe(expiring, lambda: True)
    assert expiring.poll_once() is True, "a later answer restores the state"

    logs: list[str] = []
    expiry_log = gate(lambda: True, logs=logs, unknown_after_s=0.01)
    expiry_log.poll_once()
    set_probe(expiry_log, lambda: None)
    time.sleep(0.03)
    expiry_log.poll_once()
    assert len(logs) == 1 and "unknown" in logs[0] and "locked" in logs[0], (
        "the flip to unknown is logged once, with the last answer"
    )


# --- 3. the poller subscription ---------------------------------------------


def test_the_poller_polls_on_its_interval_and_a_raising_probe_never_kills_it():
    calls: list[int] = []
    g = gate(lambda: calls.append(1) or False, poll_interval_s=0.01)
    g.start()
    g.start()  # idempotent: one poller per gate
    assert wait_until(lambda: len(calls) >= 3, 2.0), "the poller polls on its interval"
    assert g.is_locked() is False, "the cached value is readable while polling"
    g.stop()
    time.sleep(0.05)  # a poll already running on the lane finishes its turn
    n = len(calls)
    time.sleep(0.05)
    assert len(calls) == n, "no poll happens after stop()"
    g.stop()
    assert len(calls) == n, "stop() is idempotent"

    raises: list[int] = []

    def boom():
        raises.append(1)
        raise RuntimeError("session bus dead")

    stubborn = gate(boom, poll_interval_s=0.01)
    stubborn.start()
    assert wait_until(lambda: len(raises) >= 3, 2.0) and stubborn.is_unknown(), (
        "a probe that raises never kills the poller"
    )
    stubborn.stop()


# --- 4. the decision table --------------------------------------------------


def test_delivery_allowed_answers_the_poll_and_window_state_table_with_declared_reasons():
    locked, unlocked, unknown = (gate(lambda: True), gate(lambda: False), gate(lambda: None))
    for g in (locked, unlocked, unknown):
        g.poll_once()
    cases = [
        (locked, None, False, "locked-poll"),
        (locked, LOCKER_WM_CLASS, False, "locked-poll"),
        (locked, "konsole", False, "locked-disagree"),
        (unlocked, None, True, ""),
        (unlocked, "konsole", True, ""),
        (unlocked, LOCKER_WM_CLASS, False, "locked-disagree"),
        (unknown, None, False, "locked-unknown"),
        (unknown, LOCKER_WM_CLASS, False, "locked-window"),
        (unknown, "konsole", True, ""),  # positive unlock
        # the pushed identity may arrive in Wayland/id form; every
        # locker form must still be recognized as the locker (short-name
        # compare) — an unrecognized locker is the identity miss that must
        # never read as "concrete other window".
        (locked, "org.kde.kscreenlocker_greet.desktop", False, "locked-poll"),
        (unlocked, "org.kde.kscreenlocker_greet", False, "locked-disagree"),
        (unknown, "org.kde.kscreenlocker_greet.desktop", False, "locked-window"),
    ]
    for g, app, allowed, reason in cases:
        got = delivery_allowed(g, app)
        assert got == (allowed, reason), (
            f"poll={g.is_locked()!r} wm_class={app!r} -> ({allowed}, {reason!r})"
        )
    assert all(r in lockgate.REASONS for _, _, allowed, r in cases if not allowed), (
        "every refusal reason is a declared token"
    )


def test_a_disagreement_between_the_poll_and_the_window_refuses_and_logs_both_readings():
    logs: list[str] = []
    g = gate(lambda: True, logs=logs)
    g.poll_once()
    ok, reason = delivery_allowed(g, "konsole")
    assert not ok and reason == "locked-disagree", "a poll/window conflict refuses"
    assert (
        len(logs) == 1
        and "loginctl says locked" in logs[0]
        and "'konsole'" in logs[0]
        and "poll=True" in logs[0]
    ), "the poll-side conflict logs both readings"
    logs.clear()
    g2 = gate(lambda: False, logs=logs)
    g2.poll_once()
    ok, reason = delivery_allowed(g2, LOCKER_WM_CLASS)
    assert not ok and reason == "locked-disagree", "the window-side conflict refuses too"
    assert (
        len(logs) == 1
        and "loginctl says unlocked" in logs[0]
        and LOCKER_WM_CLASS in logs[0]
        and "poll=False" in logs[0]
    ), "the window-side conflict logs both readings"
    logs.clear()
    delivery_allowed(g2, "konsole")
    assert logs == [], "an agreement logs nothing"


# --- 5. press refuses -------------------------------------------------------


def test_a_press_on_a_locked_desktop_opens_nothing_and_logs_one_refusal_naming_the_reason():
    """Every refusal shape the guard can produce at press time."""
    for poll, app, reason in (
        (True, LOCKER_WM_CLASS, "locked-poll"),
        (True, None, "locked-poll"),
        (True, "konsole", "locked-disagree"),
        (False, LOCKER_WM_CLASS, "locked-disagree"),
    ):
        g = gate(lambda p=poll: p)
        g.poll_once()
        with Seams(app=app) as s:
            h = live_session(g, frames=(b"\0\0" * 16,))
            refused = h["sess"].press()
            events.drain()  # the pump has dispatched this door's state publish
        assert h["recs"] == [] and not h["sess"].is_open, (
            f"press refused ({reason}): no recorder built, nothing live"
        )
        assert refused is False, f"press refused ({reason}): press() says it opened nothing"
        assert h["states"] == ["idle"], f"press refused ({reason}): capture state back to idle"
        assert len(h["logs"]) == 1 and "refused" in h["logs"][0] and reason in h["logs"][0], (
            f"press refused ({reason}): one log line naming the reason"
        )
        evs = h["dbg"].locked()
        assert (
            len(evs) == 1
            and evs[0]["action"] == "refuse"
            and evs[0]["reason"] == reason
            and evs[0]["route"] == "press"
            and evs[0]["poll"] is poll
        ), f"press refused ({reason}): one refuse event"
        assert s.focus_calls == 1, f"press refused ({reason}): one focused-window query"


def test_a_press_on_an_unlocked_desktop_opens_the_session_and_emits_no_locked_event():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,))
        opened = h["sess"].press()
        events.drain()  # the pump has dispatched this door's state publish
        assert h["states"] == ["rec"] and h["recs"][0].starts == 1, (
            "an unlocked press opens the session as before"
        )
        assert opened is True, "an unlocked press says it opened a session"
        h["sess"].release()
        events.drain()  # the pump has dispatched this door's state publish
    assert h["dbg"].locked() == [], "an allowed press emits no locked event"


# --- 6. the mid-hold lock: the worker runs, the gate mutes -------------------


def test_a_lock_arriving_during_a_hold_mutes_the_worker_without_stopping_it():
    """The screen lock is a gate stream, not a session
    event: the reader keeps streaming frames and the worker keeps
    transcribing, but the routing gate refuses every finished utterance as
    its fact — nothing pastes, nothing emits, no deliver event, one
    locked(blocked) event naming the decision and both readings. The
    owner's release still closes the session normally."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}

    def on_frame():
        state["n"] += 1
        if state["n"] == 5:
            set_probe(g, lambda: True)  # the desktop locks mid-hold
        g.poll_once()  # the poller's work, timed by the frames

    with Seams(app="konsole") as seams:
        deliver = make_deliver(EMPTY, 750, "ctrl+v", {}, lock_gate=g)
        h = live_session(
            g,
            frames=[b"\0\0" * 160] * 20,
            on_frame=on_frame,
            paste=deliver,
            vad_factory=lambda: EmittingVad(8),  # one utterance, after the lock
        )
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())
        events.drain()  # the pump has dispatched this door's state publish
        heard = wait_until(lambda: h["eng"].sizes != [], 5.0)
        settled = wait_until(lambda: len(h["dbg"].locked()) >= 1, 5.0)
        events.drain()
        still_live = h["sess"].is_open and not h["recs"][0].stopped and state["n"] > 5
        h["sess"].release()  # and the owner's key release arrives late
        events.drain()  # the pump has dispatched this door's state publish
    assert heard, "the worker keeps transcribing behind the closed gate"
    assert settled, "the refusal landed as a fact"
    assert still_live, (
        "the locked session is not torn down: the reader streamed past the "
        "lock and the recorder is still running"
    )
    assert h["states"][-1:] == ["idle"], "the late release closes the session normally"
    assert h["recs"][0].stopped and h["recs"][0].stops >= 1, "the release stopped the recorder"
    assert not seams.pastes and not h["emitted"], "nothing was pasted or emitted while locked"
    assert h["dbg"].named("deliver") == [], "a refused utterance is no delivery"
    evs = h["dbg"].locked()
    assert evs and all(
        e["action"] == "blocked"
        and e["reason"] == "locked-disagree"
        and e["route"] == "dictation"
        and e["poll"] is True
        for e in evs
    ), "each refused utterance is one blocked event with both readings"


def test_an_unknown_poll_during_a_hold_keeps_the_session_capturing():
    """An unknown poll still blocks every delivery, but it is not a confirmed
    lock: the session keeps capturing until the poller actually answers yes."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}

    def on_frame():
        state["n"] += 1
        if state["n"] == 5:
            set_probe(g, lambda: None)  # logind stops answering
        g.poll_once()

    with Seams(app="konsole"):
        h = live_session(g, frames=[b"\0\0" * 160] * 12, on_frame=on_frame)
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())
        events.drain()  # the pump has dispatched this door's state publish
        wait_until(lambda: state["n"] >= 8, 5.0)
        assert h["states"][-1:] == ["rec"] and state["n"] >= 8, (
            "an unknown poll leaves the session live"
        )
        h["sess"].release()
        events.drain()  # the pump has dispatched this door's state publish
    assert h["dbg"].locked() == [], "an unknown poll publishes no locked event"


def test_the_press_after_an_unlock_opens_a_new_working_session():
    """regression (owner field report, live KDE): after a mid-hold lock and
    an unlock, the NEXT press must be a fully working session. Presses and
    releases go through the daemon's press/release seam — the front door
    every field press enters. The lock closes the gate, and the lane's
    disarm — the lock-edge row's twin, the seam's release() here — ends the
    session while the key's keyup may never arrive (the lock screen's
    keyboard grab swallows it — the same lost keyup that forces capture.py's
    cap watchdog), so the seam must end the session fully on its own.

    The recovery machinery must also be whole: a NEW recorder
    starts, a reader thread runs, frames flow, and a segment reaches the
    paste/deliver seam — the VAD double closes an utterance on the second
    session's third frame. Nothing in between rearms itself."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}

    def on_frame():
        state["n"] += 1
        if state["n"] == 5:
            set_probe(g, lambda: True)  # the desktop locks mid-hold
        g.poll_once()  # the poller's work, timed by the frames

    vads: list[EmittingVad] = []

    def vad_for():
        # session 1 streams locked frames without emitting a segment;
        # session 2 closes an utterance on its third frame.
        vads.append(EmittingVad(3 if vads else 10**9))
        return vads[-1]

    with Seams(app="konsole") as seams:
        deliver = make_deliver(EMPTY, 750, "ctrl+v", {}, lock_gate=g)
        h = live_session(
            g,
            frames=[b"\0\0" * 160] * 20,
            on_frame=on_frame,
            vad_factory=vad_for,
            paste=deliver,
        )
        (
            h["sess"].release() if h["sess"].is_open else h["sess"].press()
        )  # the owner presses to arm
        events.drain()  # the pump has dispatched this door's state publish
        assert h["states"][-1:] == ["rec"], "the press reaches the daemon and opens a session"
        assert wait_until(lambda: state["n"] >= 8, 5.0), (
            "the lock does not end the session: the reader streams past it"
        )
        assert seams.pastes == [], "locked frames deliver nothing"
        h["sess"].release()  # the lock edge's disarm (the lane's twin)
        events.drain()  # the pump has dispatched this door's state publish
        assert h["states"][-1:] == ["idle"], "the disarm left the resting state"
        # the owner's keyup never arrives: the locker's grab ate it — the
        # only thing that could disarm the gate is gone
        set_probe(g, lambda: False)  # the owner unlocks
        g.poll_once()  # the unlock confirmation — no key touch
        time.sleep(0.05)
        assert len(h["recs"]) == 1 and not h["sess"].is_open, (
            "the unlock itself opens nothing back — no auto-rearm"
        )
        (
            h["sess"].release() if h["sess"].is_open else h["sess"].press()
        )  # the first press after unlocking
        events.drain()  # the pump has dispatched this door's state publish
        assert h["states"][-1:] == ["rec"] or (
            h["states"][-1:] == ["think"] and h["sess"].is_open
        ), (
            "the press after unlock is not refused and not silently dropped "
            "by the gate ('think' only counts when the session is open: a "
            "worker fast enough to re-assert the blue claim may land before "
            "this drain — a dropped press records no new state at all)"
        )
        sess = h["sess"]
        assert len(h["recs"]) == 2 and h["recs"][1].starts == 1, (
            "the press after unlock starts a NEW recorder, not the no-op path"
        )
        assert sess.is_open, "the press after unlock runs the frame plane"
        assert wait_until(lambda: vads[-1].feeds >= 3, 5.0), "frames flow into the VAD after unlock"
        assert wait_until(
            lambda: len(seams.pastes) == 1 and seams.pastes[0][0] == "spoken words ", 5.0
        ), "a segment reaches the paste seam after unlock"
        h["sess"].release()  # the stop press closes the recovered session
        events.drain()  # the pump has dispatched this door's state publish
        assert h["states"][-1:] == ["idle"], "the recovered session releases normally"


# --- 7. the rescue lane -----------------------------------------------------


def run_rescue(g: LockGate, app, *, phrase="page down", matched="page down"):
    """Drive the worker's rescue lane directly with one candidate.

    No press(): a locked desktop is already covered by the gate tests
    above — this one is about the paste decision inside _rescue_route. `_sid` is the debug context
    press() would have set, so the worker's debug branches run for real.
    `phrase` is what the gate decoded, `matched` what the command map holds, so
    a miss is a miss."""
    g.poll_once()
    with Seams(app=app) as s:
        script = ScriptGate(phrase)
        h = live_session(g, gate_obj=script, gate_match=lambda t: t == matched)
        h["sess"]._sid = "s1"
        fired = h["sess"]._rescue_route("g0", FakeCandidate())
    return h, s, fired


def test_a_rescue_closing_while_locked_pastes_nothing_and_logs_one_blocked_event():
    h, _seams, fired = run_rescue(gate(lambda: True), LOCKER_WM_CLASS)
    assert h["pastes"] == [], "a locked rescue does not paste"
    assert len(h["sess"]._rescue_delivered) == 0, (
        "a locked rescue leaves the delivered ledger empty"
    )
    assert fired is False, "a locked rescue is not the kill-switch exit"
    assert any("rescue" in line and "locked-poll" in line for line in h["logs"]), (
        "the rescue refusal is logged"
    )
    evs = h["dbg"].locked()
    assert (
        len(evs) == 1
        and evs[0]["action"] == "blocked"
        and evs[0]["route"] == "rescue"
        and evs[0]["reason"] == "locked-poll"
        and evs[0]["poll"] is True
        and evs[0]["wm_class"] == LOCKER_WM_CLASS
    ), "the rescue refusal is one blocked event with both readings"
    assert not any(f.get("fired") for e, f in h["dbg"].events if e == "rescue_decode"), (
        "a blocked rescue never reports fired"
    )


def test_an_unlocked_rescue_still_fires_exactly_once_and_emits_no_locked_event():
    h, _seams, fired = run_rescue(gate(lambda: False), "konsole")
    assert h["pastes"] == ["page down"] and h["sess"]._rescue_delivered and fired is False, (
        "the unlocked rescue still fires exactly once"
    )
    assert h["dbg"].locked() == [], "an allowed rescue emits no locked event"
    h2, _, _ = run_rescue(gate(lambda: False), "konsole", phrase="not in the map")
    assert h2["dbg"].locked() == [] and h2["pastes"] == [], (
        "a missed rescue pastes nothing and emits no locked event"
    )


# --- 8. the delivery router -------------------------------------------------


def test_a_locked_desktop_refuses_the_command_and_dictation_routes_with_one_blocked_event_each():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS) as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)
        deliver("page down")  # keys route
        deliver("write a haiku")  # dictation paste route
    assert s.runs == [], "keys route refused: no executor ran"
    assert s.pastes == [], "dictation route refused: no clipboard write"
    evs = dbg.locked()
    assert [(e["action"], e["route"]) for e in evs] == [
        ("blocked", "command"),
        ("blocked", "dictation"),
    ], "a refused command and a refused dictation each emit one event"
    assert all(
        e["reason"] == "locked-poll" and e["poll"] is True and e["wm_class"] == LOCKER_WM_CLASS
        for e in evs
    ), "the blocked events carry the decision and both readings"
    assert not [e for e, _ in dbg.events if e == "deliver"], (
        "no deliver event for a refused utterance"
    )


def test_a_locked_desktop_refuses_typing_into_the_overview_as_a_dictation_route():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS, overview=True) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=g)("open konsole")
    assert s.types == [], "the overview type route refused: no keystrokes"
    assert len(dbg.locked()) == 1 and dbg.locked()[0]["route"] == "dictation", (
        "the overview refusal is a dictation block"
    )


def test_only_a_positive_unlock_delivers_while_disagreement_and_unknown_refuse():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)("page down")
    assert s.runs == [] and dbg.locked()[0]["reason"] == "locked-disagree", (
        "a poll/window disagreement refuses the command outright"
    )

    unknown = gate(lambda: None)
    with Seams(app=None) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)("some prose")
    assert s.pastes == [] and dbg.locked()[0]["reason"] == "locked-unknown", (
        "unknown state with no window proof refuses"
    )

    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)("some prose")
    assert len(s.pastes) == 1 and dbg.locked() == [], (
        "unknown + a concrete non-locker class is a positive unlock"
    )


def test_a_guarded_utterance_asks_the_focused_window_exactly_once_and_keeps_its_chords():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v", {"konsole": "ctrl+shift+v"}, dbg, lock_gate=g)
        deliver("page down")
        deliver("some prose")
    assert len(s.runs) == 1 and len(s.pastes) == 1, "allowed routes run"
    assert s.focus_calls == 2, "a guarded utterance queries the focused window exactly once"
    assert s.pastes[0][1] == {
        "restore_ms": 750,
        "paste_keys": "ctrl+v",
        "paste_keys_by_class": {"konsole": "ctrl+shift+v"},
    }, "the guarded paste still carries the configured chords"
    assert dbg.locked() == [], "an allowed utterance emits no locked event"


def test_an_unwired_lock_gate_leaves_the_guarded_routes_running_with_one_focus_query():
    """lock_gate=None (every pre-fix call site and test): the guard is simply
    absent — one focus query, no locked event, no window check."""
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg)("page down")
    assert len(s.runs) == 1, "unguarded route still runs the command"
    assert s.focus_calls == 1 and dbg.locked() == [], (
        "unguarded route costs one focus query and no locked event"
    )
    h = live_session(None, frames=(b"\0\0" * 160,) * 3)
    (h["sess"].release() if h["sess"].is_open else h["sess"].press())
    events.drain()  # the pump has dispatched this door's state publish
    wait_until(lambda: len(h["recs"]) == 1, 0.2)
    h["sess"].release()
    events.drain()  # the pump has dispatched this door's state publish
    assert h["dbg"].locked() == [] and h["states"] == ["rec", "idle"], (
        "unguarded live session behaves as before"
    )
    assert h["dbg"].named("gate_decision") == [], (
        "an unwired press emits no press-arrival event (no new I/O)"
    )


# --- 9. press arrival, with no session open --------------------------------


def test_press_writes_one_press_line_per_arrival_naming_the_guard_decision():
    """press() writes one "gate_decision" line per press that reached the
    daemon, allowed or refused: the answer to "did the owner's press get there
    at all, and what did the guard decide."""
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS):
        h = live_session(g, frames=(b"\0\0" * 16,))
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())
        events.drain()  # the pump has dispatched this door's state publish
    evs = h["dbg"].named("gate_decision")
    assert (
        len(evs) == 1
        and evs[0]["allowed"] is False
        and evs[0]["reason"] == "locked-poll"
        and evs[0]["poll"] is True
        and evs[0]["wm_class"] == LOCKER_WM_CLASS
    ), "a refused press still leaves a press line"
    assert all(set(e) <= set(EVENTS.get("gate_decision", ())) for e in evs), (
        "the press line stays inside its contract"
    )

    g2 = gate(lambda: True)
    g2.poll_once()
    with Seams(app="konsole"):
        h2 = live_session(g2, frames=(b"\0\0" * 160,))
        h2["sess"].press()
    assert (
        len(h2["dbg"].named("gate_decision")) == 1
        and h2["dbg"].named("gate_decision")[0]["allowed"] is False
        and h2["dbg"].named("gate_decision")[0]["reason"] == "locked-disagree"
    ), "the press line names the disagreement it refused on"

    g3 = gate(lambda: False)
    g3.poll_once()
    with Seams(app="konsole"):
        h3 = live_session(g3, frames=(b"\0\0" * 160,))
        h3["sess"].press()
        h3["sess"].release()
    assert (
        len(h3["dbg"].named("gate_decision")) == 1
        and h3["dbg"].named("gate_decision")[0]["allowed"] is True
        and h3["dbg"].named("gate_decision")[0]["reason"] == ""
    ), "a plainly unlocked press says allowed with no reason"


def orphan_lines(root: Path) -> list[dict]:
    """Parsed <root>/orphan-events.jsonl, [] when the file does not exist (the
    pre-fix shape this file's checks are written to survive)."""
    path = root / ORPHAN_EVENTS
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_sessionless_events_land_in_the_orphan_file_keeping_the_events_jsonl_line_format():
    """The writer half of the observability fix: debug mode on, no session
    open, and event() must still persist — <capture root>/orphan-events.jsonl,
    same line shape as events.jsonl."""
    events.drain()  # queued publishes from earlier checks dispatch before this writer exists
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "captures"  # the constructor must not create it
        dbg = DebugLog(root=root, enabled=True)

        def press_line(log: DebugLog, **fields):
            """event() must persist, never raise, whatever the session state."""
            try:
                log.event("gate_decision", **fields)
            except (ValueError, OSError) as e:
                raise AssertionError(f"a gate decision is written, not raised ({e})") from e

        assert not root.exists(), "no capture directory before the first line"
        press_line(dbg, poll=True, wm_class="konsole", allowed=False, reason="locked-disagree")
        lines = orphan_lines(root)
        assert len(lines) == 1 and sorted(p.name for p in root.iterdir()) == [ORPHAN_EVENTS], (
            "the sessionless line lands in orphan-events.jsonl"
        )
        assert (
            len(lines) == 1
            and lines[0].get("ev") == "gate_decision"
            and lines[0].get("allowed") is False
            and lines[0].get("reason") == "locked-disagree"
            and TS_RE.match(str(lines[0].get("ts"))) is not None
        ), "the orphan line has events.jsonl's shape"
        events.drain()  # the orphan press line is dispatched before this session opens
        sid = dbg.open_session("toggle", True, {})
        dbg.event("transcribe", sid=sid, g="g0", ms=1, chars=0, text="")
        session_events = [
            json.loads(line)
            for line in (dbg.dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert [e["ev"] for e in session_events] == ["session_open", "transcribe"] and len(
            orphan_lines(root)
        ) == 1, "an event inside a session still goes to events.jsonl"
        dbg.close_session()
        press_line(dbg, poll=None, wm_class=None, allowed=False, reason="locked-unknown")
        lines = orphan_lines(root)
        assert (
            len(lines) == 2
            and lines[1]["allowed"] is False
            and lines[1]["reason"] == "locked-unknown"
            and lines[1]["poll"] is None
        ), "a closed session's events are orphans again (append, no loss)"
        dbg.event("vad_onset", sid="s9", g="g9", sample=1)
        assert len(orphan_lines(root)) == 2, (
            "a session event with no session open is still dropped "
            "(only SESSIONLESS names go to the orphan file)"
        )
        off = DebugLog(root=Path(td) / "off", enabled=False)
        press_line(off, poll=None, wm_class=None, allowed=True, reason="")
        assert not (Path(td) / "off").exists(), "a disabled DebugLog still writes nothing"


def test_a_refused_press_reaches_disk_in_the_orphan_file_although_no_session_dir_exists():
    """The field shape end to end: debug mode on, a locked desktop, one press.
    No session is ever opened, so the refusal must still reach disk. In the
    owner's run (debug-captures/session-20261126T011223) every press after the
    wedge left no trace in any capture, which is why the failure looked like
    "the key stopped working" instead of "the guard said no"."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dbg = DebugLog(root=root, enabled=True)
        g = gate(lambda: True)
        g.poll_once()
        with Seams(app=LOCKER_WM_CLASS):
            h = live_session(g, dbg=dbg, frames=(b"\0\0" * 16,))
            (h["sess"].release() if h["sess"].is_open else h["sess"].press())
            events.drain()  # the pump has dispatched this door's state publish
        lines = orphan_lines(root)
        assert len(lines) == 2 and not any(p.name.startswith("session-") for p in root.iterdir()), (
            "the refused press is on disk although no session dir exists"
        )
        by_ev = {line["ev"]: line for line in lines}
        press = by_ev.get("gate_decision", {})
        locked = by_ev.get("locked", {})
        assert (
            press.get("allowed") is False
            and press.get("reason") == "locked-poll"
            and press.get("wm_class") == LOCKER_WM_CLASS
        ), "the orphan press line proves the press arrived"
        assert locked.get("action") == "refuse" and locked.get("route") == "press", (
            "the orphan locked line carries the guard's own account"
        )


# --- 10. the key gate after a refusal --------------------------------------


class Verdicts:
    """The daemon's press-callback contract (round two): True = a session
    is open, False = this press was refused, None = an older caller that says
    nothing (which must keep meaning success)."""

    def __init__(self, *verdicts) -> None:
        self.verdicts = list(verdicts)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.verdicts.pop(0) if self.verdicts else True


def test_in_voice_detection_mode_the_press_after_an_unlock_reaches_the_daemon_and_opens():
    """The owner's front door (the voice-detection toggle every field
    capture reports) across the whole field sequence, driven through the
    daemon's press/release seam: press opens, the screen locks mid-session
    (the gate closes, and the lane's disarm — the seam's release here —
    ends the session where the disarm leaves it), the owner presses again
    while it is still locked — the reflex — and is refused, then the owner
    unlocks and presses: THAT press must open.

    The rollback of a refused press must be complete: the flag a refused press
    touched is back to closed, so the press after the unlock reaches the
    daemon and opens — no silent stop, no lost second press, and no state
    the daemon reached by itself in between."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}
    with Seams(app="konsole"):

        def on_frame():
            state["n"] += 1
            if state["n"] == 4:
                set_probe(g, lambda: True)  # the screen locks mid-session
            g.poll_once()

        h = live_session(
            g,
            frames=[b"\0\0" * 160] * 30,
            on_frame=on_frame,
        )
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())  # press #1: open
        events.drain()  # the pump has dispatched this door's state publish
        opened_first = (
            h["states"][-1:] == ["rec"] and h["sess"].is_open and h["recs"][0].starts == 1
        )
        locked_mid_hold = wait_until(lambda: state["n"] >= 8, 5.0)
        h["sess"].release()  # the lock edge's disarm (the lane's twin)
        events.drain()  # the pump has dispatched this door's state publish
        (
            h["sess"].release() if h["sess"].is_open else h["sess"].press()
        )  # press #2, still locked: refused
        events.drain()  # the pump has dispatched this door's state publish
        refused = (
            len(h["recs"]) == 1 and h["sess"].is_open is False and h["states"][-1:] == ["idle"]
        )
        h["sess"].release()  # the reflex press's keyup
        events.drain()  # the pump has dispatched this door's state publish
        set_probe(g, lambda: False)  # the owner unlocks
        g.poll_once()
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())  # press #3: must open
        events.drain()  # the pump has dispatched this door's state publish
        opened_second = h["states"][-1:] == ["rec"] and len(h["recs"]) == 2 and h["sess"].is_open
        h["sess"].release()  # press #4: the stop
        events.drain()  # the pump has dispatched this door's state publish
        stopped = h["states"][-1:] == ["idle"] and h["sess"].is_open is False
    assert opened_first, "voice-detection: press #1 opens a session"
    assert locked_mid_hold, (
        "voice-detection: the mid-hold lock does not end the session — "
        "the reader streams past it while the gate refuses"
    )
    assert refused, (
        "voice-detection: the reflex press while locked builds no recorder "
        "and leaves no session flag"
    )
    assert opened_second, "voice-detection: the press after the unlock reaches the daemon and opens"
    assert stopped, "voice-detection: the next press closes it, with nothing desynced"


# --- 11. the guard's output: the state stream -----------------------------


def test_no_lock_cycle_opens_a_session_without_a_press():
    """No path leads from a lock cycle to a live recorder:
    the guard announces, nothing arms. A session the owner opened, then a
    confirmed lock and unlock pair through the poller thread (the field
    shape, the real "within one poll interval" promise), a hand stop, and a
    quiet interval later leave no second recorder, no live state, and
    nothing armed — the owner's press is the only door."""
    g_box = {}
    with Seams(app="konsole"):
        h = live_session(
            None,
            frames=(),
        )

        def set_locked(locked: bool) -> None:  # the field's logind, scripted
            g_box["locked"] = locked

        announced: list[bool] = []
        g = LockGate(
            probe=lambda: g_box.get("locked", False),
            log=h["logs"].append,
            poll_interval_s=0.01,
        )
        g.changes.subscribe(on_next=announced.append)
        g_box["locked"] = False
        g.start()
        h["sess"]._lock_gate = g  # the run() wiring: the session reads the
        # gate that owns the stream wiring
        (
            h["sess"].release() if h["sess"].is_open else h["sess"].press()
        )  # the owner arms voice detection
        events.drain()  # the pump has dispatched this door's state publish
        opened = wait_until(lambda: h["states"][-1:] == ["rec"] and len(h["recs"]) == 1, 5.0)
        set_locked(True)  # the screen locks
        armed = wait_until(lambda: True in announced, 5.0)
        assert h["states"][-1:] == ["rec"] and h["sess"].is_open, (
            "no state publish, no session close: a lock is the gate's event"
        )
        set_locked(False)  # the owner unlocks
        unlocked = wait_until(lambda: announced[-1:] == [False] and True in announced, 5.0)
        time.sleep(0.1)  # a full poll interval of nothing to do
        nothing_reopened = len(h["recs"]) == 1 and h["sess"].is_open is True
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())  # the owner's stop press
        events.drain()  # the pump has dispatched this door's state publish
        stopped = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        time.sleep(0.1)
        stayed_stopped = len(h["recs"]) == 1 and h["sess"].is_open is False
        g.stop()
    assert opened and armed and unlocked and stopped, (
        "the guard announced the whole cycle, exactly once per change"
    )
    assert armed and announced.count(True) == 1 and announced.count(False) == 2, (
        "the poll announced exactly once per confirmed change: lock, then "
        "unlock, on top of the first confirmation"
    )
    assert nothing_reopened, (
        "the lock/unlock cycle opened nothing: the live session stayed "
        "live until the owner's own stop press"
    )
    assert stayed_stopped, "and a stopped daemon stays stopped: no auto-resume"


def test_a_refused_press_opens_nothing_until_the_owner_presses_again():
    """The press-time half of the ruling (gate-stream era): a (re)start the
    guard refused stays refused — the unlock confirmation only announces the
    unlocked state, it opens nothing — and the owner's next press is the
    door that opens the session."""
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS) as s:
        h = live_session(g, frames=(b"\0\0" * 160,))
        refused = h["sess"].press()  # the owner presses while locked
        events.drain()  # the pump has dispatched this door's state publish
        assert refused is False and h["recs"] == [] and h["sess"].is_open is False, (
            "the refused press opens nothing and arms nothing"
        )
        set_probe(g, lambda: False)
        g.poll_once()  # the unlock confirmation — no key touch
        s.app = "konsole"  # the locker's focus clears too
        time.sleep(0.1)
        assert h["recs"] == [] and not h["sess"].is_open, (
            "the unlock itself opens nothing back — no auto-rearm"
        )
        h["sess"].press()  # the owner's press after the unlock
        events.drain()  # the pump has dispatched this door's state publish
        opened = wait_until(lambda: h["recs"] != [] and h["sess"].is_open, 5.0)
        (h["sess"].release() if h["sess"].is_open else h["sess"].press())  # the normal stop
        events.drain()  # the pump has dispatched this door's state publish
    assert opened, "the owner's press after the unlock opens the session"


def test_the_guard_announces_only_confirmed_state_changes():
    """The changes stream is the guard's whole output: every answer
    different from the last CONFIRMED one is announced once — the
    first-ever confirmation included — and nothing else. Poll failures, the
    stale flip to unknown, and repeated answers announce nothing, so the
    stream the gate composes never moves on a probe hiccup; an unlock
    confirmed after a dead-probe window still counts as the real change."""
    announced: list[bool] = []
    g = gate(lambda: False)
    g.changes.subscribe(on_next=announced.append)
    g.poll_once()
    assert announced == [False], "the first-ever confirmation announces the resting state"
    g.poll_once()
    assert announced == [False], "a repeated answer announces nothing"
    set_probe(g, lambda: True)
    g.poll_once()
    assert announced == [False, True], "the lock confirmation announces locked"
    set_probe(g, lambda: None)
    g._unknown_after_s = 0.01
    time.sleep(0.03)
    g.poll_once()
    assert g.is_locked() is None and announced == [False, True], (
        "the flip to unknown announces nothing: the stream keeps the last confirmed value"
    )
    set_probe(g, lambda: False)
    g.poll_once()
    assert announced == [False, True, False], (
        "an unlock confirmed after expiry from a confirmed lock is a real change"
    )

    unfired: list[bool] = []
    g2 = gate(lambda: False)
    g2.changes.subscribe(on_next=unfired.append)
    g2.poll_once()
    set_probe(g2, lambda: None)
    g2._unknown_after_s = 0.01
    time.sleep(0.03)
    g2.poll_once()
    set_probe(g2, lambda: False)
    g2.poll_once()
    assert g2.is_locked() is False and unfired == [False], (
        "unknown→False after a confirmed False never re-announces"
    )


def test_a_raising_state_handler_is_logged_and_the_poller_keeps_polling():
    """Same never-dies rule as the poll itself: a changes subscriber that
    raises — even on every announced change, even from the poller — stays
    inside the poll, is logged with its exception, and the guard keeps
    answering and stays stoppable."""
    calls: list[bool] = []
    glog: list[str] = []

    def boom(locked: bool) -> None:
        calls.append(locked)
        raise RuntimeError("state handler wedged")

    g = gate(lambda: False, logs=glog)
    g.changes.subscribe(on_next=boom)
    set_probe(g, lambda: True)
    g.poll_once()
    set_probe(g, lambda: False)
    g.poll_once()
    assert (
        calls == [True, False]
        and g.is_locked() is False
        and any("RuntimeError" in line for line in glog)
    ), "a raising changes subscriber is logged with its exception, not raised"

    # the subscription shape, with a handler that raises on EVERY announced
    # change and a probe that flip-flops: the poller survives, keeps polling,
    # and stop() leaves nothing armed.
    seen: list[int] = []
    tlog: list[str] = []

    def flipflop() -> bool:
        seen.append(1)
        return len(seen) % 2 == 0  # odd polls unlocked, even polls locked

    g2 = gate(flipflop, logs=tlog, poll_interval_s=0.01)
    g2.changes.subscribe(on_next=boom)
    g2.start()
    polling = wait_until(lambda: len(seen) >= 8, 2.0)
    g2.stop()
    time.sleep(0.05)  # a poll already running on the lane finishes its turn
    settled = len(seen)
    time.sleep(0.05)
    assert polling and len(calls) >= 3, (
        "a poller whose handler raises on every announced change keeps polling"
    )
    assert len(seen) == settled and sum(1 for line in tlog if "RuntimeError" in line) >= 2, (
        "stop() leaves nothing armed, and every raise was logged"
    )


def test_no_live_or_lockgate_threads_are_stranded():
    # The guard's lane is a parked scheduler thread (the tray/toast/status
    # lanes' shape): start()/stop() arm and disarm the interval, they never
    # strand a running worker. The live-session workers must be gone.
    stranded = [
        t.name for t in threading.enumerate() if t.name.startswith("linux-voice-access-live")
    ]
    assert not stranded, "no linux-voice-access-live threads stranded"
