#!/usr/bin/env python
"""tests/test_lockgate.py — VS-13 screen-lock guard, synthetic proof.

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
 10. press-arrival telemetry (round two, owner field report 2026-11-26): press()
     writes a "press" event (poll, wm_class, allowed, reason) whenever the guard
     is wired, and with no session open DebugLog.event() still persists the
     line, to <capture root>/orphan-events.jsonl — a press-time refusal happens
     BEFORE open_session, which is why the owner's wedged run showed nothing at
     all in any capture;
 11. a refused press rolls the key gate back — voice-detection (`_active`)
     first, because that is the mode the field host runs, and hold (`_held`) as
     well — so the NEXT press reaches the daemon; the auto-repeat gate (`_down`)
     is left intact, and callbacks that return None (every older caller) keep
     the previous behavior;
 12. the field cycle through the real Ptt callbacks in voice-detection mode:
     open, the lock aborts it, a reflex press while still locked is refused,
     unlock, press opens a NEW session, press closes it — no silent stop;
 13. one raising abort step no longer re-wedges the daemon: every remaining
     step of _locked_abort still runs, and the press after it works;
 14. auto-resume (owner ruling 2026-11-26): a confirmed locked→unlocked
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

FAILS: list[str] = []

# Spellings that are part of the capture contract, spelled out here rather than
# imported: a rename in the shipped code must fail a check, not the import.
ORPHAN_EVENTS = "orphan-events.jsonl"  # DebugLog's sessionless event file
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def wait_until(pred, timeout: float = 5.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.005)
    return False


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


class FakeRec:
    """Recorder.stream() stand-in: frame() calls on_frame (the deterministic
    seam that advances the gate mid-session) and pops a queued frame; after
    stop() it returns None, which is what a closed pipe gives."""

    def __init__(self, frames=(), on_frame=None) -> None:
        self._q = list(frames)
        self.on_frame = on_frame
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def frame(self) -> bytes | None:
        if self.on_frame is not None:
            self.on_frame()
        if self._q:
            return self._q.pop(0)
        return None if self.stopped else b""

    def stop(self) -> None:
        self.stopped = True
        self.stops += 1


class FakeVad:
    """StreamVad stand-in that never emits an utterance: these checks are about
    what must NOT happen, and silence keeps that unambiguous."""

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

    def text(self, slice: list[float], speech_s: float | None = None) -> str:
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
                 ptt_disarm=None, ptt_engage=None, mode: str = "hold"):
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
                       recorder=make_rec, stream_vad=vad_factory or FakeVad,
                       log=logs.append, dbg=spy, mode=mode)
    return {"sess": sess, "recs": recs, "states": states, "pastes": pastes,
            "emitted": emitted, "logs": logs, "eng": eng, "dbg": spy}


def daemon_rearm(sess, stop: threading.Event | None = None):
    """The daemon's lock.on_unlock wiring (VS-13 auto-resume, owner ruling
    2026-11-26): the poll edge hands off to the session's rearm intent, and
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


def t_poll_locked_hint_parse():
    value, fake = with_fake_run(FakeCompleted(stdout="yes\n"))
    check("loginctl argv is exactly the LockedHint query",
          fake.argv == ["loginctl", "show-session", "auto", "-p", "LockedHint",
                        "--value"])
    check("the default poll timeout is 2 s",
          fake.kwargs.get("timeout") == DEFAULT_PROBE_TIMEOUT_S == 2.0)
    check("LockedHint=yes means locked", value is True)
    check("LockedHint=no means unlocked",
          with_fake_run(FakeCompleted(stdout="no\n"))[0] is False)
    check("output casing and whitespace tolerated",
          with_fake_run(FakeCompleted(stdout="  NO \n"))[0] is False)
    check("a custom timeout reaches the subprocess",
          with_fake_run(FakeCompleted(stdout="no"),
                        probe_timeout=0.5)[1].kwargs.get("timeout") == 0.5)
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
        check(f"{name} is a poll failure (None), not a crash", value is None)


# --- 2. cached value: keep-last, expiry, restore ----------------------------

def t_keep_last_and_expiry():
    answers = iter([True])
    g = gate(lambda: next(answers, None))
    check("unknown before the first confirmation",
          g.is_locked() is None and g.is_unknown())
    broken = gate(lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                  logs=(raise_logs := []))
    check("a raising probe is a failure, never a raise out",
          broken.poll_once() is None and broken.is_unknown())
    check("a raising probe is logged with its exception",
          len(raise_logs) == 1 and "RuntimeError" in raise_logs[0])
    check("poll_once returns the new cached value", g.poll_once() is True)

    kept = gate(lambda: True, unknown_after_s=10.0)
    kept.poll_once()
    set_probe(kept, lambda: None)
    for _ in range(3):
        kept.poll_once()
    check("poll failures keep the last confirmed value",
          kept.is_locked() is True and not kept.is_unknown())

    expiring = gate(lambda: False, unknown_after_s=0.01)
    expiring.poll_once()
    check("a confirmation inside the window is still trusted",
          expiring.poll_once() is False)
    set_probe(expiring, lambda: None)
    time.sleep(0.03)
    check("a confirmation older than unknown_after_s becomes unknown",
          expiring.poll_once() is None and expiring.is_unknown())
    set_probe(expiring, lambda: True)
    check("a later answer restores the state", expiring.poll_once() is True)

    logs: list[str] = []
    expiry_log = gate(lambda: True, logs=logs, unknown_after_s=0.01)
    expiry_log.poll_once()
    set_probe(expiry_log, lambda: None)
    time.sleep(0.03)
    expiry_log.poll_once()
    check("the flip to unknown is logged once, with the last answer",
          len(logs) == 1 and "unknown" in logs[0] and "locked" in logs[0])


