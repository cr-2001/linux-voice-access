#!/usr/bin/env python
"""tests/test_gate.py — the vosk command gate (commandgate.py + the
LiveSession gate seams), synthetic semantics plus a real-vosk regression.

Run:  <venv>/bin/python tests/test_gate.py   (plain script, no framework,
matching test_live.py — works on a vosk-less venv too, the real section
prints SKIP)

Part 1 — fake-gate plumbing (always runs): the worker semantics proven with
injected fakes only. A gate text the predicate matched routes to paste and
skips the primary engine; a non-match routes the primary engine's text and
the gate's text NEVER appears in any paste (the invariant: vosk's text may
only decide routing, never be dictated); an engine raise costs exactly one
"command gate disabled" log line, disables the gate for the rest of the
session, and parakeet keeps transcribing; an empty primary transcript logs
the count-only "heard nothing" line; a VAD without bounds_out means the
gate is never called; gate=None leaves the old flow byte-identical (no
raw copy, same pastes/engine calls/logs).

Part 2 — real vosk (skips cleanly where the module or model is absent, the
test_live real-stack pattern): every fixture in tests/fixtures/pagedown
(bench/make_gate_fixtures.py) is decoded through CommandGate exactly as the
worker feeds it; expected.json demands 10/10 gate slices normalize to
"page down" and both dictation guards to NOT match the command.

Synthetic audio is the test_live convention: sine bursts for "speech",
zeros for silence, 16 kHz s16le, recorder-shaped 5120-byte frames.
"""
from __future__ import annotations

import array
import json
import math
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl.commandgate import CommandGate
from voicectl.daemon import LiveSession
from voicectl.grammar import normalize
from voicectl.stt.engines import SAMPLE_RATE, pcm_float
from voicectl.vad import SegmentBounds

FAILS: list[str] = []
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pagedown"
PHRASE = "page down"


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


# ----------------------------------------------------------- synthetic audio

def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    """Sine 'speech': loud enough for the fake VAD's amplitude rule."""
    n = int(dur_s * SAMPLE_RATE)
    return array.array("h", (int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
                             for i in range(n))).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


def chunked(data: bytes, n: int = 5120) -> list[bytes]:
    """Recorder.frame()-shaped frames (160 ms = 5120 B s16le)."""
    return [data[i:i + n] for i in range(0, len(data), n)]


def loud(frame: bytes) -> bool:
    return bool(frame) and max(abs(x) for x in array.array("h", frame)) > 2000


# ------------------------------------------------------------------- fakes

class FakeRec:
    """Stands in for Recorder.stream(): frame() pops queued frames; while the
    session is open an empty queue yields b"", after stop() None."""

    def __init__(self, frames=()) -> None:
        self._q = list(frames)
        self.stopped = False

    def start(self) -> None:
        pass

    def frame(self) -> bytes | None:
        if self._q:
            return self._q.pop(0)
        return None if self.stopped else b""

    def stop(self) -> None:
        self.stopped = True

    def idle(self) -> bool:
        return not self._q


class FakeVad:
    """StreamVad WITHOUT bounds_out (test_live's fake): segments still pop,
    but the daemon cannot slice a context — the gate must stay unused."""

    def __init__(self, end_n: int) -> None:
        self.end_n = end_n
        self._open = False
        self._cur = bytearray()
        self._sil = 0

    def reset(self) -> None:
        self._open, self._cur, self._sil = False, bytearray(), 0

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        if loud(frame):
            if not self._open:
                self._open, self._cur = True, bytearray()
            self._cur.extend(frame)
            self._sil = 0
            return []
        if not self._open:
            return []
        self._sil += len(frame) // 2
        if self._sil >= self.end_n:
            self._open = False
            return [pcm_float(bytes(self._cur))]
        return []

    def flush(self) -> list[float]:
        if self._open:
            self._open = False
            return pcm_float(bytes(self._cur))
        return []

    def close(self) -> None:
        pass


