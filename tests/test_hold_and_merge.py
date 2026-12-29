#!/usr/bin/env python
"""The hold-and-merge end-silence machine, config, real sherpa.

The machine is always on: short utterances close early, long ones are held
and merged. Run: python tests/test_hold_and_merge.py (real-sherpa checks
skip without sherpa or the silero model).
"""

from __future__ import annotations

import sys
import tempfile
import types
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access.segmentation import segmentation_windows_config
from linux_voice_access.stt.engines import SAMPLE_RATE, decode_pcm_int16_to_float, models_dir
from linux_voice_access.vad import DETECT_LAG, PAD_S, StreamVad


SR = SAMPLE_RATE
PAD = int(PAD_S * SAMPLE_RATE)
FRAME = int(0.16 * SAMPLE_RATE)  # recorder-shaped 160 ms frames


class ScriptDetector:
    """Deterministic stand-in for sherpa's detector (the front/empty/pop/
    accept_waveform/flush/reset shape plus current_segment — the real
    sherpa_onnx 2.0.1 attribute the hold-release gate reads: an always-
    present segment object whose .start is the in-progress onset, -1 while
    idle). plan() arms a segment to enter the queue once the sample clock
    reaches pop_at — sherpa's 'min_silence after speech end' as an explicit
    clock rule. prog is the test's hand on current_segment.start."""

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


def dyn(
    short=0.5, long_s=1.5, after=2.0, cap=15.0
) -> tuple[StreamVad, ScriptDetector]:
    """StreamVad WITHOUT sherpa (the hold machine is the subject; the
    object.__new__ shape is test_live.py's established pattern."""
    sv = object.__new__(StreamVad)
    sv.end_silence_short_s = short
    sv.end_silence_long_s = long_s
    sv.long_after_s = after
    sv._cfg = (0.5, 0.25, cap)
    det = ScriptDetector()
    sv._det = det
    sv._built_end = short
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv.preroll_s = 0.0  # preroll OFF: these checks pin plain
    sv._preroll_n = 0  # PAD_S slicing
    sv._ring_cap = 0
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    sv.bounds_out = []
    sv._pending = None
    return sv, det


def feeds(sv: StreamVad, total_samples: int) -> list[tuple[int, list]]:
    """Feed SAMPLE-rate-shaped 160 ms frames up to total_samples accepted;
    return [(clock_at_frame, bounds)] for every frame that emitted."""
    out = []
    for _ in range(0, total_samples, FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            out.append((sv._session_sample_position(), list(sv.bounds_out)))
    return out


def wav_body(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def real_stack() -> None:
    """Fail when the real-sherpa checks cannot run — sherpa import, silero
    model. The repo-owned fixtures are asserted by the checks themselves."""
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


def _seg_audio(sv: StreamVad, stream: bytes, lo: int, hi: int) -> list[float]:
    return decode_pcm_int16_to_float(stream[2 * lo : 2 * hi])


def test_speech_shorter_than_the_long_floor_emits_at_the_short_end_silence_delay():
    """Speech < long_after_s emits ~end_silence_short_s after
    end-of-speech — one segment, honest bounds, audio sliced straight from the stream."""
    sv, det = dyn()
    start, nsamp = SR, int(0.8 * SR)  # 1.0 s .. 1.8 s speech
    true_end = start + nsamp
    det.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))  # pops `short` after end
    fired = feeds(sv, int(7.0 * SR))
    assert len(fired) == 1, "short speech: exactly one emission"
    clock, bounds = fired[0]
    delay = clock - true_end
    assert int(0.5 * SR) <= delay <= int(0.5 * SR) + 2 * FRAME, (
        "short speech: emit delay ~end_silence_short_s (>=short, <=short+2 frames)"
    )
    b = bounds[0]
    assert len(bounds) == 1 and b.raw_start == start and b.raw_end == true_end, (
        "short speech: bounds = the sherpa span, bounds_out parallel"
    )
    sv2, det2 = dyn()
    det2.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))
    raw = bytes((i * 37 + 11) % 256 for i in range(2 * int(7.0 * SR)))
    segs = []
    for i in range(0, len(raw), 2 * FRAME):
        segs += sv2.feed(raw[i : i + 2 * FRAME])
    assert (
        len(segs) == 1
        and segs[0] == _seg_audio(sv2, raw, start - PAD, true_end + PAD)
        and sv2._consumed == true_end + PAD
    ), "short speech: emitted audio = [start-PAD, true_end+PAD] continuous slice"