# --- 3. the poller thread ---------------------------------------------------

def t_poller_thread_lifecycle():
    calls: list[int] = []
    g = gate(lambda: calls.append(1) or False, poll_interval_s=0.01)
    g.start()
    g.start()  # idempotent: one poller per gate
    check("the poller polls on its interval",
          wait_until(lambda: len(calls) >= 3, 2.0))
    check("the cached value is readable while polling", g.is_locked() is False)
    g.stop()
    check("stop() joins the poller",
          not any(t.name == "voicectl-lockgate" for t in threading.enumerate()))
    n = len(calls)
    time.sleep(0.05)
    check("no poll happens after stop()", len(calls) == n)
    g.stop()
    check("stop() is idempotent",
          not any(t.name == "voicectl-lockgate" for t in threading.enumerate()))

    raises: list[int] = []

    def boom():
        raises.append(1)
        raise RuntimeError("session bus dead")

    stubborn = gate(boom, poll_interval_s=0.01)
    stubborn.start()
    check("a probe that raises never kills the poll thread",
          wait_until(lambda: len(raises) >= 3, 2.0)
          and any(t.name == "voicectl-lockgate"
                  for t in threading.enumerate())
          and stubborn.is_unknown())
    stubborn.stop()


# --- 4. the decision table --------------------------------------------------

def t_delivery_allowed_table():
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
    ]
    for g, app, allowed, reason in cases:
        got = delivery_allowed(g, app)
        check(f"poll={g.is_locked()!r} wm_class={app!r} -> ({allowed}, "
              f"{reason!r})", got == (allowed, reason))
    check("every refusal reason is a declared token",
          all(r in lockgate.REASONS for _, _, allowed, r in cases
              if not allowed))


def t_disagree_logs_both_readings():
    logs: list[str] = []
    g = gate(lambda: True, logs=logs)
    g.poll_once()
    ok, reason = delivery_allowed(g, "konsole")
    check("a poll/window conflict refuses",
          not ok and reason == "locked-disagree")
    check("the poll-side conflict logs both readings",
          len(logs) == 1 and "loginctl says locked" in logs[0]
          and "'konsole'" in logs[0] and "poll=True" in logs[0])
    logs.clear()
    g2 = gate(lambda: False, logs=logs)
    g2.poll_once()
    ok, reason = delivery_allowed(g2, LOCKER_WM_CLASS)
    check("the window-side conflict refuses too",
          not ok and reason == "locked-disagree")
    check("the window-side conflict logs both readings",
          len(logs) == 1 and "loginctl says unlocked" in logs[0]
          and LOCKER_WM_CLASS in logs[0] and "poll=False" in logs[0])
    logs.clear()
    delivery_allowed(g2, "konsole")
    check("an agreement logs nothing", logs == [])


# --- 5. press refuses -------------------------------------------------------

def t_press_refused_when_locked():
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
        check(f"press refused ({reason}): no recorder built, nothing live",
              h["recs"] == [] and h["sess"]._reader is None)
        check(f"press refused ({reason}): press() says it opened nothing",
              refused is False)
        check(f"press refused ({reason}): capture state back to idle",
              h["states"] == ["idle"])
        check(f"press refused ({reason}): one log line naming the reason",
              len(h["logs"]) == 1 and "refused" in h["logs"][0]
              and reason in h["logs"][0])
        evs = h["dbg"].locked()
        check(f"press refused ({reason}): one refuse event",
              len(evs) == 1 and evs[0]["action"] == "refuse"
              and evs[0]["reason"] == reason and evs[0]["route"] == "press"
              and evs[0]["poll"] is poll)
        check(f"press refused ({reason}): one focused-window query",
              s.focus_calls == 1)


def t_press_allowed_when_unlocked():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,))
        opened = h["sess"].press()
        check("an unlocked press opens the session as before",
              h["states"] == ["rec"] and h["recs"][0].starts == 1)
        check("an unlocked press says it opened a session", opened is True)
        h["sess"].release()
    check("an allowed press emits no locked event", h["dbg"].locked() == [])


# --- 6. the mid-hold abort --------------------------------------------------

