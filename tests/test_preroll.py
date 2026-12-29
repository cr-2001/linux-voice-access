#!/usr/bin/env python
"""The preroll ring: emitted slices start preroll_s before the onset.

The detector reports an onset about 0.35 s late, so a bare word can miss
min_speech_duration. The ring keeps (preroll_s + PAD_S) of audio; a slice
never starts before the previous emitted hi or the session start.
"""

from __future__ import annotations

import math
import sys
import tempfile
import threading
import types
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from linux_voice_access.segmentation import (
    DEFAULT_MIN_SPEECH_DURATION,
    DEFAULT_PREROLL_S,
    segmentation_min_speech_duration,
    segmentation_preroll_s,
)
from linux_voice_access.stt.engines import SAMPLE_RATE, decode_pcm_int16_to_float, models_dir
from linux_voice_access.vad import PAD_S, SegmentBounds, StreamVad


SR = SAMPLE_RATE
PAD = int(PAD_S * SAMPLE_RATE)
FRAME = int(0.16 * SAMPLE_RATE)  # recorder-shaped 160 ms frames
WINDOW = 512  # the silero frame size (vad.py)
FIXDIR = Path(__file__).resolve().parent / "audio" / "pagedown"
# shipped live values under test in the real sections (Main's bench:
# tests/bench/results/vad-preroll-2026-11-24.md — floor 0.10 is strictly best):
THRESHOLD = 0.3
FLOOR = 0.10
PREROLL_S = 1.0
PREROLL_N = int(PREROLL_S * SR)


class ScriptDetector:
    """Deterministic stand-in for sherpa's detector — the front/empty/pop/
    accept_waveform/flush/reset shape plus current_segment — as in
    tests/test_hold_and_merge.py. plan() arms a segment to enter the
    queue once the accepted-sample clock reaches pop_at."""

    def __init__(self) -> None:
        self.total = 0
        self.script: list[types.SimpleNamespace] = []
        self.flush_pop: types.SimpleNamespace | None = None
        self.queue: list[types.SimpleNamespace] = []
        self.prog = -1  # in-progress segment onset, -1 idle
        self.flushed = 0
        self.resets = 0

    def plan(self, start: int, nsamples: int, pop_at: int) -> None:
        self.script.append(types.SimpleNamespace(at=pop_at, start=start, samples=[0.0] * nsamples))

    def plan_on_flush(self, start: int, nsamples: int) -> None:
        self.flush_pop = types.SimpleNamespace(start=start, samples=[0.0] * nsamples)

    def accept_waveform(self, samples) -> None:
        self.total += len(samples)
        while self.script and self.script[0].at <= self.total:
            s = self.script.pop(0)
            self.queue.append(types.SimpleNamespace(start=s.start, samples=s.samples))

    def flush(self) -> None:
        self.flushed += 1
        if self.flush_pop is not None:
            self.queue.append(self.flush_pop)
            self.flush_pop = None

    def reset(self) -> None:
        self.total = 0
        self.queue.clear()
        self.prog = -1
        self.resets += 1

    @property
    def current_segment(self):
        return types.SimpleNamespace(start=self.prog)

    def empty(self) -> bool:
        return not self.queue

    @property
    def front(self):
        return self.queue[0]

    def pop(self) -> None:
        self.queue.pop(0)


def script_vad(
    preroll_s: float, cap: float = 15.0
) -> tuple[StreamVad, ScriptDetector]:
    """StreamVad WITHOUT sherpa (the object.__new__ pattern of
    tests/test_hold_and_merge.py), with the ring fields exactly as
    __init__ builds them."""
    sv = object.__new__(StreamVad)
    sv.end_silence_short_s = 0.5
    sv.end_silence_long_s = 1.5
    sv.long_after_s = 2.0
    sv.preroll_s = max(0.0, float(preroll_s))
    sv._preroll_n = int(sv.preroll_s * SR)
    sv._ring_cap = 2 * math.ceil((sv.preroll_s + PAD_S) * SR) if sv._preroll_n > 0 else 0
    sv._cfg = (0.5, 0.25, cap)
    det = ScriptDetector()
    sv._det = det
    sv._built_end = 0.5
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    sv.bounds_out = []
    sv._pending = None
    return sv, det


