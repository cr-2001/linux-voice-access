#!/usr/bin/env python
"""tests/test_lockgate.py — screen-lock guard, synthetic proof.

Run:  <venv>/bin/python tests/test_lockgate.py   (plain script, no framework,
matching the bench style)

The container has no logind session, no loginctl, no X and no KDE locker, so
every host touch is injected: the gate's probe is a fake (or a fake
subprocess.run around the real loginctl parser), the focused window class is the
patched daemon.focused_window_class seam the other daemon tests already patch,
and LiveSession runs on recorder/VAD/engine doubles like tests/test_rescue.py.

Proven:
  1. poll_locked_hint: exact argv + 2 s timeout, yes/no -> True/False, and every
     failure shape (garbage, empty, non-zero exit, timeout, missing binary,
     killed) -> None with no raise; a custom timeout reaches the subprocess;
  2. the cached-value rule: a poll failure keeps the last confirmed answer, a
     last confirmation older than unknown_after_s becomes unknown (None), a
     later answer restores it, and the flip to unknown is logged once; a raising
     probe is a failure, never a crash;
  3. the poller thread: start() polls on the interval (twice = one thread),
     stop() joins it and is idempotent, and a probe that raises never kills it;
  4. delivery_allowed's whole decision table (9 combinations), including both
     disagree shapes, each of which logs BOTH readings through the gate's
     injected log callable;
  5. press() refuses before the recorder is built (nothing captured, so nothing
     to discard) and puts the capture state back to idle;
  6. a live session whose cached flag turns locked mid-hold is torn down like
     the kill switch: recorder stopped, audio discarded, nothing transcribed,
     nothing pasted, state idle; the next press through the real Ptt handler
     callbacks recovers fully — the abort must also disarm the PTT auto-repeat
     gate, because the held key's keyup (the gate's only other disarm) never
     has to arrive; the recovered session starts a new recorder, streams
     frames, and delivers a segment. An unknown poll does NOT abort;
  7. the rescue lane refuses a matched command before the paste, leaves the
     delivered ledger untouched, never reports fired — and still fires when
     unlocked;
  8. make_deliver refuses the keys, paste and overview-typing routes before any
     clipboard write or injection, honours disagree/unknown, and an allowed
     guarded utterance costs exactly one focused-window query;
  9. every refusal lands as a "locked" event that satisfies the real
     debuglog.EVENTS contract, and lock_gate=None changes nothing at all;
 10. press-arrival telemetry: press
     writes a "press" event (poll, wm_class, allowed, reason) whenever the guard
     is wired, and with no session open DebugLog.event() still persists the
     line, to <capture root>/orphan-events.jsonl — a press-time refusal happens
     BEFORE open_session, which is why the owner's wedged run showed nothing at
     all in any capture;
 11. a refused press rolls the key gate back — voice-detection (`_active`),
     the mode the field host runs — so the NEXT press reaches the daemon; the
     auto-repeat gate (`_down`) is left intact, and callbacks that return
     None (every older caller) keep
     the previous behavior;
 12. the field cycle through the real Ptt callbacks in voice-detection mode:
     open, the lock aborts it, a reflex press while still locked is refused,
     unlock, press opens a NEW session, press closes it — no silent stop;
 13. one raising abort step no longer re-wedges the daemon: every remaining
     step of _abort_session_after_screen_lock still runs, and the press
     after it works;
 14. auto-resume: a confirmed locked→unlocked
     transition makes the DAEMON re-open the voice-detection session — after a
     mid-hold abort (through the real Ptt callbacks: the re-armed session is
     stopped by the owner's next press, no second session, nothing desynced)
     and after a press the guard refused; the gate's engage seam matches
     `_active` to the daemon-opened session; a normal stop, the kill switch,
     a first reading of False and unknown→False never rearm; the poll edge
     fires exactly once per transition and retries on the next one when the
     press is still refused; hold mode keeps its own recovery and never
     rearms; and an on_unlock handler that raises cannot kill the poller;
 15. the rearm's "locked" event (action="rearm", route="unlock") satisfies
     the real debuglog.EVENTS contract, and with no session open the line
     lands in orphan-events.jsonl like the other sessionless events.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.daemon as daemon
import voicectl.executors as executors
import voicectl.lockgate as lockgate
from voicectl.daemon import LiveSession, make_deliver
from voicectl.debuglog import EVENTS, DebugLog
from voicectl.grammar import Command, CommandMap
from voicectl.lockgate import (DEFAULT_PROBE_TIMEOUT_S, LOCKER_WM_CLASS,
                               LockGate, delivery_allowed, poll_locked_hint)
from voicectl.ptt import Ptt

from _support import FakeRec, wait_until  # noqa: E402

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
        return [f for e, f in self.events if e == "locked"]

    def named(self, ev: str) -> list[dict]:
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
    """Primary engine: records every call — a lock-aborted session must leave
    this list empty."""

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

class Seams:
    """Records every production call make_deliver / LiveSession makes toward X
    and the clipboard, and restores the module names on exit."""

    def __init__(self, app: str | None = "konsole",
                 overview: bool = False) -> None:
        self.app = app
        self.overview = overview
        self.focus_calls = 0
        self.pastes: list[tuple] = []
        self.types: list[str] = []
        self.runs: list[tuple] = []
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in ((daemon, "paste_text"), (daemon, "type_text"),
                          (daemon, "focused_window_class"),
                          (daemon, "overview_active"),
                          (daemon, "text_probe_status"), (executors, "run")):
            self._saved[(mod, name)] = getattr(mod, name)

        def focus():
            self.focus_calls += 1
            return self.app

        daemon.focused_window_class = focus
        daemon.overview_active = lambda: self.overview
        daemon.text_probe_status = lambda: "test"
        daemon.paste_text = lambda text, **kw: self.pastes.append((text, kw))
        daemon.type_text = lambda text, **kw: self.types.append(text)
        executors.run = lambda cmd, app_class, **kw: self.runs.append(
            (cmd, app_class))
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
    """A gate with a fake probe, an injected log list and no poller thread."""
    return LockGate(probe=probe,
                    log=(logs if logs is not None else []).append, **kw)

def set_probe(g: LockGate, fn) -> None:
    """Swap the injected probe mid-test (the same attribute the constructor
    writes), so one gate can walk through answer -> fail -> expire -> answer."""
    g._probe = fn

CMD = Command(say="page down", raw="page down", action="keys", target="Next",
              in_={})
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))
EMPTY = CommandMap(path=Path("/test/none.toml"), sha256="")

def live_session(lock_gate, *, frames=(), on_frame=None, gate_obj=None,
                 gate_match=lambda t: True, dbg=None, vad_factory=None,
                 ptt_disarm=None, ptt_engage=None):
    """A LiveSession on the test_rescue.py double pattern. Each press gets its
    own recorder; the first one is the session the assertions read."""
    recs: list[FakeRec] = []

    def make_rec():
        recs.append(FakeRec(frames if not recs else (), on_frame=on_frame))
        return recs[-1]

    states, pastes, emitted, logs = [], [], [], []
    spy = dbg or GateSpy()
    eng = SpyEngine()
    sess = LiveSession(set_state=states.append, engine=eng,
                       paste=pastes.append, emit=emitted.append,
                       gate=gate_obj, gate_match=(gate_match if gate_obj
                                                  else None),
                       lock_gate=lock_gate, ptt_disarm=ptt_disarm,
                       ptt_engage=ptt_engage,
                       recorder=make_rec, stream_vad=vad_factory or SilentVad,
                       log=logs.append, dbg=spy)
    return {"sess": sess, "recs": recs, "states": states, "pastes": pastes,
            "emitted": emitted, "logs": logs, "eng": eng, "dbg": spy}

def daemon_rearm(sess, stop: threading.Event | None = None):
    """The daemon's lock.on_unlock wiring (auto-resume    ): the poll edge hands off to the session's rearm intent, and
    a stop in flight — daemon shutdown or the tray kill switch, which sets
    the same event — refuses. Returns whether the session was consulted, so
    a test can prove the refused daemon's handler stays silent. run()
    reproduces this shape."""
    def on_unlock() -> bool:
        if sess is None or (stop is not None and stop.is_set()):
            return False
        sess.rearm_after_unlock()
        return True
    return on_unlock

# --- 1. the loginctl parser, with subprocess injected -----------------------

def with_fake_run(outcome, probe_timeout: float | None = None):
    """Call the real poll_locked_hint against a fake subprocess.run."""
    fake = FakeSubprocess(outcome)
    real = lockgate.subprocess
    lockgate.subprocess = fake  # type: ignore[attr-defined]
    try:
        value = (poll_locked_hint() if probe_timeout is None
                 else poll_locked_hint(probe_timeout))
    finally:
        lockgate.subprocess = real
    return value, fake

def test_the_probe_reads_loginctl_locked_hint_and_treats_every_command_failure_as_unknown():
    value, fake = with_fake_run(FakeCompleted(stdout="yes\n"))
    assert (fake.argv == ["loginctl", "show-session", "auto", "-p", "LockedHint",
                        "--value"]), ("loginctl argv is exactly the LockedHint query")
    assert (fake.kwargs.get("timeout") == DEFAULT_PROBE_TIMEOUT_S == 2.0), ("the default poll timeout is 2 s")
    assert (value is True), ("LockedHint=yes means locked")
    assert (with_fake_run(FakeCompleted(stdout="no\n"))[0] is False), ("LockedHint=no means unlocked")
    assert (with_fake_run(FakeCompleted(stdout="  NO \n"))[0] is False), ("output casing and whitespace tolerated")
    assert (with_fake_run(FakeCompleted(stdout="no"),
                        probe_timeout=0.5)[1].kwargs.get("timeout") == 0.5), ("a custom timeout reaches the subprocess")
    for name, outcome in (("garbage output", FakeCompleted(stdout="maybe")),
                          ("empty output", FakeCompleted(stdout="")),
                          ("non-zero exit", FakeCompleted(returncode=1,
                                                          stdout="yes")),
                          ("timeout", subprocess.TimeoutExpired(cmd="loginctl",
                                                                timeout=2.0)),
                          ("loginctl missing",
                           FileNotFoundError("no loginctl")),
                          ("a killed poll",
                           subprocess.CalledProcessError(-9, "loginctl"))):
        value, _ = with_fake_run(outcome)
        assert (value is None), (f"{name} is a poll failure (None), not a crash")

# --- 2. cached value: keep-last, expiry, restore ----------------------------

def test_poll_failures_keep_the_last_confirmed_state_until_the_expiry_turns_it_unknown():
    answers = iter([True])
    g = gate(lambda: next(answers, None))
    assert (g.is_locked() is None and g.is_unknown()), ("unknown before the first confirmation")
    broken = gate(lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                  logs=(raise_logs := []))
    assert (broken.poll_once() is None and broken.is_unknown()), ("a raising probe is a failure, never a raise out")
    assert (len(raise_logs) == 1 and "RuntimeError" in raise_logs[0]), ("a raising probe is logged with its exception")
    assert (g.poll_once() is True), ("poll_once returns the new cached value")

    kept = gate(lambda: True, unknown_after_s=10.0)
    kept.poll_once()
    set_probe(kept, lambda: None)
    for _ in range(3):
        kept.poll_once()
    assert (kept.is_locked() is True and not kept.is_unknown()), ("poll failures keep the last confirmed value")

    expiring = gate(lambda: False, unknown_after_s=0.01)
    expiring.poll_once()
    assert (expiring.poll_once() is False), ("a confirmation inside the window is still trusted")
    set_probe(expiring, lambda: None)
    time.sleep(0.03)
    assert (expiring.poll_once() is None and expiring.is_unknown()), ("a confirmation older than unknown_after_s becomes unknown")
    set_probe(expiring, lambda: True)
    assert (expiring.poll_once() is True), ("a later answer restores the state")

    logs: list[str] = []
    expiry_log = gate(lambda: True, logs=logs, unknown_after_s=0.01)
    expiry_log.poll_once()
    set_probe(expiry_log, lambda: None)
    time.sleep(0.03)
    expiry_log.poll_once()
    assert (len(logs) == 1 and "unknown" in logs[0] and "locked" in logs[0]), ("the flip to unknown is logged once, with the last answer")

# --- 3. the poller thread ---------------------------------------------------

def test_the_poller_thread_polls_on_its_interval_and_a_raising_probe_never_kills_it():
    calls: list[int] = []
    g = gate(lambda: calls.append(1) or False, poll_interval_s=0.01)
    g.start()
    g.start()  # idempotent: one poller per gate
    assert (wait_until(lambda: len(calls) >= 3, 2.0)), ("the poller polls on its interval")
    assert (g.is_locked() is False), ("the cached value is readable while polling")
    g.stop()
    assert (not any(t.name == "voicectl-lockgate" for t in threading.enumerate())), ("stop() joins the poller")
    n = len(calls)
    time.sleep(0.05)
    assert (len(calls) == n), ("no poll happens after stop()")
    g.stop()
    assert (not any(t.name == "voicectl-lockgate" for t in threading.enumerate())), ("stop() is idempotent")

    raises: list[int] = []

    def boom():
        raises.append(1)
        raise RuntimeError("session bus dead")

    stubborn = gate(boom, poll_interval_s=0.01)
    stubborn.start()
    assert (wait_until(lambda: len(raises) >= 3, 2.0)
          and any(t.name == "voicectl-lockgate"
                  for t in threading.enumerate())
          and stubborn.is_unknown()), ("a probe that raises never kills the poll thread")
    stubborn.stop()

# --- 4. the decision table --------------------------------------------------

def test_delivery_allowed_answers_the_poll_and_window_state_table_with_declared_reasons():
    locked, unlocked, unknown = (gate(lambda: True), gate(lambda: False),
                                 gate(lambda: None))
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
        (unknown, "org.kde.kscreenlocker_greet.desktop", False,
         "locked-window"),
    ]
    for g, app, allowed, reason in cases:
        got = delivery_allowed(g, app)
        assert (got == (allowed, reason)), (f"poll={g.is_locked()!r} wm_class={app!r} -> ({allowed}, "
              f"{reason!r})")
    assert (all(r in lockgate.REASONS for _, _, allowed, r in cases
              if not allowed)), ("every refusal reason is a declared token")

def test_a_disagreement_between_the_poll_and_the_window_refuses_and_logs_both_readings():
    logs: list[str] = []
    g = gate(lambda: True, logs=logs)
    g.poll_once()
    ok, reason = delivery_allowed(g, "konsole")
    assert (not ok and reason == "locked-disagree"), ("a poll/window conflict refuses")
    assert (len(logs) == 1 and "loginctl says locked" in logs[0]
          and "'konsole'" in logs[0] and "poll=True" in logs[0]), ("the poll-side conflict logs both readings")
    logs.clear()
    g2 = gate(lambda: False, logs=logs)
    g2.poll_once()
    ok, reason = delivery_allowed(g2, LOCKER_WM_CLASS)
    assert (not ok and reason == "locked-disagree"), ("the window-side conflict refuses too")
    assert (len(logs) == 1 and "loginctl says unlocked" in logs[0]
          and LOCKER_WM_CLASS in logs[0] and "poll=False" in logs[0]), ("the window-side conflict logs both readings")
    logs.clear()
    delivery_allowed(g2, "konsole")
    assert (logs == []), ("an agreement logs nothing")

# --- 5. press refuses -------------------------------------------------------

def test_a_press_on_a_locked_desktop_opens_nothing_and_logs_one_refusal_naming_the_reason():
    """Every refusal shape the guard can produce at press time."""
    for poll, app, reason in ((True, LOCKER_WM_CLASS, "locked-poll"),
                              (True, None, "locked-poll"),
                              (True, "konsole", "locked-disagree"),
                              (False, LOCKER_WM_CLASS, "locked-disagree")):
        g = gate(lambda p=poll: p)
        g.poll_once()
        with Seams(app=app) as s:
            h = live_session(g, frames=(b"\0\0" * 16,))
            refused = h["sess"].press()
        assert (h["recs"] == [] and h["sess"]._reader is None), (f"press refused ({reason}): no recorder built, nothing live")
        assert (refused is False), (f"press refused ({reason}): press() says it opened nothing")
        assert (h["states"] == ["idle"]), (f"press refused ({reason}): capture state back to idle")
        assert (len(h["logs"]) == 1 and "refused" in h["logs"][0]
              and reason in h["logs"][0]), (f"press refused ({reason}): one log line naming the reason")
        evs = h["dbg"].locked()
        assert (len(evs) == 1 and evs[0]["action"] == "refuse"
              and evs[0]["reason"] == reason and evs[0]["route"] == "press"
              and evs[0]["poll"] is poll), (f"press refused ({reason}): one refuse event")
        assert (s.focus_calls == 1), (f"press refused ({reason}): one focused-window query")

def test_a_press_on_an_unlocked_desktop_opens_the_session_and_emits_no_locked_event():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,))
        opened = h["sess"].press()
        assert (h["states"] == ["rec"] and h["recs"][0].starts == 1), ("an unlocked press opens the session as before")
        assert (opened is True), ("an unlocked press says it opened a session")
        h["sess"].release()
    assert (h["dbg"].locked() == []), ("an allowed press emits no locked event")

# --- 6. the mid-hold abort --------------------------------------------------

def test_a_lock_arriving_during_a_hold_aborts_the_session_without_waiting_for_the_release():
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}

    def on_frame():
        state["n"] += 1
        if state["n"] == 5:
            set_probe(g, lambda: True)  # the desktop locks mid-hold
        g.poll_once()                   # the poller's work, timed by the frames

    with Seams(app="konsole"):
        h = live_session(g, frames=[b"\0\0" * 160] * 20, on_frame=on_frame)
        h["sess"].press()
        reached_idle = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        h["sess"].release()  # and the owner's key release arrives late
    assert (reached_idle and state["n"] < 20), ("the locked session ends without waiting for the release")
    assert (h["recs"][0].stopped
          and h["recs"][0].stops >= 1), ("the recorder was stopped")
    assert (h["eng"].sizes == []), ("nothing was transcribed")
    assert (not h["pastes"] and not h["emitted"]), ("nothing was pasted or emitted")
    assert (h["sess"]._killed is True), ("the kill-switch flag is what blocks a late paste")
    assert (any("aborted" in line and "locked-poll" in line for line in h["logs"])), ("the abort is logged")
    evs = h["dbg"].locked()
    assert (len(evs) == 1 and evs[0]["action"] == "abort"
          and evs[0]["reason"] == "locked-poll" and evs[0]["route"] == "live"
          and evs[0]["poll"] is True and "wm_class" not in evs[0]), ("the abort is one locked event, no window reading")
    assert (h["sess"]._reader is None), ("the reader handle is cleared, so a later press works")
    set_probe(g, lambda: False)  # the owner unlocks
    g.poll_once()
    with Seams(app="konsole"):
        h["sess"].press()
        assert (h["states"][-1:] == ["rec"] and len(h["recs"]) == 2), ("dictation recovers once the desktop is unlocked")
        h["sess"].release()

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
        h["sess"].press()
        wait_until(lambda: state["n"] >= 8, 5.0)
        assert (h["states"][-1:] == ["rec"] and state["n"] >= 8), ("an unknown poll leaves the session live")
        h["sess"].release()
    assert (h["dbg"].locked() == []), ("an unknown poll aborts nothing")

def test_the_press_after_an_abort_and_unlock_opens_a_new_working_session():
    """regression (owner field report, live KDE): after
    a mid-session abort and an unlock, the NEXT press must be a fully working
    session. Presses and releases go through the REAL Ptt handler callbacks —
    the front door every field press enters — and this is the wedge the
    first LiveSession-level test missed: the auto-repeat gate arms on press
    and only that key's release disarms it, while the abort ends the session
    with the key still logically held, and the held key's keyup never has to
    arrive (the lock screen's keyboard grab swallows it — the same lost
    keyup that forces capture.py's cap watchdog). Armed forever after that,
    the gate drops every later press as auto-repeat: presses capture and
    transcribe nothing, log nothing, and only a restart recovers.

    Above the gate the recovery machinery must also be whole: a NEW recorder
    starts, a reader thread runs, frames flow, and a segment reaches the
    paste/deliver seam — the VAD double closes an utterance on the second
    session's third frame."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}

    def on_frame():
        state["n"] += 1
        if state["n"] == 5:
            set_probe(g, lambda: True)  # the desktop locks mid-hold
        g.poll_once()                   # the poller's work, timed by the frames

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

    vads: list[EmittingVad] = []

    def vad_for():
        # session 1 never reaches its emit threshold — the abort comes first;
        # session 2 closes an utterance on its third frame.
        vads.append(EmittingVad(3 if vads else 10 ** 9))
        return vads[-1]

    KEY = object()  # stands in for the pynput Key the listener compares with

    with Seams(app="konsole"):
        pt_box: dict = {}
        # the daemon's late-bound wiring: Ptt is constructed after the
        # session, and the abort disarms it through this callable
        h = live_session(g, frames=[b"\0\0" * 160] * 20, on_frame=on_frame,
                         vad_factory=vad_for,
                         ptt_disarm=lambda: pt_box["pt"].disarm())
        pt = Ptt(key="pause",
                 on_press=h["sess"].press, on_release=h["sess"].release)
        pt_box["pt"] = pt
        key_press, key_release = pt._press_release_callbacks(KEY)
        assert (pt._down is False and pt._active is False), ("the gate starts disarmed")
        key_press(KEY)  # the owner presses to arm
        assert (h["states"][-1:] == ["rec"]), ("the press reaches the daemon and opens a session")
        assert (wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)), ("the session is the one that aborts")
        # the owner's keyup never arrives: the locker's grab ate it — the
        # only thing that could disarm the gate is gone
        set_probe(g, lambda: False)  # the owner unlocks
        g.poll_once()
        key_press(KEY)  # the first press after unlocking
        assert (h["states"][-1:] == ["rec"]), ("the press after unlock is not refused and not silently "
              "dropped by the gate")
        sess = h["sess"]
        assert (len(h["recs"]) == 2 and h["recs"][1].starts == 1), ("the press after unlock starts a NEW recorder, not the no-op "
              "path")
        assert (sess._reader is not None and sess._reader.is_alive()), ("the press after unlock runs a reader thread")
        assert (wait_until(lambda: len(vads) == 2 and vads[-1].feeds >= 3, 5.0)), ("frames flow into the VAD after unlock")
        assert (wait_until(lambda: h["pastes"] == ["spoken words "], 5.0)), ("a segment reaches the deliver seam after unlock")
        key_release(KEY)  # this time the keyup does arrive, re-arming the gate
        key_press(KEY)    # the stop press
        assert (h["states"][-1:] == ["idle"]), ("the recovered session releases normally")