def t_midhold_lock_aborts_the_session():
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
    check("the locked session ends without waiting for the release",
          reached_idle and state["n"] < 20)
    check("the recorder was stopped", h["recs"][0].stopped
          and h["recs"][0].stops >= 1)
    check("nothing was transcribed", h["eng"].sizes == [])
    check("nothing was pasted or emitted", not h["pastes"] and not h["emitted"])
    check("the kill-switch flag is what blocks a late paste",
          h["sess"]._killed is True)
    check("the abort is logged",
          any("aborted" in line and "locked-poll" in line for line in h["logs"]))
    evs = h["dbg"].locked()
    check("the abort is one locked event, no window reading",
          len(evs) == 1 and evs[0]["action"] == "abort"
          and evs[0]["reason"] == "locked-poll" and evs[0]["route"] == "live"
          and evs[0]["poll"] is True and "wm_class" not in evs[0])
    check("the reader handle is cleared, so a later press works",
          h["sess"]._reader is None)
    set_probe(g, lambda: False)  # the owner unlocks
    g.poll_once()
    with Seams(app="konsole"):
        h["sess"].press()
        check("dictation recovers once the desktop is unlocked",
              h["states"][-1:] == ["rec"] and len(h["recs"]) == 2)
        h["sess"].release()


def t_midhold_unknown_does_not_abort():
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
        check("an unknown poll leaves the session live",
              h["states"][-1:] == ["rec"] and state["n"] >= 8)
        h["sess"].release()
    check("an unknown poll aborts nothing", h["dbg"].locked() == [])