class BoundsFakeVad:
    """FakeVad + bounds_out, so the gate seam is exercisable without sherpa.
    The popped segment's floats are EXACTLY the raw stream samples
    [start, end), reported as SegmentBounds(start, end, start, end) — pad 0:
    the ±0.35 s context window is the daemon's job, so this fake keeps its
    hands off padding and the slice assertions stay honest. flush() pops the
    open segment into bounds_out and returns it, mirroring StreamVad."""

    def __init__(self, end_n: int) -> None:
        self.end_n = end_n
        self._open = False
        self._cur = bytearray()
        self._sil = 0
        self._start = 0
        self._end = 0
        self.pos = 0
        self.bounds_out: list[SegmentBounds] = []

    def reset(self) -> None:
        self._open, self._cur, self._sil = False, bytearray(), 0
        self.pos = 0
        self.bounds_out = []

    def feed(self, frame: bytes) -> list[list[float]]:
        self.bounds_out = []
        if not frame:
            return []
        n = len(frame) // 2
        out: list[list[float]] = []
        if loud(frame):
            if not self._open:
                self._open, self._cur = True, bytearray()
                self._start = self.pos
            self._cur.extend(frame)
            self._end = self.pos + n
            self._sil = 0
        elif self._open:
            self._sil += n
            if self._sil >= self.end_n:
                self._open = False
                out.append(pcm_float(bytes(self._cur)))
                self.bounds_out.append(SegmentBounds(self._start, self._end,
                                                     self._start, self._end))
        self.pos += n
        return out

    def flush(self) -> list[float]:
        self.bounds_out = []
        if self._open:
            self._open = False
            self.bounds_out.append(SegmentBounds(self._start, self._end,
                                                 self._start, self._end))
            return pcm_float(bytes(self._cur))
        return []

    def close(self) -> None:
        pass


class StubEngine:
    """The primary engine (parakeet's stand-in): transcribe -> the next
    scripted text; sizes records sample counts only, never bytes."""

    def __init__(self, texts) -> None:
        self._texts = iter(texts)
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        sr, samples = source
        assert sr == SAMPLE_RATE
        self.sizes.append(len(samples))
        return next(self._texts, "")


class RecordingGate:
    """CommandGate's stand-in: records the slices it was handed and answers
    from a scripted list; raise_with makes it fail like a dying native lib."""

    def __init__(self, texts=(), raise_with: Exception | None = None) -> None:
        self._texts = iter(texts)
        self._raise = raise_with
        self.slices: list[list[float]] = []

    @property
    def calls(self) -> int:
        return len(self.slices)

    def text(self, slice: list[float]) -> str:
        self.slices.append(slice)
        if self._raise is not None:
            raise self._raise
        return next(self._texts, "")


class BlockingGate:
    """Gate whose text() parks until released (kill-switch proof)."""

    def __init__(self, entered: threading.Event, release: threading.Event) -> None:
        self._entered, self._release = entered, release

    def text(self, slice: list[float]) -> str:
        self._entered.set()
        self._release.wait(10)
        return PHRASE


def make_gate_session(frames, gate, texts=(), end_n: int = 4800,
                      gate_match=None, vad=None):
    """One LiveSession over fakes with the gate seams wired; returns
    (session, parts). gate_match defaults to exact-command matching."""
    rec = FakeRec(frames)
    vad = vad if vad is not None else BoundsFakeVad(end_n)
    eng = StubEngine(texts)
    states, pastes, emitted, logs = [], [], [], []
    sess = LiveSession(set_state=states.append, engine=eng,
                       paste=pastes.append, emit=emitted.append,
                       end_silence_s=end_n / SAMPLE_RATE,
                       gate=gate,
                       gate_match=gate_match if gate_match is not None
                       else (lambda t: normalize(t) == PHRASE),
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=logs.append)
    return sess, {"rec": rec, "vad": vad, "eng": eng, "states": states,
                  "pastes": pastes, "emitted": emitted, "logs": logs}


# 0.8 s of leading silence keeps the segment's left edge past the 0.35 s
# context window; every boundary (bursts are whole frames) falls on a
# 5120-byte cut, so the fake VAD's segment is exactly the burst.
SPEECH_THEN_SILENCE = chunked(silence(0.8) + burst(0.64, 300) + silence(0.4))