# --- 7. the rescue lane -----------------------------------------------------

def run_rescue(g: LockGate, app, *, phrase="page down",
               matched="page down"):
    """Drive the worker's rescue lane directly with one candidate.

    No press(): the reader thread would abort a live session the moment the
    cached flag says locked, and that path has its own test above — this one is
    about the paste decision inside _rescue_route. `_sid` is the debug context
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
    h, s, fired = run_rescue(gate(lambda: True), LOCKER_WM_CLASS)
    assert (h["pastes"] == []), ("a locked rescue does not paste")
    assert (len(h["sess"]._rescue_delivered) == 0), ("a locked rescue leaves the delivered ledger empty")
    assert (fired is False), ("a locked rescue is not the kill-switch exit")
    assert (any("rescue" in line and "locked-poll" in line for line in h["logs"])), ("the rescue refusal is logged")
    evs = h["dbg"].locked()
    assert (len(evs) == 1 and evs[0]["action"] == "blocked"
          and evs[0]["route"] == "rescue" and evs[0]["reason"] == "locked-poll"
          and evs[0]["poll"] is True
          and evs[0]["wm_class"] == LOCKER_WM_CLASS), ("the rescue refusal is one blocked event with both readings")
    assert (not any(f.get("fired") for e, f in h["dbg"].events
                  if e == "rescue_decode")), ("a blocked rescue never reports fired")

def test_an_unlocked_rescue_still_fires_exactly_once_and_emits_no_locked_event():
    h, s, fired = run_rescue(gate(lambda: False), "konsole")
    assert (h["pastes"] == ["page down"] and h["sess"]._rescue_delivered
          and fired is False), ("the unlocked rescue still fires exactly once")
    assert (h["dbg"].locked() == []), ("an allowed rescue emits no locked event")
    h2, _, _ = run_rescue(gate(lambda: False), "konsole",
                          phrase="not in the map")
    assert (h2["dbg"].locked() == [] and h2["pastes"] == []), ("a missed rescue pastes nothing and emits no locked event")

# --- 8. the delivery router -------------------------------------------------

def test_a_locked_desktop_refuses_the_command_and_dictation_routes_with_one_blocked_event_each():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS) as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)
        deliver("page down")            # keys route
        deliver("write a haiku")        # dictation paste route
    assert (s.runs == []), ("keys route refused: no executor ran")
    assert (s.pastes == []), ("dictation route refused: no clipboard write")
    evs = dbg.locked()
    assert ([(e["action"], e["route"]) for e in evs]
          == [("blocked", "command"), ("blocked", "dictation")]), ("a refused command and a refused dictation each emit one event")
    assert (all(e["reason"] == "locked-poll" and e["poll"] is True
              and e["wm_class"] == LOCKER_WM_CLASS for e in evs)), ("the blocked events carry the decision and both readings")
    assert (not [e for e, _ in dbg.events if e == "deliver"]), ("no deliver event for a refused utterance")

def test_a_locked_desktop_refuses_typing_into_the_overview_as_a_dictation_route():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS, overview=True) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=g)("open console")
    assert (s.types == []), ("the overview type route refused: no keystrokes")
    assert (len(dbg.locked()) == 1 and dbg.locked()[0]["route"] == "dictation"), ("the overview refusal is a dictation block")

def test_only_a_positive_unlock_delivers_while_disagreement_and_unknown_refuse():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)("page down")
    assert (s.runs == [] and dbg.locked()[0]["reason"] == "locked-disagree"), ("a poll/window disagreement refuses the command outright")

    unknown = gate(lambda: None)
    with Seams(app=None) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)(
            "some prose")
    assert (s.pastes == [] and dbg.locked()[0]["reason"] == "locked-unknown"), ("unknown state with no window proof refuses")

    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)(
            "some prose")
    assert (len(s.pastes) == 1 and dbg.locked() == []), ("unknown + a concrete non-locker class is a positive unlock")

def test_a_guarded_utterance_asks_the_focused_window_exactly_once_and_keeps_its_chords():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v",
                               {"konsole": "ctrl+shift+v"}, dbg, lock_gate=g)
        deliver("page down")
        deliver("some prose")
    assert (len(s.runs) == 1 and len(s.pastes) == 1), ("allowed routes run")
    assert (s.focus_calls == 2), ("a guarded utterance queries the focused window exactly once")
    assert (s.pastes[0][1] == {"restore_ms": 750, "paste_keys": "ctrl+v",
                             "paste_keys_by_class":
                                 {"konsole": "ctrl+shift+v"}}), ("the guarded paste still carries the configured chords")
    assert (dbg.locked() == []), ("an allowed utterance emits no locked event")

def test_an_unwired_lock_gate_leaves_the_guarded_routes_running_with_one_focus_query():
    """lock_gate=None (every pre-fix call site and test): the guard is simply
    absent — one focus query, no locked event, no window check."""
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg)("page down")
    assert (len(s.runs) == 1), ("unguarded route still runs the command")
    assert (s.focus_calls == 1 and dbg.locked() == []), ("unguarded route costs one focus query and no locked event")
    h = live_session(None, frames=(b"\0\0" * 160,) * 3)
    h["sess"].press()
    wait_until(lambda: len(h["recs"]) == 1, 0.2)
    h["sess"].release()
    assert (h["dbg"].locked() == [] and h["states"] == ["rec", "idle"]), ("unguarded live session behaves as before")
    assert (h["dbg"].named("press") == []), ("an unwired press emits no press-arrival event (no new I/O)")

# --- 9. press arrival, with no session open --------------------------------

def test_press_writes_one_press_line_per_arrival_naming_the_guard_decision():
    """press() writes one "press" line per press that reached the daemon,
    allowed or refused: the answer to "did the owner's press get there at all,
    and what did the guard decide", which a refusal used to leave nowhere."""
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS):
        h = live_session(g, frames=(b"\0\0" * 16,))
        h["sess"].press()
    evs = h["dbg"].named("press")
    assert (len(evs) == 1 and evs[0]["allowed"] is False
          and evs[0]["reason"] == "locked-poll" and evs[0]["poll"] is True
          and evs[0]["wm_class"] == LOCKER_WM_CLASS), ("a refused press still leaves a press line")
    assert (all(set(e) <= set(EVENTS.get("press", ())) for e in evs)), ("the press line stays inside its contract")

    g2 = gate(lambda: True)
    g2.poll_once()
    with Seams(app="konsole"):
        h2 = live_session(g2, frames=(b"\0\0" * 160,))
        h2["sess"].press()
    assert (len(h2["dbg"].named("press")) == 1
          and h2["dbg"].named("press")[0]["allowed"] is False
          and h2["dbg"].named("press")[0]["reason"] == "locked-disagree"), ("the press line names the disagreement it refused on")

    g3 = gate(lambda: False)
    g3.poll_once()
    with Seams(app="konsole"):
        h3 = live_session(g3, frames=(b"\0\0" * 160,))
        h3["sess"].press()
        h3["sess"].release()
    assert (len(h3["dbg"].named("press")) == 1
          and h3["dbg"].named("press")[0]["allowed"] is True
          and h3["dbg"].named("press")[0]["reason"] == ""), ("a plainly unlocked press says allowed with no reason")