def t_next_press_after_the_abort_reaches_the_daemon():
    """VS-13 regression (owner field report, live KDE host 2026-11-26): after
    a mid-hold abort and an unlock, the NEXT press must be a fully working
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

    class EmittingVad(FakeVad):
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
        pt = Ptt(key="pause", mode="hold",
                 on_press=h["sess"].press, on_release=h["sess"].release)
        pt_box["pt"] = pt
        key_press, key_release = pt._handlers(KEY)
        check("the gate starts disarmed", pt._held is False)
        key_press(KEY)  # the owner presses and holds PTT
        check("the press reaches the daemon and opens a session",
              h["states"][-1:] == ["rec"])
        check("the session is the one that aborts",
              wait_until(lambda: h["states"][-1:] == ["idle"], 5.0))
        # the owner's keyup never arrives: the locker's grab ate it — the
        # only thing that could disarm the gate is gone
        set_probe(g, lambda: False)  # the owner unlocks
        g.poll_once()
        key_press(KEY)  # the first press after unlocking
        check("the press after unlock is not refused and not silently "
              "dropped by the gate", h["states"][-1:] == ["rec"])
        sess = h["sess"]
        check("the press after unlock starts a NEW recorder, not the no-op "
              "path", len(h["recs"]) == 2 and h["recs"][1].starts == 1)
        check("the press after unlock runs a reader thread",
              sess._reader is not None and sess._reader.is_alive())
        check("frames flow into the VAD after unlock",
              wait_until(lambda: len(vads) == 2 and vads[-1].feeds >= 3, 5.0))
        check("a segment reaches the deliver seam after unlock",
              wait_until(lambda: h["pastes"] == ["spoken words "], 5.0))
        key_release(KEY)  # this time the keyup does arrive, and closes it
        check("the recovered session releases normally",
              h["states"][-1:] == ["idle"])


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


def t_rescue_refuses_when_locked():
    h, s, fired = run_rescue(gate(lambda: True), LOCKER_WM_CLASS)
    check("a locked rescue does not paste", h["pastes"] == [])
    check("a locked rescue leaves the delivered ledger empty",
          len(h["sess"]._rescue_delivered) == 0)
    check("a locked rescue is not the kill-switch exit", fired is False)
    check("the rescue refusal is logged",
          any("rescue" in line and "locked-poll" in line for line in h["logs"]))
    evs = h["dbg"].locked()
    check("the rescue refusal is one blocked event with both readings",
          len(evs) == 1 and evs[0]["action"] == "blocked"
          and evs[0]["route"] == "rescue" and evs[0]["reason"] == "locked-poll"
          and evs[0]["poll"] is True
          and evs[0]["wm_class"] == LOCKER_WM_CLASS)
    check("a blocked rescue never reports fired",
          not any(f.get("fired") for e, f in h["dbg"].events
                  if e == "rescue_decode"))


def t_rescue_pastes_when_unlocked():
    h, s, fired = run_rescue(gate(lambda: False), "konsole")
    check("the unlocked rescue still fires exactly once",
          h["pastes"] == ["page down"] and h["sess"]._rescue_delivered
          and fired is False)
    check("an allowed rescue emits no locked event", h["dbg"].locked() == [])
    h2, _, _ = run_rescue(gate(lambda: False), "konsole",
                          phrase="not in the map")
    check("a missed rescue pastes nothing and emits no locked event",
          h2["dbg"].locked() == [] and h2["pastes"] == [])


# --- 8. the delivery router -------------------------------------------------

def t_deliver_refuses_every_route():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS) as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)
        deliver("page down")            # keys route
        deliver("write a haiku")        # dictation paste route
    check("keys route refused: no executor ran", s.runs == [])
    check("dictation route refused: no clipboard write", s.pastes == [])
    evs = dbg.locked()
    check("a refused command and a refused dictation each emit one event",
          [(e["action"], e["route"]) for e in evs]
          == [("blocked", "command"), ("blocked", "dictation")])
    check("the blocked events carry the decision and both readings",
          all(e["reason"] == "locked-poll" and e["poll"] is True
              and e["wm_class"] == LOCKER_WM_CLASS for e in evs))
    check("no deliver event for a refused utterance",
          not [e for e, _ in dbg.events if e == "deliver"])


def t_deliver_refuses_typing_into_the_overview():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS, overview=True) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=g)("open console")
    check("the overview type route refused: no keystrokes", s.types == [])
    check("the overview refusal is a dictation block",
          len(dbg.locked()) == 1 and dbg.locked()[0]["route"] == "dictation")


def t_deliver_disagree_and_unknown():
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg, lock_gate=g)("page down")
    check("a poll/window disagreement refuses the command outright",
          s.runs == [] and dbg.locked()[0]["reason"] == "locked-disagree")

    unknown = gate(lambda: None)
    with Seams(app=None) as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)(
            "some prose")
    check("unknown state with no window proof refuses",
          s.pastes == [] and dbg.locked()[0]["reason"] == "locked-unknown")

    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(EMPTY, 750, "ctrl+v", {}, dbg, lock_gate=unknown)(
            "some prose")
    check("unknown + a concrete non-locker class is a positive unlock",
          len(s.pastes) == 1 and dbg.locked() == [])


def t_deliver_allowed_costs_one_focus_query():
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        deliver = make_deliver(MAP, 750, "ctrl+v",
                               {"konsole": "ctrl+shift+v"}, dbg, lock_gate=g)
        deliver("page down")
        deliver("some prose")
    check("allowed routes run", len(s.runs) == 1 and len(s.pastes) == 1)
    check("a guarded utterance queries the focused window exactly once",
          s.focus_calls == 2)
    check("the guarded paste still carries the configured chords",
          s.pastes[0][1] == {"restore_ms": 750, "paste_keys": "ctrl+v",
                             "paste_keys_by_class":
                                 {"konsole": "ctrl+shift+v"}})
    check("an allowed utterance emits no locked event", dbg.locked() == [])


def t_unwired_gate_changes_nothing():
    """lock_gate=None (every pre-VS-13 call site and test): the guard is simply
    absent — one focus query, no locked event, no window check."""
    with Seams(app="konsole") as s:
        dbg = GateSpy()
        make_deliver(MAP, 750, "ctrl+v", {}, dbg)("page down")
    check("unguarded route still runs the command", len(s.runs) == 1)
    check("unguarded route costs one focus query and no locked event",
          s.focus_calls == 1 and dbg.locked() == [])
    h = live_session(None, frames=(b"\0\0" * 160,) * 3)
    h["sess"].press()
    wait_until(lambda: len(h["recs"]) == 1, 0.2)
    h["sess"].release()
    check("unguarded live session behaves as before",
          h["dbg"].locked() == [] and h["states"] == ["rec", "idle"])
    check("an unwired press emits no press-arrival event (no new I/O)",
          h["dbg"].named("press") == [])


# --- 9. press arrival, with no session open --------------------------------

def t_press_event_records_the_guard_decision():
    """press() writes one "press" line per press that reached the daemon,
    allowed or refused: the answer to "did the owner's press get there at all,
    and what did the guard decide", which a refusal used to leave nowhere."""
    g = gate(lambda: True)
    g.poll_once()
    with Seams(app=LOCKER_WM_CLASS):
        h = live_session(g, frames=(b"\0\0" * 16,))
        h["sess"].press()
    evs = h["dbg"].named("press")
    check("a refused press still leaves a press line",
          len(evs) == 1 and evs[0]["allowed"] is False
          and evs[0]["reason"] == "locked-poll" and evs[0]["poll"] is True
          and evs[0]["wm_class"] == LOCKER_WM_CLASS)
    check("the press line stays inside its contract",
          all(set(e) <= set(EVENTS.get("press", ())) for e in evs))

    g2 = gate(lambda: True)
    g2.poll_once()
    with Seams(app="konsole"):
        h2 = live_session(g2, frames=(b"\0\0" * 160,))
        h2["sess"].press()
    check("the press line names the disagreement it refused on",
          len(h2["dbg"].named("press")) == 1
          and h2["dbg"].named("press")[0]["allowed"] is False
          and h2["dbg"].named("press")[0]["reason"] == "locked-disagree")

    g3 = gate(lambda: False)
    g3.poll_once()
    with Seams(app="konsole"):
        h3 = live_session(g3, frames=(b"\0\0" * 160,))
        h3["sess"].press()
        h3["sess"].release()
    check("a plainly unlocked press says allowed with no reason",
          len(h3["dbg"].named("press")) == 1
          and h3["dbg"].named("press")[0]["allowed"] is True
          and h3["dbg"].named("press")[0]["reason"] == "")