def test_long_speech_is_held_without_emission_and_emits_at_the_long_end_silence_delay():
    """Speech >= long_after_s is HELD — popped with nothing
    emitted, raw audio NOT consumed — then emitted ~end_silence_long_s
    after end-of-speech by the sample clock alone."""
    sv, det = dyn()
    start, nsamp = SR, int(3.0 * SR)
    true_end = start + nsamp
    det.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))
    pop_frame = -(-det.script[0].at // FRAME) * FRAME  # first frame >= pop_at
    fired = []
    for _ in range(0, pop_frame + FRAME, FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    assert (
        not fired
        and sv._pending is not None
        and sv._consumed == 0
        and len(sv._raw) == sv._session_sample_position() * 2
        and sv._session_sample_position() >= pop_frame
    ), "long speech: the pop holds — no emission, no raw consumed"
    for _ in range(pop_frame + FRAME, int(7.5 * SR), FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    assert len(fired) == 1, "long speech: emitted once, on the clock alone"
    clock, bounds = fired[0]
    assert (
        int(1.5 * SR) + DETECT_LAG <= clock - true_end <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME
    ), "long speech: emit delay ~end_silence_long_s + detection lag"
    assert bounds[0].raw_start == start and bounds[0].raw_end == true_end and sv._pending is None, (
        "long speech: bounds honest, pending cleared"
    )


def test_a_continuation_inside_the_merge_window_merges_into_one_continuous_slice_and_rearms_the_deadline():
    """While held, a pop whose onset starts before
    held_true_end + end_silence_long_s merges; the merged span is ONE
    continuous slice of the raw stream (the gap audio is real audio, not
    stitched) and the deadline re-arms at the merged end."""
    sv, det = dyn()
    a_start, a_ns = SR, int(3.0 * SR)
    a_end = a_start + a_ns  # pop at +0.5 s -> hold
    b_start = a_end + int(0.4 * SR)  # onset < a_end + 1.5 s
    b_ns, b_end = int(0.4 * SR), a_end + int(0.4 * SR) + int(0.4 * SR)
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_end + int(0.5 * SR))  # pops before the deadline
    raw = bytes((i * 41 + 7) % 256 for i in range(2 * int(7.5 * SR)))
    fired = []
    for i in range(0, len(raw), 2 * FRAME):
        segs = sv.feed(raw[i : i + 2 * FRAME])
        if segs:
            fired.append((sv._session_sample_position(), segs, list(sv.bounds_out)))
    assert len(fired) == 1, "merge: one emission for the merged span"
    clock, segs, bounds = fired[0]
    assert len(bounds) == 1 and bounds[0].raw_start == a_start and bounds[0].raw_end == b_end, (
        "merge: bounds span first onset .. merged end, one SegmentBounds"
    )
    assert len(segs) == 1 and segs[0] == _seg_audio(sv, raw, a_start - PAD, b_end + PAD), (
        "merge: audio is the continuous slice across the gap"
    )
    assert int(1.5 * SR) + DETECT_LAG <= clock - b_end <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME, (
        "merge: deadline re-armed — emitted ~long+lag after the LATER end"
    )


def test_the_merge_deadline_waits_for_an_in_progress_utterance_inside_the_merge_window():
    """The merge rule must survive its own deadline: when the clock passes
    flush_at an in-progress utterance (onset inside the merge window) has
    not popped yet — emitting now would split the sentence. The release
    gate (current_segment) holds the emission, and the utterance merges
    when it finally pops."""
    sv, det = dyn()
    a_start, a_ns = SR, int(3.0 * SR)
    a_end = a_start + a_ns
    b_start = a_end + int(0.4 * SR)  # inside the merge window
    b_ns = int(2.0 * SR)
    b_end = b_start + b_ns
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_end + int(0.5 * SR))  # pops AFTER the deadline
    fired = []
    for i in range(0, int(9.0 * SR), FRAME):
        fed = i + FRAME
        # sherpa opens the in-progress segment at the detection onset and
        # closes it when the segment is pushed — i.e. current_segment.start
        # covers [onset, pop surfacing)
        det.prog = b_start if (fed > b_start - 2 * 512 and i < b_end + int(0.5 * SR)) else -1
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    assert all(c < a_end + int(1.5 * SR) or c >= b_end + int(0.5 * SR) for c, _ in fired), (
        "defer: nothing emitted between the deadline and the late pop"
    )
    assert len(fired) == 1 and sv._pending is None and len(fired[0][1]) == 1, (
        "defer: merged emission once the in-progress speech popped"
    )
    if fired and fired[0][1]:
        clock, bounds = fired[0]
        assert (
            bounds[0].raw_start == a_start
            and bounds[0].raw_end == b_end
            and int(1.5 * SR) + DETECT_LAG
            <= clock - b_end
            <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME
        ), "defer: emission spans onset..late end, delay ~long+lag from the late end"
    else:
        raise AssertionError("defer: emission spans onset..late end, delay ~long from the late end")


def test_speech_outside_the_merge_window_does_not_delay_the_pending_emission():
    """Latency floor of the gate: an in-progress segment whose onset is
    outside the merge window (and the 2*WINDOW gate band) must NOT hold
    the deadline — the pending emission lands one pop-cycle after its own
    hold was armed, not whenever the unrelated utterance finishes."""
    sv, det = dyn(long_s=0.4)
    a_start, a_ns = SR, int(2.2 * SR)
    a_end = a_start + a_ns
    w = a_end + int(0.4 * SR)  # merge window edge
    b_start = w + int(1.0 * SR)  # clearly outside
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, int(2.0 * SR), pop_at=b_start + int(2.5 * SR))
    fired = []
    for i in range(0, int(7.0 * SR), FRAME):
        fed = i + FRAME
        det.prog = b_start if fed > b_start - 2 * 512 else -1
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    assert (
        len(fired) >= 1
        and fired[0][1][0].raw_end == a_end
        and fired[0][0] <= a_end + int(0.5 * SR) + DETECT_LAG + 2 * FRAME
    ), "no tax: hold released on schedule despite out-of-window speech"