def orphan_lines(root: Path) -> list[dict]:
    """Parsed <root>/orphan-events.jsonl, [] when the file does not exist (the
    pre-fix shape this file's checks are written to survive)."""
    path = root / ORPHAN_EVENTS
    if not path.is_file():
        return []
    return [json.loads(l) for l in
            path.read_text(encoding="utf-8").splitlines()]

def test_sessionless_events_land_in_the_orphan_file_keeping_the_events_jsonl_line_shape():
    """The writer half of the observability fix: debug mode on, no session
    open, and event() must still persist — <capture root>/orphan-events.jsonl,
    same line shape as events.jsonl."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "captures"   # the constructor must not create it
        dbg = DebugLog(root=root, enabled=True)

        def press_line(log: DebugLog, **fields):
            """event() must persist, never raise, whatever the session state."""
            try:
                log.event("press", **fields)
            except (ValueError, OSError) as e:
                assert (False), (f"a press event is written, not raised ({e})")

        assert (not root.exists()), ("no capture directory before the first line")
        press_line(dbg, poll=True, wm_class="konsole", allowed=False,
                   reason="locked-disagree")
        lines = orphan_lines(root)
        assert (len(lines) == 1
              and sorted(p.name for p in root.iterdir()) == [ORPHAN_EVENTS]), ("the sessionless line lands in orphan-events.jsonl")
        assert (len(lines) == 1 and lines[0].get("ev") == "press"
              and lines[0].get("allowed") is False
              and lines[0].get("reason") == "locked-disagree"
              and TS_RE.match(str(lines[0].get("ts"))) is not None), ("the orphan line has events.jsonl's shape")
        sid = dbg.open_session("toggle", True, {})
        dbg.event("transcribe", sid=sid, g="g0", ms=1, chars=0, text="")
        session_events = [json.loads(l) for l in
                          (dbg.dir / "events.jsonl").read_text(
                              encoding="utf-8").splitlines()]
        assert ([e["ev"] for e in session_events] == ["session_open", "transcribe"]
              and len(orphan_lines(root)) == 1), ("an event inside a session still goes to events.jsonl")
        dbg.close_session()
        press_line(dbg, poll=None, wm_class=None, allowed=False,
                   reason="locked-unknown")
        lines = orphan_lines(root)
        assert (len(lines) == 2 and lines[1]["allowed"] is False
              and lines[1]["reason"] == "locked-unknown"
              and lines[1]["poll"] is None), ("a closed session's events are orphans again (append, no loss)")
        dbg.event("vad_onset", sid="s9", g="g9", sample=1)
        assert (len(orphan_lines(root)) == 2), ("a session event with no session open is still dropped "
              "(only SESSIONLESS names go to the orphan file)")
        off = DebugLog(root=Path(td) / "off", enabled=False)
        press_line(off, poll=None, wm_class=None, allowed=True, reason="")
        assert (not (Path(td) / "off").exists()), ("a disabled DebugLog still writes nothing")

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
            h["sess"].press()
        lines = orphan_lines(root)
        assert (len(lines) == 2
              and not any(p.name.startswith("session-")
                          for p in root.iterdir())), ("the refused press is on disk although no session dir exists")
        by_ev = {l["ev"]: l for l in lines}
        press = by_ev.get("press", {})
        locked = by_ev.get("locked", {})
        assert (press.get("allowed") is False
              and press.get("reason") == "locked-poll"
              and press.get("wm_class") == LOCKER_WM_CLASS), ("the orphan press line proves the press arrived")
        assert (locked.get("action") == "refuse"
              and locked.get("route") == "press"), ("the orphan locked line carries the guard's own account")

# --- 10. the key gate after a refusal, and a raising abort -----------------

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

def test_a_refused_press_rolls_back_the_voice_detection_flag_but_leaves_the_auto_repeat_gate_armed():
    """A refused press must leave the gate believing nothing is open. In
    voice-detection mode (the field host's mode) an `_active` left true turns
    the next press into a stop for a session that never existed — every second
    press silent. The auto-repeat gate (`_down`) stays armed until the keyup:
    the rollback must not open the door to X auto-repeat."""
    KEY = object()

    # the desync the owner hit
    cb = Verdicts(False, True)
    stops: list[int] = []
    pt = Ptt(key="pause", on_press=cb,
             on_release=lambda: stops.append(1))
    kp, kr = pt._press_release_callbacks(KEY)
    kp(KEY)
    assert (cb.calls == 1 and pt._active is False), ("voice-detection: a refused press leaves no session flag behind")
    assert (pt._down is True), ("voice-detection: the auto-repeat gate is untouched by the rollback")
    kp(KEY)  # X auto-repeat, the key still physically down
    assert (cb.calls == 1 and stops == []), ("voice-detection: auto-repeat still cannot re-enter the daemon")
    kr(KEY)  # the keyup of that press arrives (the desktop is unlocked)
    kp(KEY)  # the next press
    assert (cb.calls == 2 and stops == [] and pt._active is True), ("voice-detection: the next press opens, it is not a silent stop")
    kr(KEY)  # release, then press again: the stop
    kp(KEY)
    assert (stops == [1] and pt._active is False), ("voice-detection: the press after an open session stops it")

    # an older caller that says nothing (the pre-fix contract)
    cb3 = Verdicts(None, None)
    stops3: list[int] = []
    pt3 = Ptt(key="pause", on_press=cb3, on_release=lambda: stops3.append(1))
    kp3, kr3 = pt3._press_release_callbacks(KEY)
    kp3(KEY)
    kp3(KEY)  # auto-repeat while the key is still physically down
    assert (cb3.calls == 1 and pt3._active is True), ("a callback returning None still means success (old callers)")
    kr3(KEY)
    kp3(KEY)  # the next real press: voice detection reads it as the stop
    assert (cb3.calls == 1 and stops3 == [1]), ("the re-armed press stops the session, it is not dropped")
    kr3(KEY)
    kp3(KEY)
    assert (cb3.calls == 2), ("and a press after that stop opens a session again")

def test_in_voice_detection_mode_the_press_after_an_unlock_reaches_the_daemon_and_opens():
    """The owner's front door ([ptt] mode = toggle — the mode every field
    capture reports) across the whole field sequence, driven through the REAL
    handler callbacks: press opens, the screen locks mid-session (abort), the
    owner presses again while it is still locked — the reflex — and is refused,
    then the owner unlocks and presses: THAT press must open.

    The wedge is voice-detection specific. A refused press left `_active` true,
    so the next press was read as a stop and fired at a session that was never
    opened (silent, nothing in any capture), and only the press after that
    opened one — every second press lost. Rolling the refusal back makes the
    press after the unlock reach the daemon and open. The auto-repeat gate
    (`_down`) is deliberately untouched by the rollback: its keyup is what
    re-arms the gate, which is exactly the flag a locker-swallowed keyup
    wedges."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}
    KEY = object()
    with Seams(app="konsole"):
        def on_frame():
            state["n"] += 1
            if state["n"] == 4:
                set_probe(g, lambda: True)   # the screen locks mid-session
            g.poll_once()

        pt_box: dict = {}
        h = live_session(g, frames=[b"\0\0" * 160] * 30, on_frame=on_frame,
                         ptt_disarm=lambda: pt_box["pt"].disarm())
        pt = Ptt(key="pause", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        kp, kr = pt._press_release_callbacks(KEY)
        kp(KEY)                          # press #1: open
        opened_first = (h["states"][-1:] == ["rec"] and pt._active
                        and h["recs"][0].starts == 1)
        aborted = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        pastes_after_abort = list(h["pastes"])
        kr(KEY)                          # that press's keyup arrives late
        kp(KEY)                          # press #2, still locked: refused
        refused = (len(h["recs"]) == 1 and pt._active is False
                   and h["states"][-1:] == ["idle"])
        kr(KEY)                          # the reflex press's keyup
        set_probe(g, lambda: False)      # the owner unlocks
        g.poll_once()
        kp(KEY)                          # press #3: must open
        opened_second = (h["states"][-1:] == ["rec"] and len(h["recs"]) == 2
                         and pt._active)
        kr(KEY)                          # release, then press #4: the stop
        kp(KEY)
        stopped = h["states"][-1:] == ["idle"] and pt._active is False
    assert (opened_first), ("voice-detection: press #1 opens a session")
    assert (aborted), ("voice-detection: the mid-hold lock aborts it")
    assert (pastes_after_abort == []), ("voice-detection: the aborted session delivered nothing")
    assert (refused), ("voice-detection: the reflex press while locked builds no recorder "
          "and leaves no session flag")
    assert (opened_second), ("voice-detection: the press after the unlock reaches the daemon and "
          "opens")
    assert (stopped), ("voice-detection: the next press closes it, with nothing desynced")

def test_a_raising_abort_step_is_logged_and_the_remaining_abort_steps_still_run():
    """round two: one raising abort step re-wedged the daemon. teardown
    is the step most likely to raise (thread joins, the VAD close, the capture
    patch), and both the reader-handle clear and the key-gate disarm ran AFTER
    it — so the raise left a non-None reader (press() a permanent no-op) and an
    armed gate, with no log line about it. Every step must fail alone."""
    g = gate(lambda: False)
    g.poll_once()
    state = {"n": 0}
    disarms: list[int] = []

    with Seams(app="konsole"):
        box: dict = {}  # the session, once built, for the frame hook to patch

        def raising_teardown() -> None:
            """The real teardown's work, then the raise: the point is the
            RAISE, not a half-cleaned session — a teardown that got through
            its joins still has to be followed by the abort's own steps (and
            this way no worker thread is stranded by the test itself)."""
            box["real"]()
            raise RuntimeError("teardown wedged")

        def on_frame():
            state["n"] += 1
            if state["n"] == 4:
                set_probe(g, lambda: True)   # the screen locks mid-session
                box["sess"].teardown = raising_teardown  # this step dies
            g.poll_once()

        h = live_session(g, frames=[b"\0\0" * 160] * 30, on_frame=on_frame,
                         ptt_disarm=lambda: disarms.append(1))
        box["sess"] = h["sess"]
        box["real"] = h["sess"].teardown
        h["sess"].press()
        reached_idle = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        reader_cleared = h["sess"]._reader is None
        released = h["sess"]._released is True
        rec_stopped = h["recs"][0].stopped
        failed = [l for l in h["logs"]
                  if "teardown" in l and "failed" in l]
        set_probe(g, lambda: False)  # the owner unlocks
        g.poll_once()
        opened = h["sess"].press()
        recovered = opened is True and h["states"][-1:] == ["rec"]
        h["sess"].release()
    assert (len(failed) == 1 and "teardown" in failed[0]), ("the raising abort step is logged with the step that failed")
    assert (reader_cleared), ("the abort still cleared the reader handle")
    assert (released), ("the abort still marked the session released")
    assert (rec_stopped), ("the abort still stopped the recorder")
    assert (disarms == [1]), ("the abort still disarmed the key gate")
    assert (reached_idle), ("the abort still put the capture state back to idle")
    assert (recovered), ("the press after a raising abort opens a session again")

# --- 11. auto-resume after the unlock -------------

def test_a_confirmed_unlock_reopens_the_aborted_session_without_another_press():
    """The owner's resting state, restored by the DAEMON: press opens, the
    screen locks and aborts the session, and the NEXT confirmed-unlocked poll
    re-opens it WITHOUT another press — a new recorder, live state, and the
    voice-detection gate engaged so the owner's next press is the normal stop
    of the re-armed session (not a second session, not a silent no-op). The
    poller runs as a thread so this is the real "within one poll interval"
    promise, not a hand-stepped one."""
    g_box: dict = {}
    KEY = object()
    with Seams(app="konsole"):
        pt_box: dict = {}
        h = live_session(None, frames=(),
                         ptt_disarm=lambda: pt_box["pt"].disarm(),
                         ptt_engage=lambda: pt_box["pt"].engage_session())

        def set_locked(locked: bool) -> None:  # the field's logind, scripted
            g_box["locked"] = locked

        unlock_calls: list[bool] = []
        g = LockGate(probe=lambda: g_box.get("locked", False),
                     log=h["logs"].append, poll_interval_s=0.01,
                     on_unlock=lambda: unlock_calls.append(
                         daemon_rearm(h["sess"])()))
        g_box["locked"] = False
        g.start()
        h["sess"]._lock_gate = g  # the run() wiring: the session reads the
                                  # gate that owns the rearm wiring
        pt = Ptt(key="pause", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        kp, kr = pt._press_release_callbacks(KEY)
        kp(KEY)                       # the owner arms voice detection
        kr(KEY)
        opened = wait_until(lambda: (h["states"][-1:] == ["rec"]
                                     and len(h["recs"]) == 1), 5.0)
        set_locked(True)              # the screen locks
        aborted = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        # the daemon rearms on the transition — Ptt is NOT touched here
        set_locked(False)             # the owner unlocks
        rearmed = wait_until(lambda: (len(h["recs"]) == 2
                                      and h["states"][-1:] == ["rec"]
                                      and pt._active is True), 5.0)
        # snapshot BEFORE the stop press: the recorder must be live right now
        rec2 = h["recs"][1] if len(h["recs"]) > 1 else None
        rec2_live = (rec2 is not None and rec2.starts == 1
                     and not rec2.stopped)
        kp(KEY)                       # the next real press: the normal stop
        stopped = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        no_third = True
        time.sleep(0.1)
        no_third = len(h["recs"]) == 2
        kr(KEY)
        nothing_pasted = h["pastes"] == []
        g.stop()
    assert (opened), ("auto-resume: press #1 opened the resting session")
    assert (aborted), ("auto-resume: the lock aborted it")
    assert (rearmed), ("auto-resume: the unlock re-opened it with no press — new "
          "recorder, live state, gate engaged")
    assert (rec2_live), ("auto-resume: the re-armed recorder is the one running")
    assert (stopped and rec2.stopped), ("auto-resume: the next press stops the re-armed session")
    assert (no_third), ("auto-resume: the stop opened nothing else")
    assert (h["sess"]._rearm is False), ("auto-resume: the normal stop cleared the rearm intent")
    assert (nothing_pasted), ("auto-resume: the aborted session delivered nothing")
    assert (unlock_calls == [True]), ("auto-resume: the poll consulted the session exactly once, on the "
          "transition, not while nothing was armed")

def test_a_refused_press_also_arms_the_rearm_that_the_next_unlock_fires_by_itself():
    """The press-time half of the ruling: a (re)start the guard refused is
    just as armed as a session the abort ended — after the unlock the daemon
    opens the session by itself, the gate's engage seam matches `_active` to
    it, and the owner's next real press is the normal stop."""
    g = gate(lambda: True)
    g.poll_once()
    pt_box: dict = {}
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,),
                         ptt_engage=lambda: pt_box["pt"].engage_session())
        fired: list[int] = []
        real = daemon_rearm(h["sess"])
        g._on_unlock = lambda: fired.append(1) or real()
        pt = Ptt(key="pause", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        refused = h["sess"].press()  # the owner presses while locked
        assert (refused is False and h["sess"]._rearm is True
              and h["recs"] == [] and pt._active is False), ("auto-resume: the refused press arms the intent, opens nothing")
        set_probe(g, lambda: False)
        g.poll_once()                # the unlock confirmation — no key touch
        opened = wait_until(lambda: (len(h["recs"]) == 1
                                     and h["states"][-1:] == ["rec"]
                                     and pt._active is True), 5.0)
        assert (opened and fired == [1]), ("auto-resume: the unlock opens the session by itself, gate "
              "engaged, exactly one transition hand-off")
        rearms = [e for e in h["dbg"].locked() if e["action"] == "rearm"]
        assert ([(e["action"], e["route"], e["poll"])
                                        for e in rearms]
              == [("rearm", "unlock", False)]), ("auto-resume: the rearm lands as one locked event (unlock "
              "route, unlocked poll)")
        KEY = object()
        kp, kr = pt._press_release_callbacks(KEY)
        kp(KEY)                      # the next real press: the normal stop
        closed = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        kr(KEY)
    assert (closed and pt._active is False and h["sess"]._rearm is False), ("auto-resume: the owner's next press stops the re-armed session")

def test_a_session_the_owner_stopped_by_hand_never_reopens_on_the_next_unlock():
    """The owner's stop is final: a session the owner closed by hand must not
    come back on the next lock cycle — the rearm intent is only ever set by
    the guard (abort / refusal), and a normal stop clears it."""
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,) * 6)
        g._on_unlock = daemon_rearm(h["sess"])
        h["sess"].press()
        h["sess"].release()
        assert (h["sess"]._rearm is False
              and [e for e in h["dbg"].locked() if e["action"] == "rearm"]
              == []), ("normal stop: the intent is clear and no rearm event exists")
        set_probe(g, lambda: True)
        g.poll_once()                 # a lock the session never sees
        set_probe(g, lambda: False)
        g.poll_once()                 # ... and its unlock — nothing rearms
        time.sleep(0.1)
        assert (h["sess"]._rearm is False and len(h["recs"]) == 1
              and h["states"][-1:] == ["idle"]), ("a stop leaves no intent, so the unlock opens nothing")