def orphan_lines(root: Path) -> list[dict]:
    """Parsed <root>/orphan-events.jsonl, [] when the file does not exist (the
    pre-fix shape this file's checks are written to survive)."""
    path = root / ORPHAN_EVENTS
    if not path.is_file():
        return []
    return [json.loads(l) for l in
            path.read_text(encoding="utf-8").splitlines()]


def t_orphan_events_persist_without_a_session():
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
                check(f"a press event is written, not raised ({e})", False)

        check("no capture directory before the first line", not root.exists())
        press_line(dbg, poll=True, wm_class="konsole", allowed=False,
                   reason="locked-disagree")
        lines = orphan_lines(root)
        check("the sessionless line lands in orphan-events.jsonl",
              len(lines) == 1
              and sorted(p.name for p in root.iterdir()) == [ORPHAN_EVENTS])
        check("the orphan line has events.jsonl's shape",
              len(lines) == 1 and lines[0].get("ev") == "press"
              and lines[0].get("allowed") is False
              and lines[0].get("reason") == "locked-disagree"
              and TS_RE.match(str(lines[0].get("ts"))) is not None)
        sid = dbg.open_session("toggle", True, {})
        dbg.event("transcribe", sid=sid, g="g0", ms=1, chars=0, text="")
        session_events = [json.loads(l) for l in
                          (dbg.dir / "events.jsonl").read_text(
                              encoding="utf-8").splitlines()]
        check("an event inside a session still goes to events.jsonl",
              [e["ev"] for e in session_events] == ["session_open", "transcribe"]
              and len(orphan_lines(root)) == 1)
        dbg.close_session()
        press_line(dbg, poll=None, wm_class=None, allowed=False,
                   reason="locked-unknown")
        lines = orphan_lines(root)
        check("a closed session's events are orphans again (append, no loss)",
              len(lines) == 2 and lines[1]["allowed"] is False
              and lines[1]["reason"] == "locked-unknown"
              and lines[1]["poll"] is None)
        dbg.event("vad_onset", sid="s9", g="g9", sample=1)
        check("a session event with no session open is still dropped "
              "(only SESSIONLESS names go to the orphan file)",
              len(orphan_lines(root)) == 2)
        off = DebugLog(root=Path(td) / "off", enabled=False)
        press_line(off, poll=None, wm_class=None, allowed=True, reason="")
        check("a disabled DebugLog still writes nothing",
              not (Path(td) / "off").exists())


def t_refused_press_without_a_session_is_on_disk():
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
        check("the refused press is on disk although no session dir exists",
              len(lines) == 2
              and not any(p.name.startswith("session-")
                          for p in root.iterdir()))
        by_ev = {l["ev"]: l for l in lines}
        press = by_ev.get("press", {})
        locked = by_ev.get("locked", {})
        check("the orphan press line proves the press arrived",
              press.get("allowed") is False
              and press.get("reason") == "locked-poll"
              and press.get("wm_class") == LOCKER_WM_CLASS)
        check("the orphan locked line carries the guard's own account",
              locked.get("action") == "refuse"
              and locked.get("route") == "press")


# --- 10. the key gate after a refusal, and a raising abort -----------------

class Verdicts:
    """The daemon's press-callback contract (VS-13 round two): True = a session
    is open, False = this press was refused, None = an older caller that says
    nothing (which must keep meaning success)."""

    def __init__(self, *verdicts) -> None:
        self.verdicts = list(verdicts)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.verdicts.pop(0) if self.verdicts else True


