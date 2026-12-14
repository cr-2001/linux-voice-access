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

Part 2 — the live match rule and the restricted decode, as units: the six-phrase
map of the tuning sweep's winning config, and an engine double that records
which decode method the gate chose (the grammar must never reach the dictation
path, AC6/AC7). Plus every miss exit — near-miss, '[unk]', empty decode, engine
raise — ending on the dictation engine with the SAME samples (AC8).

Part 3 — real vosk (skips cleanly where the module or model is absent, the
test_live real-stack pattern): every fixture in tests/audio/pagedown* is
decoded through CommandGate exactly as the worker feeds it, under the map the
gate ships with: six phrases, restricted grammar, difflib >= 0.7. expected.json
demands 10/10 quiet gate slices and 14/14 of the noisy set, raw AND after
the cleanup stage runs inside the test (processed audio is never stored),
fire 'page down' and NO other phrase (cross-talk zero), and both dictation
guards to stay off.

Synthetic audio is the test_live convention: sine bursts for "speech",
zeros for silence, 16 kHz s16le, recorder-shaped 5120-byte frames.
"""
from __future__ import annotations

import array
import difflib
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
from voicectl.ptt import DEFAULT_END_SILENCE_S
from voicectl.stt.engines import SAMPLE_RATE, pcm_float, restricted_grammar
from voicectl.vad import SegmentBounds

FAILS: list[str] = []
FIXTURES = Path(__file__).resolve().parent / "audio" / "pagedown"
# The owner-confirmed noisy session, kept as the RAW mic clips only. The
# cleaned variant is derived inside the test by running the production
# cleanup stage over the raw audio (tests/audio/README.md raw-only rule:
# processing is part of what is measured, processed copies are never
# stored - this replaces the former pagedown-noisy-dspfloor set).
NOISY_DIR = FIXTURES.parent / "pagedown-noisy-raw"
PHRASE = "page down"
# The map the winning config was measured with: the sweep's restricted grammar
# is json.dumps(list(phrases) + ["[unk]"]), so this tuple IS the grammar input.
MAP6 = ("page down", "back", "forward", "escape", "home", "end")
RATIO = 0.7  # the gate's fuzzy floor; spelled out in check names below


def ratio(text: str, phrase: str) -> float:
    """The gate's own similarity number, so a check can name the value it
    accepted or rejected instead of just asserting the verdict."""
    return difflib.SequenceMatcher(None, normalize(text), normalize(phrase)).ratio()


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


FRAME_SAMPLES = 2560   # one Recorder.frame at 16 kHz (160 ms)


def frames_up(n: int) -> int:
    """Round a sample count up to whole recorder frames. The fake VAD only
    changes state on frame boundaries, so a slice edge or an end-silence
    threshold that is not one is something the daemon could never produce."""
    return -(-n // FRAME_SAMPLES) * FRAME_SAMPLES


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
    the context window is the daemon's job (LiveSession.GATE_CTX_S), so this
    fake keeps its hands off padding and the slice assertions stay honest.
    flush() pops the open segment into bounds_out and returns it, mirroring
    StreamVad."""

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

    def text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.slices.append(slice)
        if self._raise is not None:
            raise self._raise
        return next(self._texts, "")


class BlockingGate:
    """Gate whose text() parks until released (kill-switch proof)."""

    def __init__(self, entered: threading.Event, release: threading.Event) -> None:
        self._entered, self._release = entered, release

    def text(self, slice: list[float], speech_s: float | None = None) -> str:
        self._entered.set()
        self._release.wait(10)
        return PHRASE


def make_gate_session(frames, gate, texts=(), end_n: int = 4800,
                      gate_match=None, vad=None, engine=None):
    """One LiveSession over fakes with the gate seams wired; returns
    (session, parts). gate_match defaults to exact-command matching, engine to
    StubEngine(texts) — pass an engine of your own to inspect its calls."""
    rec = FakeRec(frames)
    vad = vad if vad is not None else BoundsFakeVad(end_n)
    eng = engine if engine is not None else StubEngine(texts)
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