def test_the_kill_switch_clears_an_armed_rearm_so_a_later_unlock_stays_refused():
    """The kill switch outranks the intent: even when the guard had already
    armed a rearm, the kill-switch teardown clears it and a later unlock
    stays refused — the owner muted the mic, the daemon must not reopen it."""
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=[b"\0\0" * 160] * 30,
                         on_frame=g.poll_once)  # the poller's work, per frame
        g._on_unlock = daemon_rearm(h["sess"])
        h["sess"].press()
        set_probe(g, lambda: True)    # locked mid-session: the abort arms it
        wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        # the abort arms the intent as its last act, after state idle lands
        armed = wait_until(lambda: h["sess"]._rearm is True, 5.0)
        h["sess"].teardown()          # the kill-switch teardown
        set_probe(g, lambda: False)
        g.poll_once()                 # the unlock — refused
        time.sleep(0.1)
        assert (armed), ("kill switch: the abort had armed the intent")
        assert (h["sess"]._rearm is False and len(h["recs"]) == 1), ("kill switch: teardown cleared it and the unlock opens nothing")

def test_the_unlock_edge_fires_only_on_a_confirmed_locked_to_unlocked_transition():
    """The transition is CONFIRMED True -> CONFIRMED False, and only that:
    the first-ever reading of False fires nothing, a confirmed lock fires
    nothing, the flip to unknown fires nothing, an unknown whose last
    confirmed answer was False fires nothing even when it answers False —
    and an unknown whose last confirmed answer was LOCKED counts, so an
    unlock confirmed after a dead-probe window still rearms."""
    fired: list[int] = []
    g = gate(lambda: False)
    g._on_unlock = lambda: fired.append(1)
    g.poll_once()
    assert (fired == []), ("the first-ever reading of False is not a locked→unlocked edge")
    set_probe(g, lambda: True)
    g.poll_once()
    assert (fired == []), ("the lock confirmation itself fires nothing")
    set_probe(g, lambda: None)
    g._unknown_after_s = 0.01
    time.sleep(0.03)
    g.poll_once()
    assert (g.is_locked() is None
          and fired == []), ("the flip to unknown fires nothing")
    set_probe(g, lambda: False)
    g.poll_once()
    assert (fired == [1]), ("an unlock confirmed after expiry from a confirmed lock counts")

    unfired: list[int] = []
    g2 = gate(lambda: False)
    g2._on_unlock = lambda: unfired.append(1)
    g2.poll_once()
    set_probe(g2, lambda: None)
    g2._unknown_after_s = 0.01
    time.sleep(0.03)
    g2.poll_once()
    set_probe(g2, lambda: False)
    g2.poll_once()
    assert (g2.is_locked() is False and unfired == []), ("unknown→False after a confirmed False never fires")