def t_refused_press_rolls_the_key_gate_back():
    """A refused press must leave the gate believing nothing is open. In
    voice-detection mode (the field host's mode) an `_active` left true turns
    the next press into a stop for a session that never existed — every second
    press silent; in hold mode a `_held` left true drops every later press as
    auto-repeat. The auto-repeat gate (`_down`) stays armed until the keyup:
    the rollback must not open the door to X auto-repeat."""
    KEY = object()

    # voice-detection mode (toggle) first: the mode the field host runs, and
    # the desync the owner hit
    cb = Verdicts(False, True)
    stops: list[int] = []
    pt = Ptt(key="pause", mode="toggle", on_press=cb,
             on_release=lambda: stops.append(1))
    kp, kr = pt._handlers(KEY)
    kp(KEY)
    check("voice-detection: a refused press leaves no session flag behind",
          cb.calls == 1 and pt._active is False)
    check("voice-detection: the auto-repeat gate is untouched by the rollback",
          pt._down is True)
    kp(KEY)  # X auto-repeat, the key still physically down
    check("voice-detection: auto-repeat still cannot re-enter the daemon",
          cb.calls == 1 and stops == [])
    kr(KEY)  # the keyup of that press arrives (the desktop is unlocked)
    kp(KEY)  # the next press
    check("voice-detection: the next press opens, it is not a silent stop",
          cb.calls == 2 and stops == [] and pt._active is True)
    kr(KEY)  # release, then press again: the stop
    kp(KEY)
    check("voice-detection: the press after an open session stops it",
          stops == [1] and pt._active is False)

    # hold mode: secondary coverage of the same contract
    cb2 = Verdicts(False, True)
    pt2 = Ptt(key="pause", mode="hold", on_press=cb2, on_release=lambda: None)
    key_press, key_release = pt2._handlers(KEY)
    key_press(KEY)
    check("hold: a refused press does not leave the gate armed",
          cb2.calls == 1 and pt2._held is False)
    key_press(KEY)  # the owner presses again
    check("hold: the next press reaches the daemon",
          cb2.calls == 2 and pt2._held is True)
    key_press(KEY)  # X auto-repeat, the key still down
    check("hold: the repeat gate still works after a rolled-back press",
          cb2.calls == 2 and pt2._held is True)
    key_release(KEY)
    key_press(KEY)
    check("hold: a real press after the keyup reaches the daemon again",
          cb2.calls == 3 and pt2._held is True)

    # an older caller that says nothing (the pre-VS-13 contract)
    cb3 = Verdicts(None, None)
    pt3 = Ptt(key="pause", mode="hold", on_press=cb3, on_release=lambda: None)
    kp3, kr3 = pt3._handlers(KEY)
    kp3(KEY)
    kp3(KEY)  # auto-repeat while held
    check("a callback returning None still means success (old callers)",
          cb3.calls == 1 and pt3._held is True)
    kr3(KEY)
    kp3(KEY)
    check("and the gate re-arms normally after the keyup", cb3.calls == 2)


def t_voice_detection_field_cycle_through_real_key_callbacks():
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
                         mode="toggle",
                         ptt_disarm=lambda: pt_box["pt"].disarm())
        pt = Ptt(key="pause", mode="toggle", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        kp, kr = pt._handlers(KEY)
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
    check("voice-detection: press #1 opens a session", opened_first)
    check("voice-detection: the mid-hold lock aborts it", aborted)
    check("voice-detection: the aborted session delivered nothing",
          pastes_after_abort == [])
    check("voice-detection: the reflex press while locked builds no recorder "
          "and leaves no session flag", refused)
    check("voice-detection: the press after the unlock reaches the daemon and "
          "opens", opened_second)
    check("voice-detection: the next press closes it, with nothing desynced",
          stopped)


def t_abort_survives_a_raising_teardown():
    """VS-13 round two: one raising abort step re-wedged the daemon. teardown()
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
    check("the raising abort step is logged with the step that failed",
          len(failed) == 1 and "teardown" in failed[0])
    check("the abort still cleared the reader handle", reader_cleared)
    check("the abort still marked the session released", released)
    check("the abort still stopped the recorder", rec_stopped)
    check("the abort still disarmed the key gate", disarms == [1])
    check("the abort still put the capture state back to idle", reached_idle)
    check("the press after a raising abort opens a session again", recovered)


# --- 11. auto-resume after the unlock (owner ruling 2026-11-26) -------------

def t_auto_resume_field_cycle():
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
        h = live_session(None, frames=(), mode="toggle",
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
        pt = Ptt(key="pause", mode="toggle", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        kp, kr = pt._handlers(KEY)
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
    check("auto-resume: press #1 opened the resting session", opened)
    check("auto-resume: the lock aborted it", aborted)
    check("auto-resume: the unlock re-opened it with no press — new "
          "recorder, live state, gate engaged", rearmed)
    check("auto-resume: the re-armed recorder is the one running", rec2_live)
    check("auto-resume: the next press stops the re-armed session",
          stopped and rec2.stopped)
    check("auto-resume: the stop opened nothing else", no_third)
    check("auto-resume: the normal stop cleared the rearm intent",
          h["sess"]._rearm is False)
    check("auto-resume: the aborted session delivered nothing", nothing_pasted)
    check("auto-resume: the poll consulted the session exactly once, on the "
          "transition, not while nothing was armed", unlock_calls == [True])


def t_auto_resume_refused_press_rearms():
    """The press-time half of the ruling: a (re)start the guard refused is
    just as armed as a session the abort ended — after the unlock the daemon
    opens the session by itself, the gate's engage seam matches `_active` to
    it, and the owner's next real press is the normal stop."""
    g = gate(lambda: True)
    g.poll_once()
    pt_box: dict = {}
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,), mode="toggle",
                         ptt_engage=lambda: pt_box["pt"].engage_session())
        fired: list[int] = []
        real = daemon_rearm(h["sess"])
        g._on_unlock = lambda: fired.append(1) or real()
        pt = Ptt(key="pause", mode="toggle", on_press=h["sess"].press,
                 on_release=h["sess"].release)
        pt_box["pt"] = pt
        refused = h["sess"].press()  # the owner presses while locked
        check("auto-resume: the refused press arms the intent, opens nothing",
              refused is False and h["sess"]._rearm is True
              and h["recs"] == [] and pt._active is False)
        set_probe(g, lambda: False)
        g.poll_once()                # the unlock confirmation — no key touch
        opened = wait_until(lambda: (len(h["recs"]) == 1
                                     and h["states"][-1:] == ["rec"]
                                     and pt._active is True), 5.0)
        check("auto-resume: the unlock opens the session by itself, gate "
              "engaged, exactly one transition hand-off",
              opened and fired == [1])
        rearms = [e for e in h["dbg"].locked() if e["action"] == "rearm"]
        check("auto-resume: the rearm lands as one locked event (unlock "
              "route, unlocked poll)", [(e["action"], e["route"], e["poll"])
                                        for e in rearms]
              == [("rearm", "unlock", False)])
        KEY = object()
        kp, kr = pt._handlers(KEY)
        kp(KEY)                      # the next real press: the normal stop
        closed = wait_until(lambda: h["states"][-1:] == ["idle"], 5.0)
        kr(KEY)
    check("auto-resume: the owner's next press stops the re-armed session",
          closed and pt._active is False and h["sess"]._rearm is False)