# 0.8 s of leading silence keeps the segment's left edge past the gate's
# context window (LiveSession.GATE_CTX_S, whatever it is set to); every
# boundary (bursts are whole frames) falls on a 5120-byte cut, so the fake
# VAD's segment is exactly the burst.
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
    """The slice handed to the gate is raw[lo-ctx : hi+ctx] of the CONTINUOUS
    stream, ctx = LiveSession.GATE_CTX_S. Nothing here is pinned to a padding
    number: the window and the audio layout (leading silence and the
    end-silence that pops the segment, both larger than ctx) derive from the
    constant, so neither edge is clamped and the whole window has to arrive
    byte-exact — real leading silence included, no zero padding — out of the
    daemon's capped rolling copy (LiveSession.GATE_RAW_CAP_S)."""
    ctx = round(LiveSession.GATE_CTX_S * SAMPLE_RATE)
    lead, seg = frames_up(ctx) + 4 * FRAME_SAMPLES, 2 * FRAME_SAMPLES
    raw = (silence(lead / SAMPLE_RATE) + burst(seg / SAMPLE_RATE, 300)
           + silence((2 * ctx + seg) / SAMPLE_RATE))
    gate = RecordingGate(["hm"])
    sess, p = make_gate_session(chunked(raw), gate, texts=["par"],
                                end_n=frames_up(ctx))
    sess.press()
    ok = wait_until(lambda: gate.calls == 1)
    base = sess._raw_base     # read before release(): it discards the copy
    sess.release()
    want = pcm_float(raw[(lead - ctx) * 2:(lead + seg + ctx) * 2])
    got = gate.slices[0] if gate.slices else []
    check(f"gate slice == raw[lo-{ctx} : hi+{ctx}] of the continuous stream",
          ok and len(got) == 2 * ctx + seg and got == want)
    before_pop = lead + seg + frames_up(ctx)   # samples fed when the slice was cut
    print(f"    (slice cut after {before_pop} samples of audio; rolling copy "
          f"base then {base}, cap {LiveSession.GATE_RAW_CAP_S} s)")
    check("non-matched gate: parakeet got the bare segment",
          p["eng"].sizes == [seg] and p["pastes"] == ["par "])


def t_flush_tail_gets_a_clamped_slice():
    """The release()-time flush tail is enqueued as (tail, slice) too, with the
    left edge the full ctx and the right edge clamped to what was actually
    recorded — the burst is the end of the stream, so no context audio exists
    past it and none may be invented. Layout derives from GATE_CTX_S."""
    ctx = round(LiveSession.GATE_CTX_S * SAMPLE_RATE)
    lead = frames_up(ctx) + 2 * FRAME_SAMPLES
    raw = silence(lead / SAMPLE_RATE) + burst(2 * FRAME_SAMPLES / SAMPLE_RATE, 300)
    # the burst is the end of the stream: mid-sentence stop, flush pops it
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(raw), gate, texts=["never"], end_n=8000)
    sess.press()
    wait_until(p["rec"].idle)
    time.sleep(0.1)  # let the reader finish the last frame's feed()
    sess.release()
    want = pcm_float(raw[(lead - ctx) * 2:])   # to the stream end: clamped
    got = gate.slices[0] if gate.slices else []
    check("flush tail: clamped context slice, routed on match",
          gate.calls == 1 and len(got) == len(want) and got == want
          and p["pastes"] == [PHRASE] and p["eng"].sizes == [])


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