def test_a_pop_that_cannot_merge_emits_the_held_segment_first_in_the_same_feed():
    """A pop that cannot merge (onset >= held_true_end + long)
    must emit the held segment BEFORE anything else in the same feed, then
    be classified on its own — no audio reorder, no lost hold. Reached via
    the gate's 2*WINDOW deferral band: the in-progress onset sits just past
    the merge window, so the deadline waits for its pop, which then turns
    out not to merge."""
    sv, det = dyn(long_s=0.4)  # narrow merge window
    a_start, a_ns = SR, int(2.2 * SR)
    a_end = a_start + a_ns
    w = a_end + int(0.4 * SR)  # merge window edge
    b_start = w + 512  # in the gate band, past w
    b_ns = int(0.2 * SR)
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_start + b_ns + int(0.5 * SR))
    fired = []
    for i in range(0, int(7.0 * SR), FRAME):
        fed = i + FRAME
        det.prog = b_start if fed > b_start - 2 * 512 else -1
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    same_feed = [f for f in fired if len(f[1]) == 2]
    assert (
        len(same_feed) == 1
        and same_feed[0][1][0].raw_start == a_start
        and same_feed[0][1][0].raw_end == a_end
        and same_feed[0][1][1].raw_start == b_start
    ), "no-merge: both segments emitted, the held one first in the same feed"