def test_a_refused_rearm_keeps_the_intent_and_reopens_on_the_next_unlock_edge():
    """on_unlock fires exactly on the edge; if press() is still refused (the
    unlock was a blip, or logind raced the locker), clear-and-retry-once would
    drop the owner's armed state forever. Keep the intent, fire nothing until
    the NEXT confirmed locked→unlocked transition, then open."""
    g = gate(lambda: True)
    g.poll_once()
    # locker focus at first: edge 1's re-press is refused by the FOCUSED
    # LOCKER WINDOW (logind already answered unlocked — the field race), so
    # the retry story is real; the focus moves to konsole before edge 2.
    with Seams(app=LOCKER_WM_CLASS) as s:
        h = live_session(g, frames=(b"\0\0" * 160,) * 4)
        fired: list[int] = []
        real = daemon_rearm(h["sess"])
        g._on_unlock = lambda: fired.append(1) or real()
        h["sess"].press()             # refused: the intent arms
        set_probe(g, lambda: False)   # edge 1: the unlock confirmation
        fired1 = g.poll_once()
        time.sleep(0.05)
        mid = (h["sess"]._rearm is True and h["recs"] == []
               and h["states"][-1:] == ["idle"] and fired == [1])
        set_probe(g, lambda: True)    # locked again before the press could
        g.poll_once()
        s.app = "konsole"             # the locker's focus clears too
        set_probe(g, lambda: False)   # edge 2: the retry
        fired2 = g.poll_once()
        opened = wait_until(lambda: h["states"][-1:] == ["rec"], 2.0)
        h["sess"].release()
    assert (fired1 is False and mid), ("the transition edge fires on_unlock once, and the refused rearm "
          "keeps its intent")
    assert (fired2 is False and opened
          and len(fired) == 2), ("the refused rearm re-fires on the NEXT locked→unlocked "
          "transition and opens")
    assert (h["sess"]._rearm is False and h["recs"][0].starts == 1), ("a successful rearm clears the intent and opened the session")
    assert (len(h["dbg"].named("press")) == 3
          and sum(1 for e in h["dbg"].locked()
                  if e["action"] == "refuse") == 2
          and [e["action"] for e in h["dbg"].locked()
               if e["action"] == "rearm"] == ["rearm"]), ("the refused rearm stayed silent beyond its press lines (three "
          "presses reached the guard: refused, refused, allowed), and the "
          "success is the one rearm event")