def t_user_stop_never_rearms():
    """The owner's stop is final: a session the owner closed by hand must not
    come back on the next lock cycle — the rearm intent is only ever set by
    the guard (abort / refusal), and a normal stop clears it."""
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,) * 6, mode="toggle")
        g._on_unlock = daemon_rearm(h["sess"])
        h["sess"].press()
        h["sess"].release()
        check("normal stop: the intent is clear and no rearm event exists",
              h["sess"]._rearm is False
              and [e for e in h["dbg"].locked() if e["action"] == "rearm"]
              == [])
        set_probe(g, lambda: True)
        g.poll_once()                 # a lock the session never sees
        set_probe(g, lambda: False)
        g.poll_once()                 # ... and its unlock — nothing rearms
        time.sleep(0.1)
        check("a stop leaves no intent, so the unlock opens nothing",
              h["sess"]._rearm is False and len(h["recs"]) == 1
              and h["states"][-1:] == ["idle"])


def t_kill_switch_teardown_never_rearms():
    """The kill switch outranks the intent: even when the guard had already
    armed a rearm, the kill-switch teardown clears it and a later unlock
    stays refused — the owner muted the mic, the daemon must not reopen it."""
    g = gate(lambda: False)
    g.poll_once()
    with Seams(app="konsole"):
        h = live_session(g, frames=[b"\0\0" * 160] * 30, mode="toggle",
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
        check("kill switch: the abort had armed the intent", armed)
        check("kill switch: teardown cleared it and the unlock opens nothing",
              h["sess"]._rearm is False and len(h["recs"]) == 1)


def t_unlock_edge_only_on_a_confirmed_lock_cycle():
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
    check("the first-ever reading of False is not a locked→unlocked edge",
          fired == [])
    set_probe(g, lambda: True)
    g.poll_once()
    check("the lock confirmation itself fires nothing", fired == [])
    set_probe(g, lambda: None)
    g._unknown_after_s = 0.01
    time.sleep(0.03)
    g.poll_once()
    check("the flip to unknown fires nothing", g.is_locked() is None
          and fired == [])
    set_probe(g, lambda: False)
    g.poll_once()
    check("an unlock confirmed after expiry from a confirmed lock counts",
          fired == [1])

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
    check("unknown→False after a confirmed False never fires",
          g2.is_locked() is False and unfired == [])


def t_refused_rearm_keeps_intent_and_retries():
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
        h = live_session(g, frames=(b"\0\0" * 160,) * 4, mode="toggle")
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
    check("the transition edge fires on_unlock once, and the refused rearm "
          "keeps its intent", fired1 is False and mid)
    check("the refused rearm re-fires on the NEXT locked→unlocked "
          "transition and opens", fired2 is False and opened
          and len(fired) == 2)
    check("a successful rearm clears the intent and opened the session",
          h["sess"]._rearm is False and h["recs"][0].starts == 1)
    check("the refused rearm stayed silent beyond its press lines (three "
          "presses reached the guard: refused, refused, allowed), and the "
          "success is the one rearm event",
          len(h["dbg"].named("press")) == 3
          and sum(1 for e in h["dbg"].locked()
                  if e["action"] == "refuse") == 2
          and [e["action"] for e in h["dbg"].locked()
               if e["action"] == "rearm"] == ["rearm"])


def t_hold_mode_never_rearms():
    """Hold keeps its own recovery (the owner holds the key again): a locked
    press sets no intent, the abort sets no intent, the unlock rearms nothing,
    and the gate's engage seam is a documented no-op there."""
    g = gate(lambda: True)
    g.poll_once()
    pt = Ptt(key="pause", mode="hold")
    pt.engage_session()
    check("hold: engage_session is a no-op", pt._held is False
          and pt._active is False)
    with Seams(app="konsole"):
        h = live_session(g, frames=(b"\0\0" * 160,), mode="hold")
        g._on_unlock = daemon_rearm(h["sess"])
        h["sess"].press()             # a refused press: no intent
        check("hold: a locked press sets no rearm intent",
              h["sess"]._rearm is False)
        set_probe(g, lambda: False)
        g.poll_once()
        time.sleep(0.05)
        check("hold: the unlock rearms nothing", h["recs"] == [])
    g2 = gate(lambda: False)
    g2.poll_once()
    with Seams(app="konsole"):
        h2 = live_session(g2, frames=[b"\0\0" * 160] * 30, mode="hold",
                          on_frame=g2.poll_once)  # the poller's work, per frame
        g2._on_unlock = daemon_rearm(h2["sess"])
        h2["sess"].press()
        set_probe(g2, lambda: True)   # the mid-hold abort
        wait_until(lambda: h2["states"][-1:] == ["idle"], 5.0)
        check("hold: the abort sets no rearm intent", h2["sess"]._rearm is False)
        set_probe(g2, lambda: False)
        g2.poll_once()
        time.sleep(0.05)
        check("hold: the unlock rearms nothing there either",
              len(h2["recs"]) == 1)
        h2["sess"].teardown()  # belt-and-braces: no test strands a session


def t_on_unlock_cannot_kill_the_poller():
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
    check("a raising on_unlock is logged with its exception, not raised",
          len(calls) == 1 and g.is_locked() is False
          and any("RuntimeError" in l for l in glog))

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
    check("a poller whose handler raises on every transition keeps polling",
          polling and alive and len(calls) >= 3)
    check("stop() still joins it, and every raise was logged",
          joined and sum(1 for l in tlog if "RuntimeError" in l) >= 2)


def t_rearm_event_without_a_session_is_orphaned():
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
                             mode="toggle", ptt_engage=lambda: engages.append(1))
            g._on_unlock = daemon_rearm(h["sess"])
            h["sess"]._rearm = True            # the guard had armed it
            h["sess"]._reader = object()       # live, no debug session open
            g._on_unlock()                     # the poll edge's hand-off
            lines = orphan_lines(root)
            check("the sessionless rearm succeeds and engages the gate",
                  engages == [1] and h["sess"]._rearm is False)
            check("the rearm line lands in orphan-events.jsonl, no session "
                  "dir opened", len(lines) == 1
                  and lines[0]["ev"] == "locked"
                  and lines[0]["action"] == "rearm"
                  and lines[0]["route"] == "unlock"
                  and lines[0]["poll"] is False
                  and not any(p.name.startswith("session-")
                              for p in root.iterdir()))
            g._on_unlock()  # a second edge with nothing armed: silent
            check("a rearm with nothing armed writes nothing further",
                  len(orphan_lines(root)) == 1)