def t_the_ring_delivers_the_full_gate_window_at_live_defaults():
    """The gate's audio geometry, pinned where it can be seen. The slice is cut
    from the rolling copy (LiveSession.GATE_RAW_CAP_S) at the moment the segment
    pops — which is end_silence_s after its end — so the copy starts at
    hi + end_silence - cap, and a full ±ctx window needs
    cap >= seg + end_silence + ctx. The shipped cap (8.0 s) covers every segment
    up to 6.0 s at the default 1.5 s end silence, so a command gets the SAME
    window the tuning fixtures carry; longer segments are dictation prose, where
    a tail slice is acceptable because match() rejects multi-phrase audio
    anyway. The 2.0 s cap this replaced truncated the left context of EVERY
    command segment: the gate decoded live tails while being tested on full
    windows. Whatever the copy gives must be real, contiguous audio — never
    zero padding, never a skipped decode. This check follows the constants."""
    ctx = round(LiveSession.GATE_CTX_S * SAMPLE_RATE)
    cap = int(LiveSession.GATE_RAW_CAP_S * SAMPLE_RATE)
    end_sil = frames_up(int(DEFAULT_END_SILENCE_S * SAMPLE_RATE))
    lead, seg = frames_up(ctx) + 4 * FRAME_SAMPLES, 10240   # a 0.64 s command
    raw = (silence(lead / SAMPLE_RATE) + burst(seg / SAMPLE_RATE, 300)
           + silence((end_sil + ctx + 4 * FRAME_SAMPLES) / SAMPLE_RATE))
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(raw), gate, texts=["never"],
                                end_n=end_sil)
    sess.press()
    ok = wait_until(lambda: gate.calls == 1)
    sess.release()
    got = gate.slices[0] if gate.slices else []
    ideal = pcm_float(raw[(lead - ctx) * 2:(lead + seg + ctx) * 2])
    check("a command segment gets its full +-ctx window, byte-identical to the "
          "ideal slice (truncation or padding would fail here)",
          ok and gate.calls == 1 and got == ideal)
    check("the geometry budget holds: cap >= seg + end_silence + ctx",
          cap >= seg + end_sil + ctx)
    check("the window still routes the command",
          p["pastes"] == [PHRASE] and p["eng"].sizes == [])
    print(f"    (ideal window {len(ideal)} samples, delivered {len(got)}: "
          f"{len(ideal) - len(got)} lost; budget cap {cap} vs needed "
          f"{seg + end_sil + ctx}, covers segments to "
          f"{(cap - end_sil - ctx) / SAMPLE_RATE:.1f} s)")


# ---------------------------------------------- the live match rule (no audio needed)

def t_match_rule_over_a_six_phrase_map():
    """The gate's judgement, phrase by phrase. Exact equality after normalize()
    and difflib >= 0.7 are one rule — exact is the ratio-1.0 case — the best
    ratio wins, and nothing outside the map can fire. The ratios in the check
    names are the sweep's (gate-tune-2026-11-24.md §Regression risks)."""
    g = CommandGate(object(), MAP6)   # match() decodes nothing: no engine needed
    check("exact equality after normalize fires ('page down' ratio 1.00)",
          g.match("Page Down.") == PHRASE)
    check(f"'page page down' fires at ratio {ratio('page page down', PHRASE):.2f} "
          f">= {RATIO}", g.match("page page down") == PHRASE)
    check(f"'pitch down' stays off at ratio {ratio('pitch down', PHRASE):.2f} "
          f"< {RATIO}", g.match("pitch down") is None)
    check("every map phrase fires itself, not a neighbour (no cross-talk)",
          all(g.match(p) == p for p in MAP6))
    check("no two map phrases are near-strings of each other (all pairs < 0.7)",
          all(ratio(p, q) < RATIO for p in MAP6 for q in MAP6 if p != q))
    check("single-word phrases are STRICT: a near-string does not fire them "
          f"('a scape' at ratio {ratio('a scape', 'escape'):.2f} stays off; "
          "HS-76.18 word-attractor rule) ",
          g.match("a scape") is None and g.match("escape", 0.5) == "escape"
          and g.match("escape", 3.0) is None)
    check("the short phrases keep the floor: 'and' stays off 'end' "
          f"(ratio {ratio('and', 'end'):.2f}) and 'back the' off 'back' "
          f"(ratio {ratio('back the', 'back'):.2f})",
          g.match("and") is None and g.match("back the") is None)
    for miss, why in (("[unk]", "'[unk]' alone"), ("[unk] [unk]", "'[unk]' twice"),
                      ("", "empty decode"), ("  ", "blank decode")):
        check(f"miss guard: {why} never fires", g.match(miss) is None)
    check("the escape token is not speech: '[unk] page down' still fires",
          g.match("[unk] page down") == PHRASE)
    check("a decode of several phrases fires none of them (each ratio stays < 0.7)",
          g.match("back home end") is None)