def test_a_raising_unlock_handler_is_logged_and_the_poller_keeps_polling():
    """Same never-dies rule as the poll itself: a rearm handler that raises —
    even on every transition, even from the poller thread — stays inside the
    poll, is logged with its exception, and the guard keeps answering and
    stays stoppable."""
    calls: list[int] = []
    glog: list[str] = []

    def boom() -> None:
        calls.append(1)
        raise RuntimeError("rearm handler wedged")

    g = gate(lambda: False, logs=glog, on_unlock=boom)
    set_probe(g, lambda: True)
    g.poll_once()
    set_probe(g, lambda: False)
    g.poll_once()
    assert (len(calls) == 1 and g.is_locked() is False
          and any("RuntimeError" in l for l in glog)), ("a raising on_unlock is logged with its exception, not raised")

    # the thread shape, with a handler that raises on EVERY edge and a probe
    # that flip-flops: the poller survives, keeps polling, joins on stop().
    seen: list[int] = []
    tlog: list[str] = []

    def flipflop() -> bool:
        seen.append(1)
        return len(seen) % 2 == 0  # odd polls unlocked, even polls locked

    g2 = gate(flipflop, logs=tlog, on_unlock=boom, poll_interval_s=0.01)
    g2.start()
    polling = wait_until(lambda: len(seen) >= 8, 2.0)
    alive = any(t.name == "voicectl-lockgate" for t in threading.enumerate())
    g2.stop()
    joined = not any(t.name == "voicectl-lockgate"
                     for t in threading.enumerate())
    assert (polling and alive and len(calls) >= 3), ("a poller whose handler raises on every transition keeps polling")
    assert (joined and sum(1 for l in tlog if "RuntimeError" in l) >= 2), ("stop() still joins it, and every raise was logged")

