#!/usr/bin/env python
"""The command gate: worker routing, the match rule, real vosk regression.

Run: python tests/test_gate.py (fake sections always run; the real-vosk
section fails without the module or model).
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
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access.commandgate import CommandGate
from linux_voice_access.session import LiveSession
from linux_voice_access.grammar import normalize
from linux_voice_access.config import DEFAULT_END_SILENCE_LONG_S
from linux_voice_access.stt.engines import (
    SAMPLE_RATE,
    decode_pcm_int16_to_float,
    restricted_grammar_json,
)
from linux_voice_access.vad import SegmentBounds

from _support import FakeRec, FakeVad, loud, wait_until

FIXTURES = Path(__file__).resolve().parent / "audio" / "pagedown"
TAKES = FIXTURES.parent / "recordings" / "takes"
PHRASE = "page down"
# The map the winning config was measured with: the sweep's restricted grammar
# is json.dumps(list(phrases) + ["[unk]"]), so this tuple IS the grammar input.
MAP6 = ("page down", "back", "forward", "escape", "home", "end")
RATIO = 0.7  # the gate's fuzzy floor; spelled out in check names below


def ratio(text: str, phrase: str) -> float:
    """The gate's own similarity number, so a check can name the value it
    accepted or rejected instead of just asserting the verdict."""
    return difflib.SequenceMatcher(None, normalize(text), normalize(phrase)).ratio()


# ----------------------------------------------------------- synthetic audio


def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    """Sine 'speech': loud enough for the fake VAD's amplitude rule."""
    n = int(dur_s * SAMPLE_RATE)
    return array.array(
        "h", (int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n))
    ).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


def chunked(data: bytes, n: int = 5120) -> list[bytes]:
    """Recorder.next_frame()-shaped frames (160 ms = 5120 B s16le)."""
    return [data[i : i + n] for i in range(0, len(data), n)]


FRAME_SAMPLES = 2560  # one Recorder.frame at 16 kHz (160 ms)


def frames_up(n: int) -> int:
    """Round a sample count up to whole recorder frames. The fake VAD only
    changes state on frame boundaries, so a slice edge or an end-silence
    threshold that is not one is something the daemon could never produce."""
    return -(-n // FRAME_SAMPLES) * FRAME_SAMPLES


# ------------------------------------------------------------------- fakes


class BoundsFakeVad(FakeVad):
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
                out.append(decode_pcm_int16_to_float(bytes(self._cur)))
                self.bounds_out.append(
                    SegmentBounds(self._start, self._end, self._start, self._end)
                )
        self.pos += n
        return out

    def flush(self) -> list[float]:
        self.bounds_out = []
        if self._open:
            self._open = False
            self.bounds_out.append(SegmentBounds(self._start, self._end, self._start, self._end))
            return decode_pcm_int16_to_float(bytes(self._cur))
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

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.slices.append(slice)
        if self._raise is not None:
            raise self._raise
        return next(self._texts, "")


class BlockingGate:
    """Gate whose text() parks until released (kill-switch proof)."""

    def __init__(self, entered: threading.Event, release: threading.Event) -> None:
        self._entered, self._release = entered, release

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self._entered.set()
        self._release.wait(10)
        return PHRASE


def make_gate_session(
    frames, gate, texts=(), end_n: int = 4800, gate_match=None, vad=None, engine=None
):
    """One LiveSession over fakes with the gate seams wired; returns
    (session, parts). gate_match defaults to exact-command matching, engine to
    StubEngine(texts) — pass an engine of your own to inspect its calls."""
    rec = FakeRec(frames)
    vad = vad if vad is not None else BoundsFakeVad(end_n)
    eng = engine if engine is not None else StubEngine(texts)
    pastes, emitted, logs = [], [], []
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=emitted.append,
        gate=gate,
        gate_match=gate_match if gate_match is not None else (lambda t: normalize(t) == PHRASE),
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    return sess, {
        "rec": rec,
        "vad": vad,
        "eng": eng,
        "pastes": pastes,
        "emitted": emitted,
        "logs": logs,
    }


# 0.8 s of leading silence keeps the segment's left edge past the gate's
# context window (LiveSession.GATE_CTX_S, whatever it is set to); every
# boundary (bursts are whole frames) falls on a 5120-byte cut, so the fake
# VAD's segment is exactly the burst.
SPEECH_THEN_SILENCE = chunked(silence(0.8) + burst(0.64, 300) + silence(0.4))

# ------------------------------------------------- routing semantics


def test_a_matched_gate_transcript_pastes_the_map_phrase_and_skips_the_primary_engine():
    """A matched gate text pastes AS IS (the router fires the command on it)
    and the primary engine never sees that segment."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["never"])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    assert ok and p["pastes"] == [PHRASE], "gate match pastes the command text"
    assert p["eng"].sizes == [], "gate match skips the primary engine"
    assert gate.calls == 1, "gate got exactly one slice"
    assert not p["logs"] and not p["emitted"], "routing logs nothing"


def test_a_non_match_pastes_the_primary_engine_text_and_the_gate_words_never_reach_a_paste():
    """The privacy/routing invariant: on a non-match the gate's words are
    dropped — the paste is the primary engine's text and the gate's text
    appears in NO paste, ever."""
    gate = RecordingGate(["page there"])  # the g26 mishear: close, but a miss
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["Page tab."])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    assert ok and p["pastes"] == ["Page tab. "], "non-match routes the primary engine's text"
    assert not any("page there" in t for t in p["pastes"] + p["emitted"]), (
        "the gate's text is never pasted on a non-match"
    )
    assert p["eng"].sizes == [10240], "non-match still ran the primary engine once"


def test_a_raising_gate_engine_disables_the_gate_with_one_log_line_and_every_segment_still_pastes():
    """RuntimeError/ValueError from the gate engine: ONE 'command gate
    disabled' line, gate stays off for the rest of the session, every
    segment still transcribes and pastes on the primary engine."""
    for exc in (RuntimeError("vosk: model died"), ValueError("bad state")):
        gate = RecordingGate(raise_with=exc)
        frames = SPEECH_THEN_SILENCE + chunked(silence(0.8) + burst(0.4, 500) + silence(0.4))
        sess, p = make_gate_session(frames, gate, texts=["a", "b"])
        sess.press()
        ok = wait_until(lambda pastes=p["pastes"]: len(pastes) == 2)
        sess.release()
        disabled = [s for s in p["logs"] if "command gate disabled" in s]
        assert ok and len(disabled) == 1 and gate.calls == 1 and p["pastes"] == ["a ", "b "], (
            f"gate {exc.__class__.__name__}: one disable log line, gate off, parakeet continues"
        )


def test_a_segment_without_bounds_never_reaches_the_gate_and_pastes_from_the_primary_engine():
    """A VAD without bounds_out gives the worker (seg, None): no slice, no
    gate call — existing no-bounds fakes/venvs are untouched even with a
    gate that WOULD have matched."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["x"], vad=FakeVad(4800))
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    assert ok and gate.calls == 0 and p["pastes"] == ["x "], (
        "no bounds: gate never called, primary engine pastes"
    )


def test_speech_on_the_very_first_frame_gets_no_context_slice_and_the_gate_is_skipped():
    """A segment whose context would precede sample 0 (speech on the very
    first frame): no slice — zero padding is measured worse than nothing —
    so the gate is skipped and parakeet runs."""
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(burst(0.4, 300) + silence(0.4)), gate, texts=["x"])
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    assert ok and gate.calls == 0 and p["pastes"] == ["x "], (
        "left edge before the session start: no slice, gate skipped"
    )