def t_phrases_come_from_the_map_and_rebuild_on_reload():
    """The matchable set is the map's, and only the map's: normalized,
    de-duplicated, in map order. set_phrases() replaces it wholesale, because
    the restricted grammar is derived from it — a stale list would let a
    retired command fire, and would decode audio for a map that no longer
    exists."""
    g = CommandGate(object(), ["Page Down!", "back", "  back ", "Escape"])
    check("map phrases are normalized and de-duplicated, in map order",
          g.phrases == ("page down", "back", "escape"))
    check("an added phrase starts firing", g.match("back") == "back")
    g.set_phrases(["home"])
    check("a reload retires the old phrases and keeps only the new map",
          g.phrases == ("home",) and g.match("back") is None
          and g.match("home") == "home")
    check("no map: nothing fires, whatever the decode said",
          CommandGate(object()).match(PHRASE) is None
          and CommandGate(object(), ()).phrases == ())
    check("the grammar is exactly the live phrases + the escape token",
          json.loads(restricted_grammar(g.phrases)) == ["home", "[unk]"])


def t_the_grammar_never_reaches_the_dictation_decode():
    """AC7 as a unit: which engine method the gate calls, and with what. A
    grammar on the dictation call would muzzle the paste engine to command
    words only — so that call must never carry one, while the restricted call
    must carry the whole map."""
    class PathSpyEngine:
        """Records both decode paths separately (args, not counts) so a grammar
        leaking into the dictation call is visible."""

        def __init__(self, restricted: bool = True) -> None:
            self.has_restricted_support = restricted
            self.transcribe_calls: list = []
            self.restricted_calls: list = []

        def transcribe(self, source) -> str:
            self.transcribe_calls.append(source)
            return "dictated"

        def decode_restricted(self, source, grammar_phrases) -> str:
            self.restricted_calls.append((source, tuple(grammar_phrases)))
            return "page page down"

    eng = PathSpyEngine()
    g = CommandGate(eng, MAP6)
    check("with a map the gate decodes restricted, with the map as the grammar",
          g.text([0.1, -0.1]) == PHRASE     # near-string -> canonical phrase
          and eng.restricted_calls == [((16000, [0.1, -0.1]), MAP6)])
    check("...and the dictation decode was never called at all",
          eng.transcribe_calls == [])
    no_grammar = PathSpyEngine(restricted=False)
    check("an engine without restricted support degrades to the plain decode",
          CommandGate(no_grammar, MAP6).text([0.1]) == "dictated"
          and no_grammar.restricted_calls == []
          and no_grammar.transcribe_calls == [(16000, [0.1])])
    no_map = PathSpyEngine()
    check("and so does a capable engine with no map to build a grammar from",
          CommandGate(no_map).text([0.1]) == "dictated"
          and no_map.restricted_calls == []
          and no_map.transcribe_calls == [(16000, [0.1])])


# ------------------------------------------- every miss goes to dictation

class DictationSpy:
    """The primary (parakeet) engine stand-in: keeps the EXACT samples of every
    call, so 'the same audio fell through to dictation' is checked on samples,
    not on a call count."""

    def __init__(self, text: str = "dictated") -> None:
        self.text = text
        self.calls: list[list[float]] = []

    def transcribe(self, source) -> str:
        sr, samples = source
        assert sr == SAMPLE_RATE
        self.calls.append(list(samples))
        return self.text


class ScriptedVosk:
    """The gate's engine stand-in: decode_restricted answers from a script (one
    decode per call) or raises, which is what a dying native lib looks like.
    transcribe raising here is deliberate: the gate has a map, so reaching the
    dictation decode is a bug, and AssertionError (unlike RuntimeError) cannot
    be mistaken for the gate's own disable path."""
    has_restricted_support = True

    def __init__(self, decodes=(), raise_with: Exception | None = None) -> None:
        self._decodes = iter(decodes)
        self._raise = raise_with
        self.grammars: list[tuple] = []

    def decode_restricted(self, source, grammar_phrases) -> str:
        self.grammars.append(tuple(grammar_phrases))
        if self._raise is not None:
            raise self._raise
        return next(self._decodes, "[unk]")

    def transcribe(self, source) -> str:
        raise AssertionError("the gate must not use the dictation decode")