# ------------------------------------------------- routing semantics

def t_match_routes_gate_text():
    """A matched gate text pastes AS IS (the router fires the command on it)
    and the primary engine never sees that segment."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["never"])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    check("gate match pastes the command text",
          ok and p["pastes"] == [PHRASE])
    check("gate match skips the primary engine", p["eng"].sizes == [])
    check("gate got exactly one slice", gate.calls == 1)
    check("routing logs nothing", not p["logs"] and not p["emitted"])


def t_non_match_runs_parakeet_and_never_pastes_gate_text():
    """The privacy/routing invariant: on a non-match the gate's words are
    dropped — the paste is the primary engine's text and the gate's text
    appears in NO paste, ever."""
    gate = RecordingGate(["page there"])  # the g26 mishear: close, but a miss
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["Page tab."])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    check("non-match routes the primary engine's text",
          ok and p["pastes"] == ["Page tab. "])
    check("the gate's text is never pasted on a non-match",
          not any("page there" in t for t in p["pastes"] + p["emitted"]))
    check("non-match still ran the primary engine once", p["eng"].sizes == [10240])


def t_engine_raise_disables_gate_once_and_continues():
    """RuntimeError/ValueError from the gate engine: ONE 'command gate
    disabled' line, gate stays off for the rest of the session, every
    segment still transcribes and pastes on the primary engine."""
    for exc in (RuntimeError("vosk: model died"), ValueError("bad state")):
        gate = RecordingGate(raise_with=exc)
        frames = (SPEECH_THEN_SILENCE
                  + chunked(silence(0.8) + burst(0.4, 500) + silence(0.4)))
        sess, p = make_gate_session(frames, gate, texts=["a", "b"])
        sess.press()
        ok = wait_until(lambda: len(p["pastes"]) == 2)
        sess.release()
        disabled = [s for s in p["logs"] if "command gate disabled" in s]
        check(f"gate {exc.__class__.__name__}: one disable log line, gate off, "
              f"parakeet continues",
              ok and len(disabled) == 1 and gate.calls == 1
              and p["pastes"] == ["a ", "b "])


def t_no_bounds_gate_never_called():
    """A VAD without bounds_out gives the worker (seg, None): no slice, no
    gate call — existing no-bounds fakes/venvs are untouched even with a
    gate that WOULD have matched."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["x"],
                                vad=FakeVad(4800))
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    check("no bounds: gate never called, primary engine pastes",
          ok and gate.calls == 0 and p["pastes"] == ["x "])