def test_the_gate_slice_is_the_byte_exact_continuous_window_around_the_segment():
    """The slice handed to the gate is raw[lo-ctx : hi+ctx] of the CONTINUOUS
    stream, ctx = LiveSession.GATE_CTX_S. Nothing here is pinned to a padding
    number: the window and the audio layout (leading silence and the
    end-silence that pops the segment, both larger than ctx) derive from the
    constant, so neither edge is clamped and the whole window has to arrive
    byte-exact — real leading silence included, no zero padding — out of the
    daemon's capped rolling copy (LiveSession.GATE_RAW_CAP_S)."""
    ctx = round(LiveSession.GATE_CTX_S * SAMPLE_RATE)
    lead, seg = frames_up(ctx) + 4 * FRAME_SAMPLES, 2 * FRAME_SAMPLES
    raw = (
        silence(lead / SAMPLE_RATE)
        + burst(seg / SAMPLE_RATE, 300)
        + silence((2 * ctx + seg) / SAMPLE_RATE)
    )
    gate = RecordingGate(["hm"])
    sess, p = make_gate_session(chunked(raw), gate, texts=["par"], end_n=frames_up(ctx))
    sess.press()
    ok = wait_until(lambda: gate.calls == 1)
    base = sess._raw_ring.start  # read before release(): it discards the copy
    sess.release()
    want = decode_pcm_int16_to_float(raw[(lead - ctx) * 2 : (lead + seg + ctx) * 2])
    got = gate.slices[0] if gate.slices else []
    assert ok and len(got) == 2 * ctx + seg and got == want, (
        f"gate slice == raw[lo-{ctx} : hi+{ctx}] of the continuous stream"
    )
    before_pop = lead + seg + frames_up(ctx)  # samples fed when the slice was cut
    print(
        f"    (slice cut after {before_pop} samples of audio; rolling copy "
        f"base then {base}, cap {LiveSession.GATE_RAW_CAP_S} s)"
    )
    assert p["eng"].sizes == [seg] and p["pastes"] == ["par "], (
        "non-matched gate: parakeet got the bare segment"
    )


def test_a_flush_tail_gets_a_context_slice_clamped_to_the_end_of_the_recorded_stream():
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
    want = decode_pcm_int16_to_float(raw[(lead - ctx) * 2 :])  # to the stream end: clamped
    got = gate.slices[0] if gate.slices else []
    assert (
        gate.calls == 1
        and len(got) == len(want)
        and got == want
        and p["pastes"] == [PHRASE]
        and p["eng"].sizes == []
    ), "flush tail: clamped context slice, routed on match"