def test_a_merged_span_reaching_the_max_duration_flushes_before_the_re_armed_deadline():
    """The merged span reaching max_speech_duration flushes
    immediately — before the re-armed deadline, still one continuous
    segment ending at the merged true_end."""
    sv, det = dyn(cap=1.0)
    a_start, a_ns = SR, int(2.2 * SR)
    a_end = a_start + a_ns
    b_start, b_ns = a_end + int(0.2 * SR), int(0.4 * SR)
    b_end = b_start + b_ns
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_end + int(0.5 * SR))
    fired = feeds(sv, int(8.0 * SR))
    assert len(fired) == 1 and fired[0][0] < b_end + int(1.5 * SR), (
        "cap: flush exactly at the merging pop (deadline not reached yet)"
    )
    assert (
        fired
        and len(fired[0][1]) == 1
        and fired[0][1][0].raw_start == a_start
        and fired[0][1][0].raw_end == b_end
        and sv._pending is None
    ), "cap: one merged segment spanning to the merging pop's end"


def test_release_flushes_the_held_segment_merged_with_the_tail_as_one_emission():
    """flush() emits the held segment FIRST, merged with the
    sherpa flush tail (release mid-sentence = one emission), and a tail
    that surfaces at flush is never held — the session is over."""
    sv, det = dyn()
    a_start, a_ns = SR, int(3.0 * SR)
    a_end = a_start + a_ns
    t_start, t_ns = a_end + int(1.0 * SR), int(2.0 * SR)
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan_on_flush(t_start, t_ns)
    fired = []
    for i in range(0, int(7.0 * SR), FRAME):
        fed = i + FRAME
        # the tail utterance is in progress when the release would come due:
        # the gate must keep the hold alive until flush() resolves it
        det.prog = t_start if fed > t_start - 2 * 512 else -1
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            fired.append(list(sv.bounds_out))
    assert not fired, "flush: the hold survives the deferral until release"
    tail = sv.flush()
    assert (
        len(tail) > 0
        and len(sv.bounds_out) == 1
        and sv._pending is None
        and sv.bounds_out[0].raw_start == a_start
        and sv.bounds_out[0].raw_end == t_start + t_ns
    ), "flush: held+tail come out as ONE emission, pending cleared"
    sv2, det2 = dyn()
    det2.plan_on_flush(SR, int(3.0 * SR))  # long tail, no hold
    segs2 = feeds(sv2, int(2.5 * SR))
    tail2 = sv2.flush()
    assert not segs2 and len(sv2.bounds_out) == 1 and len(tail2) > 0 and sv2._pending is None, (
        "flush: a long tail without a hold emits at flush, never re-held"
    )


def test_closing_the_session_drops_the_pending_hold_and_the_raw_state():
    sv, det = dyn()
    det.plan(SR, int(3.0 * SR), pop_at=SR + int(3.5 * SR))
    feeds(sv, int(5.0 * SR))
    assert sv._pending is not None, "close precondition: a hold is pending"
    sv.close()
    assert sv._pending is None and not sv._raw and sv._consumed == 0 and det.resets >= 1, (
        "close: hold dropped with the session, raw state gone"
    )


def test_reset_clears_the_hold_the_sample_clock_the_queue_and_the_detector_state():
    sv, det = dyn()
    det.plan(SR, int(3.0 * SR), pop_at=SR + int(3.5 * SR))
    feeds(sv, int(5.0 * SR))
    det.plan(SR + int(6.0 * SR), int(3.0 * SR), pop_at=SR + int(10.0 * SR))
    det.prog = SR + int(6.0 * SR)
    sv.reset()
    assert (
        sv._pending is None
        and sv._session_sample_position() == 0
        and sv._consumed == 0
        and not sv._raw
        and not det.queue
        and det.prog == -1
    ), "reset: hold, clock, queue and detector segment state cleared"
    assert det.resets == 1 and sv._built_end == sv.end_silence_short_s, (
        "reset: same warm detector (built_end == short, no rebuild path)"
    )


def write_segmentation_toml(directory: str, name: str, body: str) -> Path:
    path = Path(directory) / name
    path.write_text(body, encoding="utf-8")
    return path


def check_segmentation_windows_raises(directory: str, name: str, body: str, needle: str) -> None:
    try:
        segmentation_windows_config(write_segmentation_toml(directory, name, body))
    except ValueError as error:
        assert needle in str(error), f"config raises on {needle}"
    else:
        raise AssertionError(f"config raises on {needle}")


