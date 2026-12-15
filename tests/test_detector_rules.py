#!/usr/bin/env python
"""tests/test_detector_rules.py — the VS-102 single-home pins.

The transcription-class rule ("speech of at least long_after_s is
transcription-class, never a command candidate") lives in
decide.is_transcription_class; three consumers compare through it. This
file pins them: a boundary sweep of the predicate itself, then one check
per consumer that it calls the shared function. decide.segment_route is
driven directly with a fake gate; the dynamic hold machine is driven
with a scripted detector (the test_dynamic_end_silence.py shape, no
sherpa, no model files); daemon._read needs a whole live session to run,
so its pin is a source check. A consumer that re-inlines its own >=
fails its pin.

Run:  <venv>/bin/python tests/test_detector_rules.py
      (plain script, no framework — the test_engine_ready.py convention.)
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl import decide  # noqa: E402
from voicectl import vad as vad_mod  # noqa: E402
from voicectl.stt.engines import SAMPLE_RATE  # noqa: E402
from voicectl.vad import StreamVad  # noqa: E402

FAILS: list[str] = []

SR = SAMPLE_RATE
FRAME = int(0.16 * SR)  # recorder-shaped 160 ms frames
LONG_AFTER = 2.0


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def check_predicate_boundary() -> None:
    """The rule in seconds and in sample counts: below/at/above."""
    p = decide.is_transcription_class
    check("below long_after_s is not transcription-class", not p(1.9999, LONG_AFTER))
    check("exactly long_after_s is transcription-class", p(LONG_AFTER, LONG_AFTER))
    check("above long_after_s is transcription-class", p(2.000001, LONG_AFTER))
    check("sample-count calls keep the same comparison",
          not p(2 * SR - 1, 2 * SR) and p(2 * SR, 2 * SR) and p(2 * SR + 1, 2 * SR))


class _PhraseGate:
    """Enough of a CommandGate for segment_route: text() answers one
    fixed decode and counts the decode calls."""

    def __init__(self) -> None:
        self.texts = 0

    def text(self, samples: list[float], dur_s: float | None) -> str:
        self.texts += 1
        return "up"


def check_segment_route() -> None:
    """segment_route's speech-mode skip must run through the shared
    predicate — monkeypatched to record, so an inlined >= fails this."""
    calls: list[tuple[float, float]] = []
    real = decide.is_transcription_class

    def recorder(speech: float, after: float) -> bool:
        calls.append((speech, after))
        return real(speech, after)

    gate, match = _PhraseGate(), lambda t: t == "up"
    decide.is_transcription_class = recorder
    try:
        long_seg = decide.segment_route(gate, match, bytes(4), 2.5, LONG_AFTER)
        at_seg = decide.segment_route(gate, match, bytes(4), LONG_AFTER, LONG_AFTER)
        short_seg = decide.segment_route(gate, match, bytes(4), 1.0, LONG_AFTER)
        delivered = decide.segment_route(gate, match, bytes(4), 1.0, LONG_AFTER,
                                         overlap_delivered=True)
        unwired = decide.segment_route(None, match, bytes(4), 2.5, LONG_AFTER)
    finally:
        decide.is_transcription_class = real
    check("segment_route: speech >= long_after_s transcribes (speech_mode)",
          long_seg.route == "transcribe" and long_seg.reason == "speech_mode")
    check("segment_route: exactly long_after_s skips the gate",
          at_seg.reason == "speech_mode")
    check("segment_route: shorter speech decodes and routes its phrase",
          short_seg.route == "command" and short_seg.phrase == "up")
    check("segment_route: a transcription-class segment never decodes",
          gate.texts == 1)
    check("segment_route: the skip precedes classification, as does the delivered skip",
          delivered.reason == "delivered" and unwired.reason == "gate_wired_off")
    check("segment_route: classifies through the shared predicate only",
          calls == [(2.5, LONG_AFTER), (LONG_AFTER, LONG_AFTER), (1.0, LONG_AFTER)])


class ScriptDetector:
    """Deterministic stand-in for sherpa's detector (the
    test_dynamic_end_silence.py shape): plan() arms a segment to enter the
    queue once the accepted-sample clock reaches pop_at; the in-progress
    signal stays idle."""

    def __init__(self) -> None:
        self.total = 0
        self.script: list[types.SimpleNamespace] = []
        self.queue: list[types.SimpleNamespace] = []

    def plan(self, start: int, nsamples: int, pop_at: int) -> None:
        self.script.append(types.SimpleNamespace(
            at=pop_at, start=start, samples=[0.0] * nsamples))

    def accept_waveform(self, samples) -> None:
        self.total += len(samples)
        while self.script and self.script[0].at <= self.total:
            s = self.script.pop(0)
            self.queue.append(types.SimpleNamespace(start=s.start, samples=s.samples))

    @property
    def current_segment(self):
        return types.SimpleNamespace(start=-1)

    def empty(self) -> bool:
        return not self.queue

    @property
    def front(self):
        return self.queue[0]

    def pop(self) -> None:
        self.queue.pop(0)


def scripted_dynamic() -> tuple[StreamVad, ScriptDetector]:
    """Dynamic-mode StreamVad WITHOUT sherpa (the object.__new__ shape is
    test_dynamic_end_silence.py's established pattern); preroll off."""
    sv = object.__new__(StreamVad)
    sv.end_silence_s = 1.5
    sv.dynamic_end_silence = True
    sv.end_silence_short_s = 0.5
    sv.end_silence_long_s = 1.5
    sv.long_after_s = LONG_AFTER
    sv._cfg = (0.5, 0.25, 15.0)
    det = ScriptDetector()
    sv._det = det
    sv._built_end = 0.5
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv.preroll_s = 0.0
    sv._preroll_n = 0
    sv._ring_cap = 0
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    sv.bounds_out = []
    sv._pending = None
    return sv, det


def check_dynamic_hold() -> None:
    """The hold machine classifies pops through the shared predicate —
    monkeypatched on voicectl.vad, so an inlined comparison fails this.
    A 0.5 s pop must emit fast; a 2.5 s pop must be held."""
    calls: list[tuple[int, int]] = []
    real = vad_mod.is_transcription_class

    def recorder(speech: int, after: int) -> bool:
        calls.append((speech, after))
        return real(speech, after)

    sv, det = scripted_dynamic()
    short_dur, long_dur = SR // 2, int(2.5 * SR)   # 0.5 s / 2.5 s of speech
    long_start = 7 * SR
    det.plan(4 * SR, short_dur, 6 * SR)            # pops ~0.5 s after its end
    det.plan(long_start, long_dur, 11 * SR)
    vad_mod.is_transcription_class = recorder
    emitted = 0
    try:  # 11.04 s: past both pops, inside the hold's release deadline
        for _ in range(69):
            emitted += len(sv.feed(bytes(2 * FRAME)))
    finally:
        vad_mod.is_transcription_class = real
    check("dynamic hold: classifies both pops through the shared predicate",
          calls == [(short_dur, int(LONG_AFTER * SR)),
                    (long_dur, int(LONG_AFTER * SR))])
    check("dynamic hold: the short pop emitted, the long pop became the hold",
          emitted == 1 and sv._pending is not None
          and sv._pending.raw_start == long_start)


def check_daemon_seam() -> None:
    """The reader's speech-class release must compare its threshold
    through the shared predicate. _read cannot run without a live
    session, but its test is a method of its own: call it on a stub
    self with the predicate monkeypatched, and require that the call
    arrives while the word-class bound still gates the seam."""
    from voicectl.daemon import LiveSession

    calls: list[tuple[float, float]] = []
    real = decide.is_transcription_class

    def spy(speech: float, long_after: float) -> bool:
        calls.append((speech, long_after))
        return real(speech, long_after)

    class _Cand:
        burst_start_sample = 0
        burst_end_sample = int(1.0 * SR)  # word-class burst

    class _Self:  # stub LiveSession: the seam's only reads
        _long_after_s = LONG_AFTER

        def _open_speech_s(self, vad):
            return 2.5

    decide.is_transcription_class = spy
    try:
        word_burst = LiveSession._speech_class(_Self(), None, _Cand())
        _Cand.burst_end_sample = int(3.0 * SR)  # dictation-length burst
        long_burst = LiveSession._speech_class(_Self(), None, _Cand())
    finally:
        decide.is_transcription_class = real
    check("the reader seam routes the threshold through the shared predicate",
          calls == [(2.5, LONG_AFTER)])
    check("the word-class bound still gates the seam", word_burst
          and not long_burst)


def main() -> int:
    check_predicate_boundary()
    check_segment_route()
    check_dynamic_hold()
    check_daemon_seam()
    print("ALL CHECKS PASSED" if not FAILS else f"{len(FAILS)} CHECK(S) FAILED")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