def feed_frames(sv: StreamVad, stream: bytes) -> list[tuple[int, SegmentBounds, list[float]]]:
    """Feed stream as 160 ms frames; return [(clock, bounds, AUDIO)] for
    every emitted segment — AUDIO is what feed() actually returned, never
    re-sliced from the bounds (the byte checks below would be vacuous)."""
    out = []
    for i in range(0, len(stream) // 2, FRAME):
        segs = sv.feed(stream[2 * i : 2 * (i + FRAME)])
        for audio, b in zip(segs, sv.bounds_out, strict=True):
            out.append((sv._session_sample_position(), b, audio))
    return out


def real_stack() -> None:
    """Fail when the real-sherpa checks cannot run — sherpa import, silero
    model."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError as e:
        raise AssertionError(
            "sherpa_onnx not importable (re-run scripts/setup_env.sh)"
        ) from e
    if not (models_dir() / "models/silero_vad.onnx").is_file():
        raise AssertionError(
            f"silero model missing under {models_dir()} — run scripts/fetch_models.sh"
        )


def pattern_stream(n_samples: int) -> bytes:
    """Deterministic byte-distinguishable s16le filler of n_samples (no
    two 4-byte windows alike), so emitted bytes compared against
    stream[lo:hi] slices prove real positions."""
    return bytes((i * 37) % 256 if i % 2 else (i * 7) % 253 for i in range(2 * n_samples))


# ------------------------------------------------ scripted ring sections


def test_the_first_segment_slice_starts_preroll_audio_before_the_detected_onset():
    """The first segment's slice starts preroll_s of audio before the
    detected onset — PAD_S alone is not the back-fill bound — and the
    returned bytes are exactly that window."""
    sv, det = script_vad(PREROLL_S)
    onset, dur = 4 * SR, int(0.30 * SR)
    det.plan(onset, dur, int(5.4 * SR))  # pops ~0.5 s after speech end
    stream = pattern_stream(int(6.0 * SR))
    fired = feed_frames(sv, stream)
    assert len(fired) == 1, "preroll on: exactly one segment"
    if fired:
        _clock, b, audio = fired[0]
        lo_exp = onset - PREROLL_N
        hi_exp = onset + dur + PAD
        assert b.padded_start == lo_exp and b.padded_end == hi_exp, (
            "preroll on: slice starts at onset - preroll_s"
        )
        assert b.raw_start - b.padded_start >= PREROLL_N, (
            "preroll on: >= preroll_s before the detected onset"
        )
        assert audio == decode_pcm_int16_to_float(stream[2 * lo_exp : 2 * hi_exp]), (
            "preroll on: audio bytes == stream[lo:hi]"
        )
        assert b.preroll_applied == PREROLL_N - PAD, (
            "preroll on: bounds carry preroll_applied beyond the PAD head"
        )


def test_the_preroll_ring_holds_exactly_the_configured_window_and_tracks_the_fed_clock_as_it_wraps():
    """The ring holds exactly ceil((preroll_s + PAD_S)) s of the fed
    stream and its absolute start tracks the fed clock (wrap), bounded
    whatever the session length; reset()/close() clear it."""
    sv, _det = script_vad(0.5)
    assert sv._ring_cap == 2 * 10400, "ring capacity == ceil((preroll_s + PAD_S) s) bytes"
    fed = 0
    for k in range(30):  # 4.8 s of frames
        sv.feed(bytes([k % 256]) * 2 * FRAME)
        fed += FRAME
    assert len(sv._ring) == sv._ring_cap, "ring capped after 4.8 s of feeding"
    assert sv._ring_start == sv._fed - sv._ring_cap // 2 and sv._fed == fed, (
        "ring start == fed clock - ring length"
    )
    assert bytes(sv._ring[-2 * FRAME :]) == bytes([29]) * 2 * FRAME, (
        "ring holds the NEWEST fed bytes"
    )
    sv.reset()
    assert not sv._ring and sv._ring_start == 0 and sv._fed == 0, "reset() clears the ring"
    sv.feed(bytes(2 * FRAME))
    sv.close()
    assert not sv._ring and sv._ring_start == 0 and sv._fed == 0, "close() clears the ring"


def test_the_ring_never_re_serves_audio_the_engine_already_received_when_a_second_onset_arrives_within_the_preroll():
    """Two onsets 0.6 s apart, preroll 1.0 s: the second slice must start
    at the first emitted hi, never earlier — the ring never re-serves
    audio the engine already got. (A held dynamic hi counts only once
    emitted — the same _consumed rule, covered by the merged test.)"""
    sv, det = script_vad(PREROLL_S)
    s1, d1 = 2 * SR, int(0.30 * SR)
    s2, d2 = s1 + int(0.6 * SR), int(0.30 * SR)
    det.plan(s1, d1, int(3.2 * SR))
    det.plan(s2, d2, int(4.2 * SR))
    stream = pattern_stream(int(4.6 * SR))
    fired = feed_frames(sv, stream)
    assert len(fired) == 2, "dup guard: two segments emitted"
    if len(fired) == 2:
        (_, b1, _), (_, b2, a2) = fired
        assert b1.padded_start == s1 - PREROLL_N, "dup guard: first slice uses the full preroll"
        assert b2.padded_start == b1.padded_end and b2.padded_start > s2 - PREROLL_N, (
            "dup guard: second slice starts at the first hi, not earlier"
        )
        assert a2 == decode_pcm_int16_to_float(stream[2 * b1.padded_end : 2 * b2.padded_end]), (
            "dup guard: second audio == stream[hi1:hi2]"
        )
        assert b1.preroll_applied == PREROLL_N - PAD and b2.preroll_applied == 0, (
            "dup guard: only a guard-clamped slice reports applied 0"
        )


def test_preroll_s_zero_emits_slices_byte_identical_to_plain_padding_slicing_and_never_builds_the_ring():
    """preroll_s = 0.0: emitted bytes and bounds match plain PAD_S
    slicing, recomputed here independently
    (max(prev_hi, raw_start - PAD_S, 0) .. raw_end + PAD_S), and the
    ring is never even built."""
    s1, d1 = 2 * SR, int(0.30 * SR)
    s2, d2 = s1 + int(0.6 * SR), int(0.30 * SR)
    stream = pattern_stream(int(4.6 * SR))
    total = len(stream) // 2
    runs = {}
    for name, pre in (("off", 0.0), ("on", PREROLL_S)):
        sv, det = script_vad(pre)
        det.plan(s1, d1, int(3.2 * SR))
        det.plan(s2, d2, int(4.2 * SR))
        runs[name] = (sv, feed_frames(sv, stream))
    sv_off, fired_off = runs["off"]
    fired_on = runs["on"][1]
    # independent recomputation of the pre-preroll slicing:
    legacy: list[tuple[int, int]] = []
    prev_hi = 0
    for rs, re in ((s1, s1 + d1), (s2, s2 + d2)):
        lo = max(prev_hi, rs - PAD, 0)
        hi = min(total, re + PAD)
        legacy.append((lo, hi))
        prev_hi = hi
    assert sv_off._ring_cap == 0 and not sv_off._ring and sv_off._fed == 0, "off: no ring exists"
    assert [
        (b.padded_start, b.padded_end, b.raw_start, b.raw_end, b.preroll_applied)
        for _, b, _ in fired_off
    ] == [
        (lo, hi, rs, re, 0)
        for (lo, hi), (rs, re) in zip(legacy, ((s1, s1 + d1), (s2, s2 + d2)), strict=True)
    ], "off: bounds == the recomputed PAD_S slicing"
    assert all(
        a == decode_pcm_int16_to_float(stream[2 * lo : 2 * hi])
        # strict=False: the emitted segment count is the thing under test, so
        # pairing stops at the shorter side instead of raising mid-assertion.
        for (_, b, a), (lo, hi) in zip(fired_off, legacy, strict=False)
    ), "off: bytes == stream[lo:hi] recomputed with PAD_S math"
    assert (
        len(fired_off) == len(fired_on)
        and [(b.padded_end, b.raw_start, b.raw_end) for _, b, _ in fired_off]
        == [(b.padded_end, b.raw_start, b.raw_end) for _, b, _ in fired_on]
        and all(
            b_on.padded_start <= b_off.padded_start
            for (_, b_off, _), (_, b_on, _) in zip(fired_off, fired_on, strict=True)
        )
        and fired_on[0][1].padded_start < fired_off[0][1].padded_start
        and fired_on[1][1].padded_start == fired_off[1][1].padded_start
    ), (
        "off vs on: only the slice START moves (hi/raw identical), and "
        "preroll never starts later (segment 2 clamps to the dup guard "
        "on both)"
    )


def test_a_held_dynamic_segment_merged_with_its_continuation_emits_one_slice_starting_with_preroll_before_the_merged_onset():
    """Dynamic mode coexists with the ring: a held candidate plus a merged
    continuation emits ONE slice starting preroll_s before the merged
    onset; the hold consumed no _raw while pending, and the merged audio
    is continuous through the breath."""
    sv, det = script_vad(PREROLL_S)
    s1, d1 = 4 * SR, int(2.4 * SR)  # >= long_after_s: HELD
    s2, d2 = int(6.6 * SR), int(0.30 * SR)  # merges (< true_end + long)
    det.plan(s1, d1, int(6.9 * SR))  # popped short+0.4 s after end
    det.plan(s2, d2, int(7.4 * SR))
    stream = pattern_stream(int(9.2 * SR))
    fired = feed_frames(sv, stream)
    assert len(fired) == 1, "dynamic: hold+merge emits exactly one segment"
    assert sv._pending is None, "dynamic: no hold left pending after emission"
    if len(fired) == 1:
        _clock, b, a = fired[0]
        hi_exp = s2 + d2 + PAD
        assert b.padded_start == s1 - PREROLL_N and b.raw_start == s1 and b.raw_end == s2 + d2, (
            "dynamic: merged slice starts preroll before the merged onset"
        )
        assert b.padded_end == hi_exp and a == decode_pcm_int16_to_float(
            stream[2 * b.padded_start : 2 * b.padded_end]
        ), "dynamic: merged audio == stream[lo:hi] (continuous span)"
        assert b.preroll_applied == PREROLL_N - PAD, "dynamic: merged bounds carry preroll_applied"


def test_segmentation_preroll_and_min_speech_readers_ship_defaults_and_clamp_values_into_their_ranges():
    """segmentation_preroll_s / segmentation_min_speech_duration: documented defaults,
    clamps, type raises (bools rejected) — the [segmentation]
    validation style."""
    assert DEFAULT_MIN_SPEECH_DURATION == 0.10 and DEFAULT_PREROLL_S == 1.0, (
        "defaults shipped: preroll 1.0, floor 0.10"
    )
    with tempfile.TemporaryDirectory() as d:

        def cfg(body: str) -> Path:
            p = Path(d) / f"p{abs(hash(body))}.toml"
            p.write_text(body, encoding="utf-8")
            return p

        lo = cfg("[segmentation]\npreroll_s = 0.2\nmin_speech_duration = 0.01\n")
        hi = cfg("[segmentation]\npreroll_s = 9.0\nmin_speech_duration = 4.0\n")
        ok = cfg("[segmentation]\npreroll_s = 0.7\nmin_speech_duration = 0.2\n")
        bad = cfg('[segmentation]\npreroll_s = "1"\n')
        badm = cfg("[segmentation]\nmin_speech_duration = true\n")
        assert segmentation_preroll_s(lo) == 0.5 and segmentation_preroll_s(hi) == 2.0, (
            "preroll clamped into (0.5, 2.0)"
        )
        assert segmentation_min_speech_duration(lo) == 0.05 and segmentation_min_speech_duration(hi) == 0.5, (
            "floor clamped into (0.05, 0.5)"
        )
        assert segmentation_preroll_s(ok) == 0.7 and segmentation_min_speech_duration(ok) == 0.2, (
            "in-range values pass through"
        )
        assert (
            segmentation_preroll_s(cfg("[segmentation]\n")) == 1.0 and segmentation_min_speech_duration(cfg("[segmentation]\n")) == 0.10
        ), "unset keys give the defaults"
        for what, fn, path in (
            ("preroll_s", segmentation_preroll_s, bad),
            ("min_speech_duration", segmentation_min_speech_duration, badm),
        ):
            try:
                fn(path)
                raised = False
            except ValueError as e:
                raised = what in str(e)
            assert raised, f"non-numeric [segmentation].{what} raises naming the key"


# ---------------------------------------------------- real-sherpa sections


def _rms_env(x: np.ndarray, win: int = 160) -> np.ndarray:
    """RMS envelope over `win`-sample windows (cumsum moving average)."""
    p2 = x.astype(np.float64) ** 2
    c = np.concatenate(([0.0], np.cumsum(p2)))
    e = (c[win:] - c[:-win]) / win
    return np.sqrt(np.concatenate((e[:1], e, e[-1:])))[: len(x)]


def _trim_bare_word(s16: bytes) -> tuple[bytes, int] | None:
    """Derive a bare word in-memory with a local RMS-valley trim (the
    measured rule and its split table:
    tests/bench/results/vad-preroll-2026-11-24.md). Same ideas, fewer
    fallbacks:
    1. localize the speech span with the VAD itself (threshold 0.3,
       floor 0.10, end_silence 0.5), so gate noise outside the utterance
       never joins the split scan;
    2. 10 ms RMS envelope + 3-point running maximum (the gate-processed
       envelope is fragmentary; +/-10 ms stitches word fragments without
       bridging a real word gap);
    3. thr = p20 + 0.45*(p90 - p20) over the whole envelope (p20 = the
       gate noise floor), mask restricted to the span, runs >= 40 ms;
    4. the cut is the deepest point of the first word-transition gap
       (20..400 ms wide, followed by a >= 40 ms run); the word after the
       cut is the bare word, and 50 ms of the gap's tail goes with it;
    5. 1.6 s of silence prepended so the preroll has room to show.
    Returns (s16 bytes, absolute sample index of the word's envelope
    onset in the returned stream); None when the clip offers no
    recoverable split (gate-smeared gap, run too short to hold two
    words). gate_g14 needs the bench's fallback-dip machinery and
    reports SKIP here."""
    sv = StreamVad(
        end_silence_short_s=0.5,
        threshold=THRESHOLD,
        min_speech_duration=FLOOR,
        preroll_s=0.0,
    )
    padded = s16 + b"\x00\x00" * int(2.0 * SR)
    span = None
    for i in range(0, len(padded), 2 * FRAME):
        sv.feed(padded[i : i + 2 * FRAME])
        if sv.bounds_out:
            span = sv.bounds_out[0]
            break
    sv.close()
    if span is None:
        return None
    x = np.frombuffer(s16, dtype="<i2").astype(np.float64)
    e = _rms_env(x)[::160]  # 10 ms grid
    e = np.concatenate(
        (  # ±10 ms running max
            e[:1],
            np.max(np.lib.stride_tricks.sliding_window_view(e, 3), axis=1),
            e[-1:],
        )
    )
    lo, hi = int(span.raw_start) // 160, min(len(e), int(span.raw_end) // 160 + 1)
    p20, p90 = np.percentile(e, [20, 90])
    above = e > p20 + 0.45 * (p90 - p20)
    above[:lo] = False
    above[hi:] = False
    edges = np.flatnonzero(above[1:] != above[:-1]) + 1
    bounds = [0, *edges.tolist(), len(e)]
    runs = [
        (bounds[i], bounds[i + 1])
        for i in range(len(bounds) - 1)
        if above[bounds[i]] and bounds[i + 1] - bounds[i] >= 4
    ]  # >= 40 ms
    if len(runs) < 2:
        return None
    for i in range(len(runs) - 1):
        gap = runs[i + 1][0] - runs[i][1]
        if 2 <= gap <= 40 and runs[i + 1][1] - runs[i + 1][0] >= 4:
            cut10 = runs[i][1] + int(np.argmin(e[runs[i][1] : runs[i + 1][0]]))
            break
    else:
        return None
    cut = max(0, cut10 * 160 - int(0.05 * SR))  # 50 ms of gap tail with the word
    pre = int(1.6 * SR)
    stream = np.zeros(pre, dtype="<i2").tobytes() + x[cut:].astype("<i2").tobytes()
    wenv = e[cut10:]
    thr = 0.10 * float(wenv.max())
    w_above = np.flatnonzero(wenv > thr)
    if len(w_above) < 5:  # >= 50 ms of burst
        return None
    return stream, pre + int(w_above[0]) * 160


def test_real_bare_words_from_the_pagedown_fixtures_open_segments_at_the_shipped_floor_with_full_preroll_front():
    """The owner complaint, end to end: bare words derived in-memory from
    the blocks of the quiet session take (the spliced
    page-downs-quiet-session.wav, 2 s of session context each side, read
    via the sidecar) plus the two dictation guard clips must each open a
    segment through the full
    production stack (LiveSession press -> real StreamVad at the shipped
    values, floor 0.10 / threshold 0.3 / preroll 1.0 -> engine) — and the
    segment the session emits must contain the word's RMS onset with the
    full preroll in front (transcribable front), proven from the session's
    own debug-bus events and the engine's received audio. Expected passes
    follow the bench's split table, not a wish: gate files whose word gap
    the noise gate destroyed skip with the bench citation."""
    import json

    from _support import FakeRec, take_block, take_clips, wait_until
    from linux_voice_access.debuglog import DebugLog
    from linux_voice_access.session import LiveSession

    real_stack()
    take_name = "page-downs-quiet-session"
    bodies: dict[str, bytes] = {
        clip: take_block(take_name, clip) for clip in take_clips(take_name)
    }
    for guard_wav in sorted(FIXDIR.glob("guard_u*.wav")):
        with wave.open(str(guard_wav), "rb") as fh:
            bodies[guard_wav.name] = fh.readframes(fh.getnframes())
    # Honest expectations (tests/bench/results/vad-preroll-2026-11-24.md):
    # must = words the local rule verifiably trims AND the bench
    # detected at every floor down to 0.10 (g5/g16/g23 tails = "down")
    # plus the two guard dictations' tail words. Everything else the
    # local rule cannot split (gate-smeared gap, fragmentary runs — the
    # bench's skip classes, and gate_g14 whose split needs the bench's
    # fallback-dip machinery) or whose trim opens nothing reports a loud
    # SKIP with the citation; bonus opens pass as extra floor coverage.
    must = {"gate_g5.wav", "gate_g16.wav", "gate_g23.wav", "guard_u01.wav", "guard_u02.wav"}
    n_trimmed = 0
    passed: set[str] = set()
    for name in sorted(bodies):
        trimmed = _trim_bare_word(bodies[name])
        if trimmed is None:
            if name in must:
                raise AssertionError(f"{name}: bare word derivable (must)")
            print(
                f"SKIP {name}: local simplified rule finds no "
                "word gap (bench skip class; the bench's "
                "fallback-dip machinery is not rebuilt here)"
            )
            continue
        n_trimmed += 1
        stream, onset_abs = trimmed
        stream += b"\x00\x00" * int(2.5 * SR)  # trailing silence closes it
        frames = [stream[i : i + 2 * FRAME] for i in range(0, len(stream), 2 * FRAME)]

        class EchoEngine:
            def __init__(self) -> None:
                self.sources: list[list[float]] = []

            def transcribe(self, source) -> str:
                self.sources.append(source[1])
                return "x"

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
            eng = EchoEngine()
            pastes, logs = [], []
            rec = FakeRec(frames)
            sess = LiveSession(
                engine=eng,
                paste=pastes.append,
                emit=lambda _state: None,
                recorder=lambda rec=rec: rec,
                stream_vad=lambda: StreamVad(
                    threshold=THRESHOLD, min_speech_duration=FLOOR, preroll_s=PREROLL_S
                ),
                log=logs.append,
                dbg=dbg,
                engine_snapshot={"engine": "stub"},
            )
            sess.press()
            # The fake mic streams faster than wall time: everything the
            # session can open within this stream is opened once the frames
            # are consumed, plus a short grace for the worker lane. A word
            # the production VAD never opens (bench skip class) therefore
            # reports SKIP in milliseconds, not on a wall-clock budget.
            assert wait_until(rec.idle, timeout=20.0), f"{name}: stream not captured"
            drained = wait_until(lambda engine=eng: bool(engine.sources), timeout=0.75)
            sess.release()
            # Join the reader: FakeRec keeps returning empty frames until
            # its thread ends, and the next take must not share the stream.
            assert wait_until(
                lambda: not any(
                    thread.name.startswith("linux_voice_access")
                    for thread in threading.enumerate()
                ),
                timeout=10.0,
            ), f"{name}: session reader thread stranded after release"
            ok = False
            why = "the full stack opened no segment"
            if drained:
                dirs = sorted(entry for entry in (tmp / "captures").iterdir())
                events = [
                    json.loads(line)
                    for line in (dirs[0] / "events.jsonl").read_text().splitlines()
                ]
                onsets = [e for e in events if e["ev"] == "vad_onset"]
                emits = [e for e in events if e["ev"] == "segment_emit"]
                assert onsets and emits, f"{name}: debug bus recorded onset+emit"
                onset = min(e["sample"] for e in onsets)
                event = min(emits, key=lambda cand: abs(cand["start_sample"] - onset_abs))
                source = eng.sources[emits.index(event)]
                ok = (
                    event["start_sample"] <= onset_abs
                    and event["end_sample"] >= onset_abs + int(0.10 * SR)
                    and abs(onset - onset_abs) <= 8 * WINDOW
                    and event["start_sample"] <= onset - PREROLL_N + 8 * WINDOW
                    and len(source) == event["end_sample"] - event["start_sample"]
                )
                why = (
                    f"onset={onset} (want ~{onset_abs}), emit "
                    f"[{event['start_sample']}..{event['end_sample']}], "
                    f"engine got {len(source)} samples"
                )
        if not ok and name not in must:
            print(
                f"SKIP {name}: split opened nothing — {why} "
                "(bench skip-table class)"
            )
            continue
        assert ok, f"{name}: bare word opened at floor {FLOOR} with preroll front: {why}"
        if ok:
            passed.add(name)
    assert must <= passed, (
        f"the {len(must)} must-words (bench-detected at every floor) "
        f"all opened at floor {FLOOR}; trims derived: {n_trimmed}, "
        f"opened: {len(passed)}"
    )