def test_an_empty_transcript_logs_the_count_only_heard_nothing_line_once():
    """Parakeet hearing nothing in a segment logs the count-only line
    (samples + ms), with and without a wired gate that did not route."""
    pat = re.compile(r"live segment: engine heard nothing \((\d+) samples, (\d+) ms\)")
    gate = RecordingGate(["hm"])
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=[""])
    sess.press()
    ok = wait_until(lambda: bool(p["logs"]))
    sess.release()
    m = next((pat.search(s) for s in p["logs"]), None)
    assert (
        ok
        and m is not None
        and sum("heard nothing" in s for s in p["logs"]) == 1
        and int(m.group(1)) == 10240
        and int(m.group(2)) >= 0
    ), "empty engine result logs counts+ms once"
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, None, texts=[""])
    sess.press()
    ok = wait_until(lambda: bool(p["logs"]))
    sess.release()
    assert ok and any("heard nothing (10240 samples" in s for s in p["logs"]), (
        "and the same visibility with the gate unwired"
    )


def test_a_failed_transcribe_logs_the_failure_line_and_never_a_heard_nothing_line():
    """A raising engine already logs 'live transcribe failed'; it must not
    ALSO claim the engine heard nothing."""

    class BoomEngine:
        def transcribe(self, source):
            raise RuntimeError("boom")

    rec, vad = FakeRec(SPEECH_THEN_SILENCE), BoundsFakeVad(4800)
    logs: list[str] = []
    sess = LiveSession(
        engine=BoomEngine(),
        paste=lambda t: None,
        emit=lambda t: None,
        gate=RecordingGate(["hm"]),
        gate_match=lambda t: normalize(t) == PHRASE,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    sess.press()
    ok = wait_until(lambda: bool(logs))
    sess.release()
    assert (
        ok
        and any("live transcribe failed" in s for s in logs)
        and not any("heard nothing" in s for s in logs)
    ), "engine raise: transcribe-failed line only"


def test_a_daemon_without_a_gate_pastes_the_old_flow_and_keeps_no_raw_audio_copy():
    """gate=None + gate_match=None (every existing test + the no-map daemon):
    same pastes, same engine calls, same logs, and not one sample of raw
    audio copied into the session."""
    frames = chunked(burst(0.64, 300) + silence(0.35)) + chunked(burst(0.64, 500) + silence(0.35))
    sess, p = make_gate_session(frames, None, texts=["one", "two"], end_n=5600)
    sess.press()
    ok = wait_until(lambda: len(p["pastes"]) == 2)
    copied = bytes(sess._raw_ring.buf)  # read before release(): it drops it
    sess.release()
    assert (
        ok
        and p["pastes"] == ["one ", "two "]
        and p["eng"].sizes == [10240, 10240]
        and not p["logs"]
    ), "gate=None: old flow intact"
    assert copied == b"", "gate=None: no raw audio copy kept"


def test_a_kill_switch_during_the_gate_call_drops_the_routed_command_paste():
    """Kill switch mid-gate-call: even the finished command text is dropped."""
    entered, release = threading.Event(), threading.Event()
    gate = BlockingGate(entered, release)
    sess, p = make_gate_session(SPEECH_THEN_SILENCE, gate, texts=["x"])
    sess.press()
    reached = wait_until(entered.is_set)
    sess.teardown()
    release.set()  # let the parked gate return — nothing may paste now
    gone = wait_until(
        lambda: (
            not [t for t in threading.enumerate() if t.name.startswith("linux-voice-access-live")]
        ),
        3.0,
    )
    assert reached and gone and not p["pastes"], (
        "kill during the gate call: no paste after the kill"
    )


# ------------------------------------------------ CommandGate itself


def test_commandgate_transcribes_through_the_injected_engine_and_raises_at_first_use_when_unwired():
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
    assert g.routing_text([0.25, -0.5]) == "page down" and eng.sources == [(16000, [0.25, -0.5])], (
        "text() transcribes (16000, samples) through the injected engine"
    )
    lazy_ok = True
    for broken in (None, object()):
        gate = CommandGate(broken)  # construction must NOT raise
        try:
            gate.routing_text([0.0])
            lazy_ok = False
        except RuntimeError:
            pass
    assert lazy_ok, "missing engine: constructible, raises RuntimeError at first text()"


def test_the_rolling_raw_copy_delivers_the_full_gate_window_at_the_shipped_defaults():
    """The gate's audio geometry: the slice is cut from the rolling copy
    (LiveSession.GATE_RAW_CAP_S) at the moment the segment pops, which is
    end-silence after its end, so the copy starts at hi + end_silence -
    cap and a full +/-ctx window needs cap >= seg + end_silence + ctx. The
    shipped cap (8.0 s) covers every segment up to 6.0 s at the default
    1.5 s end silence, so a command gets the SAME window the tuning
    fixtures carry; longer segments are dictation prose, where a tail
    slice is acceptable because match() rejects multi-phrase audio.
    Whatever the copy gives must be real, contiguous audio: never zero
    padding, never a skipped decode. This check follows the constants."""
    ctx = round(LiveSession.GATE_CTX_S * SAMPLE_RATE)
    cap = int(LiveSession.GATE_RAW_CAP_S * SAMPLE_RATE)
    end_sil = frames_up(int(DEFAULT_END_SILENCE_LONG_S * SAMPLE_RATE))
    lead, seg = frames_up(ctx) + 4 * FRAME_SAMPLES, 10240  # a 0.64 s command
    raw = (
        silence(lead / SAMPLE_RATE)
        + burst(seg / SAMPLE_RATE, 300)
        + silence((end_sil + ctx + 4 * FRAME_SAMPLES) / SAMPLE_RATE)
    )
    gate = RecordingGate([PHRASE])
    sess, p = make_gate_session(chunked(raw), gate, texts=["never"], end_n=end_sil)
    sess.press()
    ok = wait_until(lambda: gate.calls == 1)
    sess.release()
    got = gate.slices[0] if gate.slices else []
    ideal = decode_pcm_int16_to_float(raw[(lead - ctx) * 2 : (lead + seg + ctx) * 2])
    assert ok and gate.calls == 1 and got == ideal, (
        "a command segment gets its full +-ctx window, byte-identical to the "
        "ideal slice (truncation or padding would fail here)"
    )
    assert cap >= seg + end_sil + ctx, "the geometry budget holds: cap >= seg + end_silence + ctx"
    assert p["pastes"] == [PHRASE] and p["eng"].sizes == [], "the window still routes the command"
    print(
        f"    (ideal window {len(ideal)} samples, delivered {len(got)}: "
        f"{len(ideal) - len(got)} lost; budget cap {cap} vs needed "
        f"{seg + end_sil + ctx}, covers segments to "
        f"{(cap - end_sil - ctx) / SAMPLE_RATE:.1f} s)"
    )


# ---------------------------------------------- the live match rule (no audio needed)


def test_the_match_rule_fires_only_map_phrases_at_or_above_the_ratio_floor_and_no_near_strings():
    """The gate's judgement, phrase by phrase. Exact equality after normalize()
    and difflib >= 0.7 are one rule — exact is the ratio-1.0 case — the best
    ratio wins, and nothing outside the map can fire."""
    g = CommandGate(object(), MAP6)  # match() decodes nothing: no engine needed
    assert g.matched_map_phrase("Page Down.") == PHRASE, (
        "exact equality after normalize fires ('page down' ratio 1.00)"
    )
    assert g.matched_map_phrase("page page down") == PHRASE, (
        f"'page page down' fires at ratio {ratio('page page down', PHRASE):.2f} >= {RATIO}"
    )
    assert g.matched_map_phrase("pitch down") is None, (
        f"'pitch down' stays off at ratio {ratio('pitch down', PHRASE):.2f} < {RATIO}"
    )
    assert all(g.matched_map_phrase(p) == p for p in MAP6), (
        "every map phrase fires itself, not a neighbour (no cross-talk)"
    )
    assert all(ratio(p, q) < RATIO for p in MAP6 for q in MAP6 if p != q), (
        "no two map phrases are near-strings of each other (all pairs < 0.7)"
    )
    assert (
        g.matched_map_phrase("a scape") is None
        and g.matched_map_phrase("escape", 0.5) == "escape"
        and g.matched_map_phrase("escape", 3.0) is None
    ), (
        "single-word phrases are STRICT: a near-string does not fire them "
        f"('a scape' at ratio {ratio('a scape', 'escape'):.2f} stays off; "
        "HS-76.18 word-attractor rule) "
    )
    assert g.matched_map_phrase("and") is None and g.matched_map_phrase("back the") is None, (
        "the short phrases keep the floor: 'and' stays off 'end' "
        f"(ratio {ratio('and', 'end'):.2f}) and 'back the' off 'back' "
        f"(ratio {ratio('back the', 'back'):.2f})"
    )
    for miss, why in (
        ("[unk]", "'[unk]' alone"),
        ("[unk] [unk]", "'[unk]' twice"),
        ("", "empty decode"),
        ("  ", "blank decode"),
    ):
        assert g.matched_map_phrase(miss) is None, f"miss guard: {why} never fires"
    assert g.matched_map_phrase("[unk] page down") == PHRASE, (
        "the escape token is not speech: '[unk] page down' still fires"
    )
    assert g.matched_map_phrase("back home end") is None, (
        "a decode of several phrases fires none of them (each ratio stays < 0.7)"
    )


def test_fuzzy_rescue_never_swallows_a_verb_argument_utterance():
    """A clean decode of 'focus console' must not be substituted with the
    map phrase 'focus on' (whole-string ratio 0.76) — the argument dies and
    atspi answers 'needs a name'.
    The fuzzy lane is for garbled renderings of the phrase's OWN words:
    every decode word must resemble some phrase word, so a word the
    phrase does not have ('console', best pair 0.44) blocks the match -
    while stutters and true near-strings stay rescued."""
    gate = CommandGate(object(), ("focus", "focus on", "volume up", "show overview"))
    assert gate.matched_map_phrase("focus console") is None, (
        f"'focus console' (ratio {ratio('focus console', 'focus on'):.2f} whole-string) "
        "carries an unrelated word - it is focus + argument, never the phrase 'focus on'"
    )
    assert gate.matched_map_phrase("focus on ok") is None, (
        f"'ok' against 'on' is {ratio('ok', 'on'):.2f} - below the token floor; "
        "a name after the verb reaches the router, the gate does not eat it"
    )
    assert gate.matched_map_phrase("focus on") == "focus on", "the phrase still fires itself"
    assert gate.matched_map_phrase("volum up") == "volume up", (
        "a garbled rendering keeps every word related: "
        f"volum~volume {ratio('volum', 'volume'):.2f} - still rescued"
    )
    assert gate.matched_map_phrase("show overvew") == "show overview", (
        f"a near-string of the map's own phrase: overvew~overview "
        f"{ratio('overvew', 'overview'):.2f} - rescued"
    )


class UnspellableArgumentEngine:
    """The closed grammar emits 'switch to [unk]' (the app name is reachable
    audio but no grammar word), and the open vocabulary decode still heard
    the name."""

    has_restricted_support = True

    def __init__(self, restricted: str, open_text: str) -> None:
        self._restricted = restricted
        self._open = open_text
        self.open_calls = 0

    def decode_restricted(self, source, grammar_phrases) -> str:
        return self._restricted

    def transcribe(self, source) -> str:
        self.open_calls += 1
        return self._open


def test_a_verb_with_an_unspellable_argument_reaches_the_router_with_that_argument():
    """'switch to chromium' decoded as 'switch to [unk]' must NOT shrink to
    the bare verb: the gate re-decodes open-vocabulary and hands the router
    the verb plus the name it heard there."""
    for open_text, want in (
        ("switch to chromium", "switch to chromium"),
        ("Switch to Chromeum!", "switch to chromeum"),
        ("hello there", "switch to"),
    ):
        eng = UnspellableArgumentEngine("switch to [unk]", open_text)
        gate = CommandGate(eng, ("switch to", "switch window"))
        assert gate.routing_text([0.1, -0.2]) == want, (
            f"open decode {open_text!r}: router gets {want!r}"
        )
        assert eng.open_calls == 1, "exactly one re-decode, not a retry storm"


def test_a_clean_verb_phrase_never_spends_the_open_vocabulary_decode():
    """The recovery is only for decodes carrying [unk]: a clean phrase decode
    routes as before, without touching the dictation lane."""
    eng = UnspellableArgumentEngine("switch to", "unused")
    gate = CommandGate(eng, ("switch to", "switch window"))
    assert gate.routing_text([0.1, -0.2]) == "switch to"
    assert eng.open_calls == 0, "no open-vocab call when the decode is clean"


def test_the_recovery_covers_a_fuzzy_matched_verb_with_an_unspellable_argument():
    """'switch [unk]' (owner's seg-g1: even the "to" lost) fuzzy-matches the
    verb - the argument must still be recovered from the open-vocab decode."""
    eng = UnspellableArgumentEngine("switch [unk]", "switch to chromium")
    gate = CommandGate(eng, ("switch to", "switch window"))
    assert gate.routing_text([0.1, -0.2]) == "switch to chromium"


def command_gate_over_a_map_with_a_repeated_phrase() -> CommandGate:
    """Gate over a raw map list: capitalized, repeated and padded rows, as
    a config file ships them."""
    return CommandGate(object(), ["Page Down!", "back", "  back ", "Escape"])


def test_the_command_gate_holds_the_map_phrases_normalized_de_duplicated_in_map_order():
    """The matchable set is the map's, and only the map's: normalized,
    de-duplicated, in map order. set_phrases() replaces it wholesale, because
    the restricted grammar is derived from it — a stale list would let a
    retired command fire, and would decode audio for a map that no longer
    exists."""
    gate = command_gate_over_a_map_with_a_repeated_phrase()
    assert gate.phrases == ("page down", "back", "escape"), (
        "map phrases are normalized and de-duplicated, in map order"
    )


def test_a_phrase_the_gate_holds_fires_when_the_transcript_says_it():
    gate = command_gate_over_a_map_with_a_repeated_phrase()
    assert gate.matched_map_phrase("back") == "back", "an added phrase starts firing"


def test_setting_a_new_phrase_set_retires_every_phrase_of_the_previous_map():
    gate = command_gate_over_a_map_with_a_repeated_phrase()
    gate.set_phrases(["home"])
    assert (
        gate.phrases == ("home",)
        and gate.matched_map_phrase("back") is None
        and gate.matched_map_phrase("home") == "home"
    ), "a reload retires the old phrases and keeps only the new map"


def test_a_command_gate_without_a_map_holds_no_phrases_and_never_fires():
    assert (
        CommandGate(object()).matched_map_phrase(PHRASE) is None
        and CommandGate(object(), ()).phrases == ()
    ), "no map: nothing fires, whatever the decode said"


def test_the_restricted_grammar_json_is_the_live_phrase_set_plus_the_escape_token():
    gate = command_gate_over_a_map_with_a_repeated_phrase()
    gate.set_phrases(["home"])
    assert json.loads(restricted_grammar_json(gate.phrases)) == ["home", "[unk]"], (
        "the grammar is exactly the live phrases + the escape token"
    )


def test_the_grammar_never_reaches_the_dictation_decode():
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
    assert (
        g.routing_text([0.1, -0.1]) == PHRASE  # near-string -> canonical phrase
        and eng.restricted_calls == [((16000, [0.1, -0.1]), MAP6)]
    ), "with a map the gate decodes restricted, with the map as the grammar"
    assert eng.transcribe_calls == [], "...and the dictation decode was never called at all"
    no_grammar = PathSpyEngine(restricted=False)
    assert (
        CommandGate(no_grammar, MAP6).routing_text([0.1]) == "dictated"
        and no_grammar.restricted_calls == []
        and no_grammar.transcribe_calls == [(16000, [0.1])]
    ), "an engine without restricted support degrades to the plain decode"
    no_map = PathSpyEngine()
    assert (
        CommandGate(no_map).routing_text([0.1]) == "dictated"
        and no_map.restricted_calls == []
        and no_map.transcribe_calls == [(16000, [0.1])]
    ), "and so does a capable engine with no map to build a grammar from"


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


def test_every_gate_miss_exit_still_reaches_the_dictation_engine_with_the_same_samples():
    """AC8 through the real CommandGate in the real worker seam: whatever the
    restricted decode answered — a near-miss below the floor, the escape token,
    nothing at all — or whether it raised, the segment still reaches the
    dictation engine with the SAME samples, and the gate's words are never
    pasted. The last case is the control: a hit routes, and dictation is skipped."""
    segment = decode_pcm_int16_to_float(burst(0.64, 300))  # the burst SPEECH_THEN_SILENCE pops
    cases = [
        ("near-miss below the fuzzy floor", "[unk] pitch down"),
        ("'[unk]' only", "[unk] [unk]"),
        ("empty decode", ""),
    ]
    for name, decode in cases:
        spy = DictationSpy()
        gate = CommandGate(ScriptedVosk([decode]), MAP6)
        sess, p = make_gate_session(
            SPEECH_THEN_SILENCE, gate, engine=spy, gate_match=lambda t: normalize(t) in MAP6
        )
        sess.press()
        ok = wait_until(lambda spy=spy: bool(spy.calls))
        sess.release()
        assert (
            ok
            and spy.calls == [segment]
            and p["pastes"] == ["dictated "]
            and not any(decode in t for t in p["pastes"] + p["emitted"] if decode)
        ), f"miss exit {name}: dictation got the same samples, gate text never pasted"
    for exc in (RuntimeError("vosk: model died"), ValueError("bad grammar json")):
        spy = DictationSpy()
        gate = CommandGate(ScriptedVosk(raise_with=exc), MAP6)
        sess, p = make_gate_session(
            SPEECH_THEN_SILENCE, gate, engine=spy, gate_match=lambda t: normalize(t) in MAP6
        )
        sess.press()
        ok = wait_until(lambda spy=spy: bool(spy.calls))
        sess.release()
        assert (
            ok
            and spy.calls == [segment]
            and p["pastes"] == ["dictated "]
            and sum("command gate disabled" in s for s in p["logs"]) == 1
        ), (
            f"miss exit gate {exc.__class__.__name__}: dictation got the same "
            "samples once, gate disabled visibly"
        )
    vosk = ScriptedVosk(["page page down"])
    spy = DictationSpy()
    gate = CommandGate(vosk, MAP6)
    sess, p = make_gate_session(
        SPEECH_THEN_SILENCE, gate, engine=spy, gate_match=lambda t: normalize(t) in MAP6
    )
    sess.press()
    ok = wait_until(lambda: bool(p["pastes"]))
    sess.release()
    assert ok and p["pastes"] == [PHRASE] and spy.calls == [] and vosk.grammars == [MAP6], (
        "control: a near-string routes the MAP PHRASE (never the decode), the "
        "map reached the grammar, and dictation never saw the segment"
    )


# ------------------------------------- real vosk regression (fails without the model)


def vosk_engine():
    """The resident vosk engine, loaded once for the whole section."""
    from linux_voice_access.stt.engines import ENGINES, get_engine

    why = ENGINES["vosk"].missing_reason()
    if why is not None:
        raise AssertionError(f"vosk model missing: {why} — run scripts/fetch_models.sh")
    return get_engine("vosk")


_STACK: dict = {}


def run_stack_take(wav: Path, eng=None):
    """One wav through the full production stack: the same
    `run_take` LiveSession the bench manifest scores (denoise stage, VAD,
    vosk command gate on the shipped map, rescue, routing, delivery),
    driven by the shipped profile's dictation engine exactly as align.py
    drives it. The only stand-ins are the paste/window seams the bench
    Seams install. Returns the runner's full result (rows: commands,
    transcribes, seg_bounds, pastes, skips; paste_texts; arg_calls)."""
    import sys

    from linux_voice_access import daemon
    from linux_voice_access.debuglog import DebugLog
    from linux_voice_access.grammar import load_map
    from linux_voice_access.stt.engines import get_engine, load_profile

    bench = str(Path(__file__).resolve().parent / "bench")
    if bench not in sys.path:
        sys.path.insert(0, bench)
        import run as bench_run

        sys.path.remove(bench)
        sys.modules.pop("run", None)  # keep the bench dir out of collection
    else:
        import run as bench_run

    if not _STACK:
        profile = load_profile()
        cmap = load_map(daemon.exec_command_map_path(None))
        gate = daemon.make_command_gate(profile, cmap)
        assert gate is not None, "production gate must arm (models resolve via models_dir())"
        _STACK.update(
            cmap=cmap,
            gate=gate,
            dbg=DebugLog(enabled=False),
            eng=get_engine(profile.engine, profile),
        )
    take_eng = eng if eng is not None else _STACK["eng"]
    return bench_run.run_take(
        wav, _STACK["cmap"], _STACK["gate"], take_eng, _STACK["dbg"], quiet=True
    )


def run_stack_clip(wav: Path, eng=None):
    """One clip through the full production stack; see run_stack_take.
    Returns (delivered commands, texts heard)."""
    out = run_stack_take(wav, eng)
    return list(out["rows"]["commands"]), list(out["rows"].get("transcribes", ()))


def check_stack_clip(wav: Path) -> str:
    """Score one dictation guard clip through the full stack: it may never
    deliver a command — its text must stay dictation."""
    cmds, heard = run_stack_clip(wav)
    assert not cmds, f"{wav.name}: stack delivers {cmds!r}, want no command"
    return f"stays off (guard, heard={heard!r})"


def take_known_gap(take_name: str, clip_name: str) -> str | None:
    """The owner's recorded truth for one spliced-take block: the sidecar's
    known_gap note (decision-52 semantics: tolerated miss or misfire, never
    a skip), None when the block must fire exactly."""
    doc = tomllib.loads((TAKES / f"{take_name}.toml").read_text())
    return next(e.get("known_gap") for e in doc["expected"] if e["clip"] == clip_name)


def _take_blocks(toml_name: str) -> list[tuple[float, float, str, str | None]]:
    """The paired take sidecar's blocks (start_s, end_s, source clip name,
    known_gap) — one per spliced utterance, in timeline order."""
    doc = tomllib.loads((TAKES / toml_name).read_text())
    return [
        (e["start_s"], e["end_s"], e["clip"], e.get("known_gap")) for e in doc["expected"]
    ]


def _take_detail(out: dict, blocks: list) -> str:
    rows = out["rows"]
    bounds = [
        (round(seg_start, 1), round(seg_end, 1))
        for seg_start, seg_end in rows.get("seg_bounds", [])
    ]
    opened = [
        idx
        for idx, (block_start, block_end, _clip, _gap) in enumerate(blocks)
        if not any(
            block_start <= (seg_start + seg_end) / 2 < block_end
            for seg_start, seg_end in bounds
        )
    ]
    return (
        f"delivered={rows['commands']} "
        f"blocks_never_opened={opened} "
        f"seg_bounds={bounds} "
        f"heard={list(rows.get('transcribes', ()))!r} "
        f"skips={list(rows.get('skips', ()))!r}"
    )


def _take_problems(out: dict, blocks: list) -> tuple[list, list]:
    """Score one spliced take block by block. Each opened block must
    deliver PHRASE; a block whose sidecar entry carries an owner-known_gap
    (decision-52 semantics) tolerates the miss or a wrong phrase but goes
    red if it fires PHRASE - 'known gap now PASSES, drop the marker'.
    Returns (problems, fired clip names)."""
    rows = out["rows"]
    segs = list(rows.get("seg_bounds", []))
    cmds = list(rows["commands"])
    opened = [
        idx
        for idx, (block_start, block_end, _clip, _gap) in enumerate(blocks)
        if any(
            block_start <= (seg_start + seg_end) / 2 < block_end
            for seg_start, seg_end in segs
        )
    ]
    if len(cmds) != len(segs):
        return (
            [f"delivered {len(cmds)} command(s) for {len(segs)} segment(s); "
             "per-block alignment unavailable"],
            [],
        )
    by_block = dict(zip(opened, cmds, strict=True))
    problems = []
    fired = []
    for idx, (_start, _end, clip, gap) in enumerate(blocks):
        cmd = by_block.get(idx)
        if cmd == PHRASE:
            fired.append(clip)
            if gap:
                problems.append(f"{clip}: known gap now PASSES {PHRASE!r}, drop the marker")
        elif gap is None:
            problems.append(f"{clip}: delivered {cmd!r}, want {PHRASE!r}")
    return problems, fired


def test_real_vosk_fires_the_command_on_every_gate_fixture_and_never_on_a_dictation_guard():
    """The measured promise, end to end through the full production stack:
    the quiet-room session take — every gate_g*.wav utterance padded with
    2 s of its own session context, spliced in order into
    recordings/takes/page-downs-quiet-session.wav — delivers 'page down'
    exactly once per block, and neither dictation guard delivers one."""
    if not FIXTURES.is_dir():
        pytest.skip(
            "vosk gate regression: fixtures missing — restore tests/audio/pagedown/ with git"
        )
    expected = json.loads((FIXTURES / "expected.json").read_text())
    guards = sorted(expected)
    assert guards == ["guard_u01.wav", "guard_u02.wav"] and all(
        (FIXTURES / name).is_file() for name in guards
    ), "the two dictation guards are on disk and named by expected.json"
    blocks = _take_blocks("page-downs-quiet-session.toml")
    out = run_stack_take(TAKES / "page-downs-quiet-session.wav")
    problems, fired = _take_problems(out, blocks)
    print(f"COUNT stack take: {len(fired)}/{len(blocks)} blocks deliver {PHRASE!r}")
    assert not problems, f"{'; '.join(problems)} | {_take_detail(out, blocks)}"
    for name in guards:
        check_stack_clip(FIXTURES / name)


def test_every_noisy_page_down_fixture_fires_under_the_six_phrase_grammar_without_cross_talk():
    """AC6 — the reason the config changed: the owner-confirmed noisy
    'page down' set — all 14 windows spliced in occurrence order, each
    padded with 2 s of its session context, into
    recordings/takes/page-downs-noisy-session.wav — fires 14/14 through
    the full production stack, and the take never routes a DIFFERENT
    phrase ('back', 'escape', 'forward', 'home'
    and 'end' share the grammar and the same 0.7 floor, so cross-talk is the
    risk this set actually tests).

    Cross-talk is only checkable in this direction: the fixtures are 'page down'
    audio, and the other five phrases have no audio in this repo — their
    own-phrase coverage comes from the -15 live loops."""
    blocks = _take_blocks("page-downs-noisy-session.toml")
    out = run_stack_take(TAKES / "page-downs-noisy-session.wav")
    problems, fired = _take_problems(out, blocks)
    print(
        f"COUNT stack take: {len(fired)}/{len(blocks)} blocks deliver '{PHRASE}'"
        f" | {_take_detail(out, blocks)}"
    )
    assert not problems, (
        f"every spliced noisy utterance delivers {PHRASE!r} unless its clip "
        f"carries an owner-reviewed manifest known_gap: "
        f"{'; '.join(problems)} | {_take_detail(out, blocks)}"
    )


def test_the_real_vosk_dictation_decode_never_hands_the_recognizer_a_grammar(eng):
    """AC7 on the real adapter, driven through the full production stack:
    dictation and the command gate build separate recognizers and only the
    restricted (gate) builds hand the recognizer a grammar. The guard clip's
    take is the proof against a leak: the same audio still dictates the
    sentence through the stack (>= 5 words heard, no command delivered)
    while the gate's restricted decode reduces it to '[unk]'."""
    from linux_voice_access.stt.engines import ENGINES

    assert (
        ENGINES["vosk"].has_restricted_support
        and not ENGINES["parakeet"].has_restricted_support
        and not ENGINES["whisper"].has_restricted_support
    ), "vosk has the restricted decode, the dictation engines do not"
    assert json.loads(restricted_grammar_json(MAP6)) == [*MAP6, "[unk]"], (
        "the grammar json is the map's phrases + the escape token"
    )
    if not (FIXTURES / "guard_u02.wav").is_file():
        pytest.skip("grammar-leak check: guard_u02.wav missing")
    # The gate's restricted decode, directly (no clip): the grammar reaches
    # the recognizer ONLY on this path, and a changed grammar compiles a
    # fresh recognizer (no stale map).
    real_k = eng._recognizer_class  # captured now: the spy must call the real class
    built: list[tuple] = []

    def spy(*args):  # stands in for vosk.KaldiRecognizer, recording args
        rec = real_k(*args)
        built.append(args)
        return rec

    eng._recognizer_class = spy
    eng._recs.clear()  # earlier fixture loops cached recognizers on this
    # resident engine; this test measures builds, so it
    # starts from a cold cache
    try:
        eng.decode_restricted((SAMPLE_RATE, [0.0] * int(1.0 * SAMPLE_RATE)), MAP6)
        eng.decode_restricted((SAMPLE_RATE, [0.0] * int(1.0 * SAMPLE_RATE)), MAP6)
        other = eng.decode_restricted((SAMPLE_RATE, [0.0] * int(1.0 * SAMPLE_RATE)), MAP6[:2])
    finally:
        eng._recognizer_class = real_k
    assert len(built) == 2 and len({tuple(json.loads(args[2])) for args in built}) == 2, (
        "each distinct grammar compiles its own recognizer and the repeat "
        "reuse of MAP6 builds no second one (2 builds for 3 decodes)"
    )
    assert all(len(args) == 3 and json.loads(args[2])[-1] == "[unk]" for args in built) and normalize(
        other
    ) in ("", "unk"), "the restricted decode passed a grammar and the escape token"
    # The full-stack leg: through a real take of the guard clip, every
    # recognizer the resident vosk builds is grammar-free (2 args) — the
    # dictation path leaks no restricted grammar into the recognizer.
    built.clear()
    eng._recognizer_class = spy
    eng._recs.clear()
    try:
        cmds, heard = run_stack_clip(FIXTURES / "guard_u02.wav", eng)
        spoken = " ".join(heard)
    finally:
        eng._recognizer_class = real_k
    assert built and any(len(args) == 2 for args in built), (
        "the guard's take built a recognizer through the stack and it "
        "carried no grammar argument"
    )
    assert all(json.loads(args[2])[-1] == "[unk]" for args in built if len(args) == 3), (
        "any recognizer the take built with a grammar is a restricted one"
    )
    assert (
        not cmds and len(spoken.split()) >= 5
    ), f"dictation is unmuzzled: the guard dictates ({spoken!r}) and no command fires"
    # Guard review for the fallback path: if this fails, a dictation
    # sentence is a near-string of a map phrase — a finding, not a
    # threshold to relax.
    matcher = CommandGate(object(), MAP6)
    sentences = []
    for g in ("guard_u01.wav", "guard_u02.wav"):
        cmds, heard = run_stack_clip(FIXTURES / g, eng)
        assert not cmds, f"{g}: guard delivers no command through the stack"
        sentences.append(" ".join(heard))
    assert all(len(s.split()) >= 5 and matcher.matched_map_phrase(s) is None for s in sentences), (
        "both guards' full dictation is no near-string of any phrase even without the grammar"
    )


@pytest.fixture
def eng():
    return vosk_engine()


def test_no_live_threads_are_stranded():
    live_threads = [
        t.name for t in threading.enumerate() if t.name.startswith("linux-voice-access-live")
    ]
    assert not live_threads, "no linux-voice-access-live threads stranded"