def t_slice_none_before_session_start():
    """A segment whose context would precede sample 0 (speech on the very
    first frame): no slice — zero padding is measured worse than nothing —
    so the gate is skipped and parakeet runs."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(burst(0.4, 300) + silence(0.4)), gate,
                                texts=["x"])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    check("left edge before the session start: no slice, gate skipped",
          ok and gate.calls == 0 and p["pastes"] == ["x "])


def t_context_slice_is_the_continuous_window():
    """The slice handed to the gate is raw[b.lo-0.35s : b.hi+0.35s] of the
    CONTINUOUS stream — and the rolling buffer outlives its 2.0 s cap here
    (3.6 s of audio before the pop), so the slice is still the exact byte
    window, real leading silence included."""
    raw = silence(1.6) + burst(0.8, 300) + silence(1.6)
    gate = RecordingGate(["hm"])
    sess, p = make_gate_session(chunked(raw), gate, texts=["par"], end_n=5600)
    sess.press()
    ok = wait_until(lambda: gate.calls == 1)
    sess.release()
    start, end = 25600, 38400  # the burst's global span (frame-aligned)
    want = pcm_float(raw[(start - 5600) * 2:(end + 5600) * 2])
    got = gate.slices[0] if gate.slices else []
    check("gate slice == raw[lo-0.35s : hi+0.35s] of the continuous stream",
          ok and len(got) == 24000 and got == want)
    check("non-matched gate: parakeet got the bare segment",
          p["eng"].sizes == [12800] and p["pastes"] == ["par "])


def t_flush_tail_gets_a_clamped_slice():
    """The release()-time flush tail is enqueued as (tail, slice) too, with
    the right edge clamped to what was actually recorded (no context audio
    past the stream end)."""
    raw = silence(1.28) + burst(0.64, 300)  # mid-sentence stop: flush pops it
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(raw), gate, texts=["never"], end_n=8000)
    sess.press()
    wait_until(p["rec"].idle)
    time.sleep(0.1)  # let the reader finish the last frame's feed()
    sess.release()
    want = pcm_float(raw[(20480 - 5600) * 2:30720 * 2])
    got = gate.slices[0] if gate.slices else []
    check("flush tail: clamped context slice, routed on match",
          gate.calls == 1 and got == want and p["pastes"] == [PHRASE]
          and p["eng"].sizes == [])


def t_empty_transcript_is_visible():
    """Parakeet hearing nothing in a segment logs the count-only line
    (samples + ms), with and without a wired gate that did not route."""
    pat = re.compile(r"live segment: engine heard nothing \((\d+) samples, (\d+) ms\)")
    gate = RecordingGate(["hm"])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=[""])
    sess.press()
    ok = wait_until(lambda: bool(p["logs"]))
    sess.release()
    m = next((pat.search(s) for s in p["logs"]), None)
    check("empty engine result logs counts+ms once",
          ok and m is not None and sum("heard nothing" in s for s in p["logs"]) == 1
          and int(m.group(1)) == 10240 and int(m.group(2)) >= 0)
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, None, texts=[""])
    sess.press()
    ok = wait_until(lambda: bool(p["logs"]))
    sess.release()
    check("and the same visibility with the gate unwired",
          ok and any("heard nothing (10240 samples" in s for s in p["logs"]))


def t_failed_transcribe_does_not_log_heard_nothing():
    """A raising engine already logs 'live transcribe failed'; it must not
    ALSO claim the engine heard nothing."""
    class BoomEngine:
        def transcribe(self, source):
            raise RuntimeError("boom")
    rec, vad = FakeRec(SPEECH_THEN_SILENCE), BoundsFakeVad(4800)
    logs: list[str] = []
    sess = LiveSession(set_state=lambda s: None, engine=BoomEngine(),
                       paste=lambda t: None, emit=lambda t: None,
                       end_silence_s=0.3, gate=RecordingGate(["hm"]),
                       gate_match=lambda t: normalize(t) == PHRASE,
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=logs.append)
    sess.press()
    ok = wait_until(lambda: bool(logs))
    sess.release()
    check("engine raise: transcribe-failed line only",
          ok and any("live transcribe failed" in s for s in logs)
          and not any("heard nothing" in s for s in logs))


def t_gate_kwargs_none_is_the_old_flow():
    """gate=None + gate_match=None (every existing test + the no-map daemon):
    same pastes, same engine calls, same logs, and not one sample of raw
    audio copied into the session."""
    frames = (chunked(burst(0.64, 300) + silence(0.35))
              + chunked(burst(0.64, 500) + silence(0.35)))
    sess, p = make_gate_session(frames, None, texts=["one", "two"], end_n=5600)
    sess.press()
    ok = wait_until(lambda: len(p["pastes"]) == 2)
    sess.release()
    check("gate=None: old flow intact",
          ok and p["pastes"] == ["one ", "two "]
          and p["eng"].sizes == [10240, 10240] and not p["logs"])
    check("gate=None: no raw audio copy kept", sess._raw_buf == bytearray())


def t_kill_drops_a_routed_gate_paste():
    """Kill switch mid-gate-call: even the finished command text is dropped."""
    entered, release = threading.Event(), threading.Event()
    gate = BlockingGate(entered, release)
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["x"])
    sess.press()
    reached = wait_until(entered.is_set)
    sess.teardown()
    release.set()  # let the parked gate return — nothing may paste now
    gone = wait_until(lambda: not [t for t in threading.enumerate()
                                   if t.name.startswith("voicectl-live")], 3.0)
    check("kill during the gate call: no paste after the kill",
          reached and gone and not p["pastes"])


# ------------------------------------------------ CommandGate itself

def t_commandgate_unit():
    """text() feeds the injected engine (16 kHz, float list) and returns its
    transcript; a mis-wired gate raises lazily — at first use, through the
    worker's disable path, never at construction."""
    class EchoEngine:
        def __init__(self):
            self.sources = []

        def transcribe(self, source):
            self.sources.append(source)
            return "page down"
    eng = EchoEngine()
    g = CommandGate(eng)
    check("text() transcribes (16000, samples) through the injected engine",
          g.text([0.25, -0.5]) == "page down"
          and eng.sources == [(16000, [0.25, -0.5])])
    lazy_ok = True
    for broken in (None, object()):
        gate = CommandGate(broken)  # construction must NOT raise
        try:
            gate.text([0.0])
            lazy_ok = False
        except RuntimeError:
            pass
    check("missing engine: constructible, raises RuntimeError at first text()",
          lazy_ok)