# --- runner ----------------------------------------------------------------

for case in (t_poll_locked_hint_parse,
             t_keep_last_and_expiry,
             t_poller_thread_lifecycle,
             t_delivery_allowed_table,
             t_disagree_logs_both_readings,
             t_press_refused_when_locked,
             t_press_allowed_when_unlocked,
             t_midhold_lock_aborts_the_session,
             t_midhold_unknown_does_not_abort,
             t_next_press_after_the_abort_reaches_the_daemon,
             t_rescue_refuses_when_locked,
             t_rescue_pastes_when_unlocked,
             t_deliver_refuses_every_route,
             t_deliver_refuses_typing_into_the_overview,
             t_deliver_disagree_and_unknown,
             t_deliver_allowed_costs_one_focus_query,
             t_unwired_gate_changes_nothing,
             t_press_event_records_the_guard_decision,
             t_orphan_events_persist_without_a_session,
             t_refused_press_without_a_session_is_on_disk,
             t_refused_press_rolls_the_key_gate_back,
             t_voice_detection_field_cycle_through_real_key_callbacks,
             t_abort_survives_a_raising_teardown,
             t_auto_resume_field_cycle,
             t_auto_resume_refused_press_rearms,
             t_user_stop_never_rearms,
             t_kill_switch_teardown_never_rearms,
             t_unlock_edge_only_on_a_confirmed_lock_cycle,
             t_refused_rearm_keeps_intent_and_retries,
             t_hold_mode_never_rearms,
             t_on_unlock_cannot_kill_the_poller,
             t_rearm_event_without_a_session_is_orphaned):
    print(f"--- {case.__name__}")
    case()

stranded = [t.name for t in threading.enumerate()
            if t.name.startswith(("voicectl-live", "voicectl-lockgate"))]
check("no voicectl-live or voicectl-lockgate threads stranded", not stranded)

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  - {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