def test_a_sessionless_rearm_engages_the_gate_and_lands_in_the_orphan_file():
    """Spec §3: orphan handling applies to the rearm's locked event like to
    the other locked events. The sessionless success shape is press()'s
    already-live no-op — the poll edge fires while a session is open with no
    debug session dir (the field shape the no-op exists for): the rearm
    succeeds, the gate engages, and the locked line goes to
    orphan-events.jsonl because no session dir is open to hold it."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        dbg = DebugLog(root=root, enabled=True)
        g = gate(lambda: False)
        g.poll_once()
        engages: list[int] = []
        with Seams(app="konsole"):
            h = live_session(g, dbg=dbg, frames=(b"\0\0" * 160,),
                             ptt_engage=lambda: engages.append(1))
            g._on_unlock = daemon_rearm(h["sess"])
            h["sess"]._rearm = True            # the guard had armed it
            h["sess"]._reader = object()       # live, no debug session open
            g._on_unlock()                     # the poll edge's hand-off
            lines = orphan_lines(root)
            assert (engages == [1] and h["sess"]._rearm is False), ("the sessionless rearm succeeds and engages the gate")
            assert (len(lines) == 1
                  and lines[0]["ev"] == "locked"
                  and lines[0]["action"] == "rearm"
                  and lines[0]["route"] == "unlock"
                  and lines[0]["poll"] is False
                  and not any(p.name.startswith("session-")
                              for p in root.iterdir())), ("the rearm line lands in orphan-events.jsonl, no session "
                  "dir opened")
            g._on_unlock()  # a second edge with nothing armed: silent
            assert (len(orphan_lines(root)) == 1), ("a rearm with nothing armed writes nothing further")

def test_no_live_or_lockgate_threads_are_stranded():
    stranded = [t.name for t in threading.enumerate()
                if t.name.startswith(("voicectl-live", "voicectl-lockgate"))]
    assert not stranded, "no voicectl-live or voicectl-lockgate threads stranded"