# ------------------------------------- real vosk regression (skips cleanly)

def vosk_engine():
    """The resident vosk engine, or None with the SKIP reason printed — the
    test_live real-stack pattern."""
    try:
        from voicectl.stt.engines import ENGINES, get_engine
    except ImportError as e:
        print(f"SKIP vosk gate regression: engines not importable ({e})")
        return None
    why = ENGINES["vosk"].missing_reason()
    if why is not None:
        print(f"SKIP vosk gate regression: {why}")
        return None
    try:
        return get_engine("vosk")  # loaded once for the whole section
    except Exception as e:
        print(f"SKIP vosk gate regression: vosk load failed ({e})")
        return None


def t_real_vosk_gate_fixtures(eng):
    """The measured promise, end to end through the real gate boundary:
    every gate_g*.wav context slice normalizes to the command (vosk+context
    hits what parakeet misheard in the owner session), and neither dictation
    guard fires — the gate's text, normalized, must match the map ONLY on
    the command fixtures."""
    if eng is None:
        return
    if not FIXTURES.is_dir():
        print(f"SKIP vosk gate regression: {FIXTURES} missing — run "
              "bench/make_gate_fixtures.py")
        return
    import wave
    expected = json.loads((FIXTURES / "expected.json").read_text())
    wavs = sorted(FIXTURES.glob("*.wav"))
    check("fixtures complete: 12 wavs, expected.json agrees",
          len(wavs) == 12 and sorted(w.name for w in wavs)
          == sorted(expected))
    gate = CommandGate(eng)
    hits = misses_ok = 0
    for name in sorted(expected):
        exp = expected[name]["expect"]
        with wave.open(str(FIXTURES / name), "rb") as fh:
            assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) \
                == (SAMPLE_RATE, 1, 2), f"{name} must be 16 kHz mono s16le"
            body = fh.readframes(fh.getnframes())
        norm = normalize(gate.text(pcm_float(body)))
        fired = norm == normalize(PHRASE)
        if exp == "page down":
            hits += fired
        else:
            misses_ok += not fired
        check(f"{name}: gate {'fires' if fired else 'stays off'} as expected",
              fired == (exp == "page down"))
    check("vosk gate hits 10/10 command fixtures", hits == 10)
    check("vosk gate fires on 0/2 dictation guards", misses_ok == 2)


VOSK = vosk_engine()

for test in (t_match_routes_gate_text,
             t_non_match_runs_parakeet_and_never_pastes_gate_text,
             t_engine_raise_disables_gate_once_and_continues,
             t_no_bounds_gate_never_called,
             t_slice_none_before_session_start,
             t_context_slice_is_the_continuous_window,
             t_flush_tail_gets_a_clamped_slice,
             t_empty_transcript_is_visible,
             t_failed_transcribe_does_not_log_heard_nothing,
             t_gate_kwargs_none_is_the_old_flow,
             t_kill_drops_a_routed_gate_paste,
             t_commandgate_unit):
    print(f"--- {test.__name__}")
    test()
print("--- t_real_vosk_gate_fixtures")
t_real_vosk_gate_fixtures(VOSK)

live_threads = [t.name for t in threading.enumerate()
                if t.name.startswith("voicectl-live")]
check("no voicectl-live threads stranded", not live_threads)

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  - {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