def t_every_miss_exit_falls_through_to_dictation():
    """AC8 through the real CommandGate in the real worker seam: whatever the
    restricted decode answered — a near-miss below the floor, the escape token,
    nothing at all — or whether it raised, the segment still reaches the
    dictation engine with the SAME samples, and the gate's words are never
    pasted. The last case is the control: a hit routes, and dictation is skipped."""
    segment = pcm_float(burst(0.64, 300))   # the burst SPEECH_THEN_SILENCE pops
    cases = [("near-miss below the fuzzy floor", "[unk] pitch down"),
             ("'[unk]' only", "[unk] [unk]"),
             ("empty decode", "")]
    for name, decode in cases:
        spy = DictationSpy()
        gate = CommandGate(ScriptedVosk([decode]), MAP6)
        sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, engine=spy,
                                    gate_match=lambda t: normalize(t) in MAP6)
        sess.press()
        ok = wait_until(lambda: bool(spy.calls))
        sess.release()
        check(f"miss exit {name}: dictation got the same samples, gate text never pasted",
              ok and spy.calls == [segment] and p["pastes"] == ["dictated "]
              and not any(decode in t for t in p["pastes"] + p["emitted"] if decode))
    for exc in (RuntimeError("vosk: model died"), ValueError("bad grammar json")):
        spy = DictationSpy()
        gate = CommandGate(ScriptedVosk(raise_with=exc), MAP6)
        sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, engine=spy,
                                    gate_match=lambda t: normalize(t) in MAP6)
        sess.press()
        ok = wait_until(lambda: bool(spy.calls))
        sess.release()
        check(f"miss exit gate {exc.__class__.__name__}: dictation got the same "
              "samples once, gate disabled visibly",
              ok and spy.calls == [segment] and p["pastes"] == ["dictated "]
              and sum("command gate disabled" in s for s in p["logs"]) == 1)
    vosk = ScriptedVosk(["page page down"])
    spy = DictationSpy()
    gate = CommandGate(vosk, MAP6)
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, engine=spy,
                                gate_match=lambda t: normalize(t) in MAP6)
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    check("control: a near-string routes the MAP PHRASE (never the decode), the "
          "map reached the grammar, and dictation never saw the segment",
          ok and p["pastes"] == [PHRASE] and spy.calls == []
          and vosk.grammars == [MAP6])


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


def wav_samples(path: Path) -> list[float]:
    """A fixture wav as gate input: 16 kHz mono s16le floats, format asserted —
    a wrong sample rate decoded silently is the classic gate/dictation bug."""
    import wave
    with wave.open(str(path), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) \
            == (SAMPLE_RATE, 1, 2), f"{path.name} must be 16 kHz mono s16le"
        return pcm_float(fh.readframes(fh.getnframes()))