def test_segmentation_windows_config_ships_the_documented_defaults_for_an_empty_segmentation_table():
    """segmentation_windows_config: documented defaults, clamps and raises; the
    daemon startup must refuse a short>=long table with exit code 2."""
    with tempfile.TemporaryDirectory() as directory:
        parsed = segmentation_windows_config(write_segmentation_toml(directory, "empty.toml", ""))
        assert parsed == (0.5, 1.5, 2.0), "config defaults: (0.5, 1.5, 2.0)"


def test_segmentation_windows_config_passes_a_fully_specified_segmentation_table_through_unchanged():
    with tempfile.TemporaryDirectory() as directory:
        parsed = segmentation_windows_config(
            write_segmentation_toml(
                directory,
                "full.toml",
                "[segmentation]\n"
                "end_silence_short_s = 0.7\nend_silence_long_s = 2.5\nlong_after_s = 3.0\n",
            )
        )
        assert parsed == (0.7, 2.5, 3.0), "config full table passes through"


def test_segmentation_windows_config_clamps_every_out_of_range_value_into_its_documented_bounds():
    with tempfile.TemporaryDirectory() as directory:
        parsed = segmentation_windows_config(
            write_segmentation_toml(
                directory,
                "clamped.toml",
                "[segmentation]\nend_silence_short_s = 0.1\nend_silence_long_s = 9.0\nlong_after_s = 0.2\n",
            )
        )
        assert parsed == (0.3, 3.0, 0.5), (
            "config clamps into (0.3..1.5), (1.0..3.0), (0.5..5.0)"
        )
        parsed = segmentation_windows_config(
            write_segmentation_toml(directory, "clamped2.toml", "[segmentation]\nlong_after_s = 40\n")
        )
        assert parsed == (0.5, 1.5, 5.0), "config clamps the long_after upper bound to 5.0"


def test_segmentation_windows_config_raises_naming_the_key_of_a_value_that_is_not_a_number():
    with tempfile.TemporaryDirectory() as directory:
        check_segmentation_windows_raises(
            directory, "bad.toml", '[segmentation]\nend_silence_long_s = "slow"\n', "end_silence_long_s"
        )
        check_segmentation_windows_raises(
            directory, "bad2.toml", '[segmentation]\nend_silence_short_s = "fast"\n', "end_silence_short_s"
        )
        check_segmentation_windows_raises(
            directory, "bad3.toml", "[segmentation]\nlong_after_s = true\n", "long_after_s"
        )


def test_segmentation_windows_config_raises_when_short_end_silence_is_not_below_long_end_silence():
    with tempfile.TemporaryDirectory() as directory:
        # clamped first, then cross-checked: 7 -> 1.5 vs 0.8 -> 1.0 contradicts
        check_segmentation_windows_raises(
            directory,
            "clampcross.toml",
            "[segmentation]\nend_silence_short_s = 7\nend_silence_long_s = 0.8\n",
            "must stay below",
        )
        check_segmentation_windows_raises(
            directory,
            "cross.toml",
            "[segmentation]\nend_silence_short_s = 2.4\nend_silence_long_s = 1.2\n",
            "must stay below",
        )


def test_daemon_startup_refuses_a_segmentation_table_whose_short_end_silence_is_not_below_the_long():
    from linux_voice_access import daemon as daemon_mod

    with tempfile.TemporaryDirectory() as directory:
        config = write_segmentation_toml(
            directory, "cross.toml", "[segmentation]\nend_silence_short_s = 2.4\nend_silence_long_s = 1.2\n"
        )
        import io
        import contextlib

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = daemon_mod.main(["--config", str(config)])
        assert (
            code == 2
            and "end_silence_short_s" in err.getvalue()
            and "end_silence_long_s" in err.getvalue()
        ), "daemon startup: short>=long refuses with exit 2 naming both keys"


# ---------------------------------------------------- real-sherpa sections


def test_real_sherpa_keeps_an_utterance_continued_after_a_short_breath_as_one_merged_emission():
    """A ~5 s dictation utterance continued by a short phrase after a ~1 s
    breath (guard_u01.wav + 1.0 s silence + the quiet session take's
    gate_g5.wav utterance, leading context pad trimmed) must stay ONE
    hold-machine emission through the full production stack: one press, one
    segment emitted (the breath merged inside the long window), one engine
    transcription, and the emitted audio one continuous raw slice across
    the breath - proven from the session's own debug-bus events and the
    segment WAV it writes."""
    import json

    from _support import FakeRec, take_utterance, wait_until
    from linux_voice_access.debuglog import DebugLog
    from linux_voice_access.session import LiveSession

    real_stack()
    root = Path(__file__).resolve().parents[1] / "tests/audio/pagedown"
    u1 = wav_body(root / "guard_u01.wav")
    g5 = take_utterance("page-downs-quiet-session", "gate_g5.wav")
    gap = bytes(int(1.0 * SR) * 2)
    stream = u1 + gap + g5 + bytes(int(2.5 * SR) * 2)
    frames = [stream[i : i + 2 * FRAME] for i in range(0, len(stream), 2 * FRAME)]

    class EchoEngine:
        def __init__(self) -> None:
            self.sizes: list[int] = []

        def transcribe(self, source) -> str:
            self.sizes.append(len(source[1]))
            return "x"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
        eng = EchoEngine()
        pastes, emitted = [], []
        sess = LiveSession(
            engine=eng,
            paste=pastes.append,
            emit=emitted.append,
            recorder=lambda: FakeRec(frames),
            stream_vad=lambda: StreamVad(
                end_silence_short_s=0.5,
                end_silence_long_s=1.5,
                long_after_s=2.0,
            ),
            dbg=dbg,
            engine_snapshot={"engine": "stub"},
        )
        sess.press()
        assert wait_until(lambda: eng.sizes, timeout=30.0), (
            "real merge: the engine received the merged segment"
        )
        sess.release()
        dirs = sorted(entry for entry in (tmp / "captures").iterdir())
        assert len(dirs) == 1, "real merge: one session dir"
        events = [
            json.loads(line)
            for line in (dirs[0] / "events.jsonl").read_text().splitlines()
        ]
        onsets = [e for e in events if e["ev"] == "vad_onset"]
        offsets = [e for e in events if e["ev"] == "vad_offset"]
        emits = [e for e in events if e["ev"] == "segment_emit"]
        assert len(emits) == 1 and len(onsets) == 1, (
            f"real merge: one emission for the whole chain "
            f"(onsets={len(onsets)} offsets={len(offsets)} emits={len(emits)})"
        )
        if len(emits) != 1:
            return
        event = emits[0]
        assert len(eng.sizes) == 1, "real merge: one engine call for the merged span"
        assert onsets[0]["sample"] >= int(1.12 * SR) - int(0.35 * SR) and (
            onsets[0]["sample"] <= int(1.12 * SR) + int(0.35 * SR)
        ), "real merge: onset at the first utterance"
        final_end = int(len(u1) // 2 + SR + 1.07 * SR)
        off = [e for e in offsets if e.get("emitted")]
        assert off and abs(off[-1]["sample"] - final_end) < int(0.35 * SR), (
            "real merge: one offset at the LAST true end (the merged tail)"
        )
        seg_bytes = _wav_bytes(dirs[0] / event["file"])
        lo, hi = event["start_sample"], event["end_sample"]
        assert event["start_sample"] <= onsets[0]["sample"] <= off[-1]["sample"] <= hi, (
            "real merge: padded emit window brackets the merged speech"
        )
        assert (
            len(seg_bytes) == 2 * (hi - lo) and seg_bytes == stream[2 * lo : 2 * hi]
        ), (
            f"real merge: emitted audio is one continuous raw slice across "
            f"the breath (file={len(seg_bytes) // 2}, window={hi - lo})"
        )
        assert pastes and pastes[-1].strip() == "x" and len(pastes) == 1, (
            f"real merge: one paste for the one emission (pastes={pastes!r})"
        )


def _wav_bytes(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wav_file:
        return wav_file.readframes(wav_file.getnframes())