def cleaned_samples(path: Path) -> list[float]:
    """The raw clip through the production cleanup stage (noise reduction +
    level), then gate-shaped floats: what the stored dspfloor fixture set
    froze, now derived on every run so the cleanup stage itself is tested."""
    import numpy as np
    import wave
    from voicectl.denoise import FRAME, DenoiseStage
    with wave.open(str(path), "rb") as fh:
        assert (fh.getframerate(), fh.getnchannels(), fh.getsampwidth()) \
            == (SAMPLE_RATE, 1, 2), f"{path.name} must be 16 kHz mono s16le"
        raw = np.frombuffer(fh.readframes(fh.getnframes()), dtype=np.int16)
    stage = DenoiseStage()
    n = -(-len(raw) // FRAME)
    pad = np.zeros(n * FRAME - len(raw), dtype=np.int16)
    pcm = np.concatenate([raw, pad])
    out = np.concatenate([stage.feed(pcm[i * FRAME:(i + 1) * FRAME])
                          for i in range(n)])
    return pcm_float(out[:len(raw)].astype("<i2").tobytes())


def gate_fires(gate: CommandGate, samples: list[float]) -> str | None:
    """The routing decision the worker acts on: CommandGate.text() returns THE
    MAP PHRASE when the decode means one and the raw decode otherwise, so
    "is it a phrase" is exactly "did the gate fire", and the value it returns
    is what the caller would paste."""
    out = gate.text(samples)
    return out if out in gate.phrases else None


def t_real_vosk_gate_fixtures(eng):
    """The measured promise, end to end through the real gate boundary: every
    gate_g*.wav context slice fires the command (vosk+context hits what
    parakeet misheard in the owner session) and neither dictation guard does —
    under the LIVE config: the six-phrase map, its restricted grammar,
    difflib >= 0.7 (the sweep's quiet-set bar: 10/10 + 0/2 guards)."""
    if eng is None:
        return
    if not FIXTURES.is_dir():
        print(f"SKIP vosk gate regression: {FIXTURES} missing — run "
              "tests/audio/make_fixtures.py")
        return
    expected = json.loads((FIXTURES / "expected.json").read_text())
    wavs = sorted(FIXTURES.glob("*.wav"))
    check("fixtures complete: 12 wavs, expected.json agrees",
          len(wavs) == 12 and sorted(w.name for w in wavs)
          == sorted(expected))
    gate = CommandGate(eng, MAP6)
    hits = misses_ok = 0
    for name in sorted(expected):
        want = PHRASE if expected[name]["expect"] == PHRASE else None
        fired = gate_fires(gate, wav_samples(FIXTURES / name))
        if want:
            hits += fired == want
        else:
            misses_ok += fired is None
        check(f"{name}: gate {'fires ' + fired if fired else 'stays off'} as expected",
              fired == want)
    check("vosk gate hits 10/10 command fixtures", hits == 10)
    check("vosk gate fires on 0/2 dictation guards", misses_ok == 2)


def t_real_vosk_six_phrase_map_noisy(eng):
    """AC6 — the reason the config changed: the owner-confirmed noisy
    'page down' set fires 14/14 under the SIX-phrase restricted grammar, and no
    fixture ever routes a DIFFERENT phrase ('back', 'escape', 'forward', 'home'
    and 'end' share the grammar and the same 0.7 floor, so cross-talk is the
    risk this set actually tests).

    Cross-talk is only checkable in this direction: the fixtures are 'page down'
    audio, and the other five phrases have no audio in this repo — their
    own-phrase coverage comes from the HS-76.12-15 live loops."""
    if eng is None:
        return
    gate = CommandGate(eng, MAP6)
    for label, prep in (("raw", wav_samples), ("cleaned", cleaned_samples)):
        d = NOISY_DIR
        if not d.is_dir():
            print(f"SKIP noisy fixtures ({label}): {d} missing — run "
                  "tests/audio/make_fixtures.py")
            continue
        expected = json.loads((d / "expected.json").read_text())
        wavs = sorted(d.glob("*.wav"))
        check(f"{label} fixtures complete: {len(expected)} wavs, expected.json agrees",
              len(wavs) == len(expected) == 14
              and sorted(w.name for w in wavs) == sorted(expected))
        fired = {name: gate_fires(gate, prep(d / name))
                 for name in sorted(expected)}
        hits = [n for n, f in fired.items() if f == PHRASE]
        cross = [f"{n}->{f}" for n, f in fired.items() if f not in (None, PHRASE)]
        misses = [n for n, f in fired.items() if f is None]
        print(f"COUNT {label}: {len(hits)}/{len(expected)} fire '{PHRASE}'"
              f" | cross-talk: {', '.join(cross) or 'none'}"
              f" | misses: {', '.join(misses) or 'none'}")
        check(f"{label}: all {len(expected)} noisy page-down fixtures fire '{PHRASE}'",
              len(hits) == len(expected))
        check(f"{label}: zero cross-talk to the other five phrases", not cross)


def t_real_vosk_dictation_decode_stays_grammar_free(eng):
    """AC7 on the real adapter: the two decodes are separate calls on separate
    recognizer objects, and only the restricted one hands the recognizer a
    grammar. A guard clip is the proof against a leak: dictation still writes
    the sentence, the map grammar reduces the very same samples to '[unk]'."""
    if eng is None:
        return
    from voicectl.stt.engines import ENGINES
    check("vosk has the restricted decode, the dictation engines do not",
          ENGINES["vosk"].has_restricted_support
          and not ENGINES["parakeet"].has_restricted_support
          and not ENGINES["whisper"].has_restricted_support)
    check("the grammar json is the map's phrases + the escape token",
          json.loads(restricted_grammar(MAP6)) == list(MAP6) + ["[unk]"])
    if not (FIXTURES / "guard_u02.wav").is_file():
        print("SKIP grammar-leak check: guard_u02.wav missing")
        return
    guard = wav_samples(FIXTURES / "guard_u02.wav")
    real_k = eng._K            # captured now: the spy must call the real class
    built: list[tuple[tuple, object]] = []

    def spy(*args):          # stands in for vosk.KaldiRecognizer, recording args
        rec = real_k(*args)
        built.append((args, rec))
        return rec

    eng._K = spy
    eng._recs.clear()   # earlier fixture loops cached recognizers on this
                        # resident engine; this test measures builds, so it
                        # starts from a cold cache
    try:   # dictation, restricted, dictation again — the gate's exact call order
        spoken = eng.transcribe((SAMPLE_RATE, guard))
        forced = eng.decode_restricted((SAMPLE_RATE, guard), MAP6)
        again = eng.transcribe((SAMPLE_RATE, guard))
        other = eng.decode_restricted((SAMPLE_RATE, guard), MAP6[:2])
    finally:
        eng._K = real_k
    check("dictation and each distinct grammar get their own recognizer, and "
          "the repeat dictation reused its build (3 builds for 4 decodes)",
          len(built) == 3 and len({id(r) for _, r in built}) == 3)
    check("a CHANGED grammar compiles a fresh recognizer (no stale map)",
          json.loads(built[2][0][2]) == list(MAP6[:2]) + ["[unk]"]
          and normalize(other) in ("", "unk"))
    check("only the restricted decode passed a grammar to the recognizer",
          len(built[0][0]) == 2
          and len(built[1][0]) == 3
          and json.loads(built[1][0][2]) == list(MAP6) + ["[unk]"])
    check(f"dictation is unmuzzled: the guard still dictates "
          f"({len(spoken.split())} words, stable across calls) while the map "
          f"grammar collapses the same audio to '{forced}'",
          bool(again) and again == spoken and len(spoken.split()) >= 5
          and normalize(forced) in ("", "unk"))
    # Guard review for the fallback path (the sweep's second question: "did a
    # forced phrase leak", here "would the guards' own WORDS have leaked if the
    # grammar had silently been absent"). If this fails, a dictation sentence is
    # a near-string of a map phrase — a finding, not a threshold to relax.
    matcher = CommandGate(object(), MAP6)
    sentences = [eng.transcribe((SAMPLE_RATE, wav_samples(FIXTURES / g)))
                 for g in ("guard_u01.wav", "guard_u02.wav")]
    check("both guards' full dictation is no near-string of any phrase even "
          "without the grammar",
          all(len(s.split()) >= 5 and matcher.match(s) is None for s in sentences))


VOSK = vosk_engine()

for case in (t_match_routes_gate_text,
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
             t_commandgate_unit,
             t_the_ring_delivers_the_full_gate_window_at_live_defaults,
             t_match_rule_over_a_six_phrase_map,
             t_phrases_come_from_the_map_and_rebuild_on_reload,
             t_the_grammar_never_reaches_the_dictation_decode,
             t_every_miss_exit_falls_through_to_dictation):
    print(f"--- {case.__name__}")
    case()
for case in (t_real_vosk_gate_fixtures,
             t_real_vosk_six_phrase_map_noisy,
             t_real_vosk_dictation_decode_stays_grammar_free):
    print(f"--- {case.__name__}")
    case(VOSK)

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
