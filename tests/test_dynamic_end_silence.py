#!/usr/bin/env python
"""Dynamic end-silence: the hold-and-merge machine, config, real sherpa.

Static and dynamic must emit the same chunks within 20 ms. Run:
python tests/test_dynamic_end_silence.py (real-sherpa checks skip
without sherpa or the silero model).
"""
from __future__ import annotations

import sys
import tempfile
import types
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl.ptt import ptt_dynamic_config
from voicectl.stt.engines import SAMPLE_RATE, decode_pcm_int16_to_float, resolve_offload
from voicectl.vad import DETECT_LAG, PAD_S, StreamVad

from _support import check, summary  # noqa: E402


SR = SAMPLE_RATE
PAD = int(PAD_S * SAMPLE_RATE)
FRAME = int(0.16 * SAMPLE_RATE)          # recorder-shaped 160 ms frames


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
        self.prog = -1                 # in-progress segment onset, -1 idle
        self.flushed = 0
        self.resets = 0

    def plan(self, start: int, nsamples: int, pop_at: int) -> None:
        self.script.append(types.SimpleNamespace(
            at=pop_at, start=start, samples=[0.0] * nsamples))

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


def dyn(short=0.5, long_s=1.5, after=2.0, cap=15.0,
        dynamic=True) -> tuple[StreamVad, ScriptDetector]:
    """StreamVad WITHOUT sherpa (the hold machine is the subject; the
    object.__new__ shape is test_live.py's established pattern): static
    end_silence_s stays 1.5 so the static-path check shares this builder."""
    sv = object.__new__(StreamVad)
    sv.end_silence_s = 1.5
    sv.dynamic_end_silence = dynamic
    sv.end_silence_short_s = short
    sv.end_silence_long_s = long_s
    sv.long_after_s = after
    sv._cfg = (0.5, 0.25, cap)
    det = ScriptDetector()
    sv._det = det
    sv._built_end = short if dynamic else 1.5
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv.preroll_s = 0.0  # preroll OFF: these checks pin plain
    sv._preroll_n = 0   # PAD_S slicing
    sv._ring_cap = 0
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    sv.bounds_out = []
    sv._pending = None
    return sv, det


def feeds(sv: StreamVad, total_samples: int) -> list[tuple[int, list]]:
    """Feed SAMPLE-rate-shaped 160 ms frames up to total_samples accepted;
    return [(clock_at_frame, bounds)] for every frame that emitted."""
    out = []
    for i in range(0, total_samples, FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            out.append((sv._session_sample_position(), list(sv.bounds_out)))
    return out


def wav_body(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def real_stack() -> bool:
    """True when the real-sherpa checks can run; a loud SKIP (and False)
    only for the environment halves — sherpa import, silero model. The
    repo-owned fixtures are asserted by the checks themselves."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        print("SKIP real-sherpa checks: sherpa_onnx not importable here "
              "(re-run scripts/setup_env.sh)")
        return False
    if not (resolve_offload() / "models/silero_vad.onnx").is_file():
        print("SKIP real-sherpa checks: silero model missing under "
              f"{resolve_offload()} — run scripts/fetch_models.sh")
        return False
    return True


def _seg_audio(sv: StreamVad, stream: bytes, lo: int, hi: int) -> list[float]:
    return decode_pcm_int16_to_float(stream[2 * lo:2 * hi])


def test_speech_shorter_than_the_long_floor_emits_at_the_short_end_silence_delay():
    """Speech < long_after_s emits ~end_silence_short_s after
    end-of-speech — one segment, honest bounds, audio sliced as in static."""
    sv, det = dyn()
    start, nsamp = SR, int(0.8 * SR)                       # 1.0 s .. 1.8 s speech
    true_end = start + nsamp
    det.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))  # pops `short` after end
    fired = feeds(sv, int(7.0 * SR))
    check("short speech: exactly one emission", len(fired) == 1)
    clock, bounds = fired[0]
    delay = clock - true_end
    check("short speech: emit delay ~end_silence_short_s (>=short, <=short+2 frames)",
          int(0.5 * SR) <= delay <= int(0.5 * SR) + 2 * FRAME)
    b = bounds[0]
    check("short speech: bounds = the sherpa span, bounds_out parallel",
          len(bounds) == 1 and b.raw_start == start and b.raw_end == true_end)
    sv2, det2 = dyn()
    det2.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))
    raw = bytes((i * 37 + 11) % 256 for i in range(2 * int(7.0 * SR)))
    segs = []
    for i in range(0, len(raw), 2 * FRAME):
        segs += sv2.feed(raw[i:i + 2 * FRAME])
    check("short speech: emitted audio = [start-PAD, true_end+PAD] continuous slice",
          len(segs) == 1 and segs[0] == _seg_audio(sv2, raw, start - PAD, true_end + PAD)
          and sv2._consumed == true_end + PAD)


def test_long_speech_is_held_without_emission_and_emits_at_the_long_end_silence_delay():
    """Speech >= long_after_s is HELD — popped with nothing
    emitted, raw audio NOT consumed — then emitted ~end_silence_long_s
    after end-of-speech by the sample clock alone."""
    sv, det = dyn()
    start, nsamp = SR, int(3.0 * SR)
    true_end = start + nsamp
    det.plan(start, nsamp, pop_at=true_end + int(0.5 * SR))
    pop_frame = -(-det.script[0].at // FRAME) * FRAME       # first frame >= pop_at
    fired = []
    for i in range(0, pop_frame + FRAME, FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    check("long speech: the pop holds — no emission, no raw consumed",
          not fired and sv._pending is not None and sv._consumed == 0
          and len(sv._raw) == sv._session_sample_position() * 2 and sv._session_sample_position() >= pop_frame)
    for i in range(pop_frame + FRAME, int(7.5 * SR), FRAME):
        sv.feed(bytes(2 * FRAME))
        if sv.bounds_out:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    check("long speech: emitted once, on the clock alone", len(fired) == 1)
    clock, bounds = fired[0]
    check("long speech: emit delay ~end_silence_long_s + detection lag",
          int(1.5 * SR) + DETECT_LAG <= clock - true_end
          <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME)
    check("long speech: bounds honest, pending cleared",
          bounds[0].raw_start == start and bounds[0].raw_end == true_end
          and sv._pending is None)


def test_a_continuation_inside_the_merge_window_merges_into_one_continuous_slice_and_rearms_the_deadline():
    """While held, a pop whose onset starts before
    held_true_end + end_silence_long_s merges; the merged span is ONE
    continuous slice of the raw stream (the gap audio is real audio, not
    stitched) and the deadline re-arms at the merged end."""
    sv, det = dyn()
    a_start, a_ns = SR, int(3.0 * SR)
    a_end = a_start + a_ns                                  # pop at +0.5 s -> hold
    b_start = a_end + int(0.4 * SR)                         # onset < a_end + 1.5 s
    b_ns, b_end = int(0.4 * SR), a_end + int(0.4 * SR) + int(0.4 * SR)
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_end + int(0.5 * SR))   # pops before the deadline
    raw = bytes((i * 41 + 7) % 256 for i in range(2 * int(7.5 * SR)))
    fired = []
    for i in range(0, len(raw), 2 * FRAME):
        segs = sv.feed(raw[i:i + 2 * FRAME])
        if segs:
            fired.append((sv._session_sample_position(), segs, list(sv.bounds_out)))
    check("merge: one emission for the merged span", len(fired) == 1)
    clock, segs, bounds = fired[0]
    check("merge: bounds span first onset .. merged end, one SegmentBounds",
          len(bounds) == 1 and bounds[0].raw_start == a_start
          and bounds[0].raw_end == b_end)
    check("merge: audio is the continuous slice across the gap",
          len(segs) == 1 and segs[0] == _seg_audio(sv, raw, a_start - PAD, b_end + PAD))
    check("merge: deadline re-armed — emitted ~long+lag after the LATER end",
          int(1.5 * SR) + DETECT_LAG <= clock - b_end
          <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME)


def test_the_merge_deadline_waits_for_an_in_progress_utterance_inside_the_merge_window():
    """The merge rule must survive its own deadline: when the clock passes
    flush_at an in-progress utterance (onset inside the merge window) has
    not popped yet — emitting now would split the sentence. The release
    gate (current_segment) holds the emission, and the utterance merges
    when it finally pops."""
    sv, det = dyn()
    a_start, a_ns = SR, int(3.0 * SR)
    a_end = a_start + a_ns
    b_start = a_end + int(0.4 * SR)                         # inside the merge window
    b_ns = int(2.0 * SR)
    b_end = b_start + b_ns
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, b_ns, pop_at=b_end + int(0.5 * SR))   # pops AFTER the deadline
    fired = []
    for i in range(0, int(9.0 * SR), FRAME):
        fed = i + FRAME
        # sherpa opens the in-progress segment at the detection onset and
        # closes it when the segment is pushed — i.e. current_segment.start
        # covers [onset, pop surfacing)
        det.prog = b_start if (fed > b_start - 2 * 512
                               and i < b_end + int(0.5 * SR)) else -1
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    check("defer: nothing emitted between the deadline and the late pop",
          all(c < a_end + int(1.5 * SR) or c >= b_end + int(0.5 * SR)
              for c, _ in fired))
    check("defer: merged emission once the in-progress speech popped",
          len(fired) == 1 and sv._pending is None and len(fired[0][1]) == 1)
    if fired and fired[0][1]:
        clock, bounds = fired[0]
        check("defer: emission spans onset..late end, delay ~long+lag from the late end",
              bounds[0].raw_start == a_start and bounds[0].raw_end == b_end
              and int(1.5 * SR) + DETECT_LAG <= clock - b_end
              <= int(1.5 * SR) + DETECT_LAG + 2 * FRAME)
    else:
        check("defer: emission spans onset..late end, delay ~long from the late end",
              False)


def test_speech_outside_the_merge_window_does_not_delay_the_pending_emission():
    """Latency floor of the gate: an in-progress segment whose onset is
    outside the merge window (and the 2*WINDOW gate band) must NOT hold
    the deadline — the pending emission lands one pop-cycle after its own
    hold was armed, not whenever the unrelated utterance finishes."""
    sv, det = dyn(long_s=0.4)
    a_start, a_ns = SR, int(2.2 * SR)
    a_end = a_start + a_ns
    w = a_end + int(0.4 * SR)                               # merge window edge
    b_start = w + int(1.0 * SR)                             # clearly outside
    det.plan(a_start, a_ns, pop_at=a_end + int(0.5 * SR))
    det.plan(b_start, int(2.0 * SR), pop_at=b_start + int(2.5 * SR))
    fired = []
    for i in range(0, int(7.0 * SR), FRAME):
        fed = i + FRAME
        det.prog = b_start if fed > b_start - 2 * 512 else -1
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), list(sv.bounds_out)))
    check("no tax: hold released on schedule despite out-of-window speech",
          len(fired) >= 1 and fired[0][1][0].raw_end == a_end
          and fired[0][0] <= a_end + int(0.5 * SR) + DETECT_LAG + 2 * FRAME)


def test_a_pop_that_cannot_merge_emits_the_held_segment_first_in_the_same_feed():
    """A pop that cannot merge (onset >= held_true_end + long)
    must emit the held segment BEFORE anything else in the same feed, then
    be classified on its own — no audio reorder, no lost hold. Reached via
    the gate's 2*WINDOW deferral band: the in-progress onset sits just past
    the merge window, so the deadline waits for its pop, which then turns
    out not to merge."""
    sv, det = dyn(long_s=0.4)                               # narrow merge window
    a_start, a_ns = SR, int(2.2 * SR)
    a_end = a_start + a_ns
    w = a_end + int(0.4 * SR)                               # merge window edge
    b_start = w + 512                                       # in the gate band, past w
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
    check("no-merge: both segments emitted, the held one first in the same feed",
          len(same_feed) == 1
          and same_feed[0][1][0].raw_start == a_start
          and same_feed[0][1][0].raw_end == a_end
          and same_feed[0][1][1].raw_start == b_start)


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
    check("cap: flush exactly at the merging pop (deadline not reached yet)",
          len(fired) == 1 and fired[0][0] < b_end + int(1.5 * SR))
    check("cap: one merged segment spanning to the merging pop's end",
          fired and len(fired[0][1]) == 1
          and fired[0][1][0].raw_start == a_start and fired[0][1][0].raw_end == b_end
          and sv._pending is None)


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
    check("flush: the hold survives the deferral until release", not fired)
    tail = sv.flush()
    check("flush: held+tail come out as ONE emission, pending cleared",
          len(tail) > 0 and len(sv.bounds_out) == 1 and sv._pending is None
          and sv.bounds_out[0].raw_start == a_start
          and sv.bounds_out[0].raw_end == t_start + t_ns)
    sv2, det2 = dyn()
    det2.plan_on_flush(SR, int(3.0 * SR))                   # long tail, no hold
    segs2 = feeds(sv2, int(2.5 * SR))
    tail2 = sv2.flush()
    check("flush: a long tail without a hold emits at flush, never re-held",
          not segs2 and len(sv2.bounds_out) == 1 and len(tail2) > 0
          and sv2._pending is None)


def test_closing_the_session_drops_the_pending_hold_and_the_raw_state():
    sv, det = dyn()
    det.plan(SR, int(3.0 * SR), pop_at=SR + int(3.5 * SR))
    feeds(sv, int(5.0 * SR))
    check("close precondition: a hold is pending", sv._pending is not None)
    sv.close()
    check("close: hold dropped with the session, raw state gone",
          sv._pending is None and not sv._raw and sv._consumed == 0
          and det.resets >= 1)


def test_reset_clears_the_hold_the_sample_clock_the_queue_and_the_detector_state():
    sv, det = dyn()
    det.plan(SR, int(3.0 * SR), pop_at=SR + int(3.5 * SR))
    feeds(sv, int(5.0 * SR))
    det.plan(SR + int(6.0 * SR), int(3.0 * SR), pop_at=SR + int(10.0 * SR))
    det.prog = SR + int(6.0 * SR)
    sv.reset()
    check("reset: hold, clock, queue and detector segment state cleared",
          sv._pending is None and sv._session_sample_position() == 0 and sv._consumed == 0
          and not sv._raw and not det.queue and det.prog == -1)
    check("reset: same warm detector (built_end == short, no rebuild path)",
          det.resets == 1 and sv._built_end == sv.end_silence_short_s)


def test_with_dynamic_off_every_pop_emits_on_arrival_and_the_hold_machine_never_engages():
    """Config OFF: the detector is built at end_silence_s and every pop
    emits on its arrival frame — the hold machine never engages."""
    sv, det = dyn(dynamic=False)
    start, nsamp = SR, int(3.0 * SR)                        # long speech on purpose
    true_end = start + nsamp
    det.plan(start, nsamp, pop_at=true_end + int(1.5 * SR))
    fired = []
    for i in range(0, int(7.0 * SR), FRAME):
        segs = sv.feed(bytes(2 * FRAME))
        if segs:
            fired.append((sv._session_sample_position(), segs))
    check("static off: emits on the pop frame, never held",
          len(fired) == 1 and sv._pending is None
          and fired[0][0] - true_end <= int(1.5 * SR) + 2 * FRAME)
    check("static off: detector built at end_silence_s, not short",
          sv._built_end == sv.end_silence_s == 1.5)


def write_ptt_toml(directory: str, name: str, body: str) -> Path:
    path = Path(directory) / name
    path.write_text(body, encoding="utf-8")
    return path


def check_ptt_dynamic_config_raises(directory: str, name: str, body: str,
                                    needle: str) -> None:
    try:
        ptt_dynamic_config(write_ptt_toml(directory, name, body))
    except ValueError as error:
        check(f"config raises on {needle}", needle in str(error))
    else:
        check(f"config raises on {needle}", False)


def test_ptt_dynamic_config_ships_the_documented_defaults_for_an_empty_ptt_table():
    """ptt_dynamic_config: documented defaults, clamps and raises; the
    daemon startup must refuse a short>=long table with exit code 2."""
    with tempfile.TemporaryDirectory() as directory:
        parsed = ptt_dynamic_config(write_ptt_toml(directory, "empty.toml", ""))
        check("config defaults: (False, 0.5, 1.5, 2.0)",
              parsed == (False, 0.5, 1.5, 2.0))


def test_ptt_dynamic_config_passes_a_fully_specified_ptt_table_through_unchanged():
    with tempfile.TemporaryDirectory() as directory:
        parsed = ptt_dynamic_config(write_ptt_toml(
            directory, "full.toml", '[ptt]\ndynamic_end_silence = true\n'
            'end_silence_short_s = 0.7\nend_silence_long_s = 2.5\nlong_after_s = 3.0\n'))
        check("config full table passes through",
              parsed == (True, 0.7, 2.5, 3.0))


def test_ptt_dynamic_config_clamps_every_out_of_range_value_into_its_documented_bounds():
    with tempfile.TemporaryDirectory() as directory:
        parsed = ptt_dynamic_config(write_ptt_toml(
            directory, "clamped.toml", '[ptt]\nend_silence_short_s = 0.1\n'
            'end_silence_long_s = 9.0\nlong_after_s = 0.2\n'))
        check("config clamps into (0.3..1.5), (1.0..3.0), (0.5..5.0)",
              parsed == (False, 0.3, 3.0, 0.5))
        parsed = ptt_dynamic_config(write_ptt_toml(
            directory, "clamped2.toml", '[ptt]\nlong_after_s = 40\n'))
        check("config clamps the long_after upper bound to 5.0",
              parsed == (False, 0.5, 1.5, 5.0))


def test_ptt_dynamic_config_raises_naming_the_key_of_a_value_that_is_not_a_number():
    with tempfile.TemporaryDirectory() as directory:
        check_ptt_dynamic_config_raises(
            directory, "bad.toml", '[ptt]\ndynamic_end_silence = "yes"\n',
            "dynamic_end_silence")
        check_ptt_dynamic_config_raises(
            directory, "bad2.toml", '[ptt]\nend_silence_short_s = "fast"\n',
            "end_silence_short_s")
        check_ptt_dynamic_config_raises(
            directory, "bad3.toml", '[ptt]\nlong_after_s = true\n', "long_after_s")


def test_ptt_dynamic_config_raises_when_short_end_silence_is_not_below_long_end_silence():
    with tempfile.TemporaryDirectory() as directory:
        # clamped first, then cross-checked: 7 -> 1.5 vs 0.8 -> 1.0 contradicts
        check_ptt_dynamic_config_raises(
            directory, "clampcross.toml",
            '[ptt]\nend_silence_short_s = 7\n'
            'end_silence_long_s = 0.8\n', "must stay below")
        check_ptt_dynamic_config_raises(
            directory, "cross.toml", '[ptt]\nend_silence_short_s = 2.4\n'
            'end_silence_long_s = 1.2\n', "must stay below")


def test_daemon_startup_refuses_a_ptt_table_whose_short_end_silence_is_not_below_the_long():
    from voicectl import daemon as daemon_mod
    with tempfile.TemporaryDirectory() as directory:
        config = write_ptt_toml(directory, "cross.toml",
                                '[ptt]\nend_silence_short_s = 2.4\n'
                                'end_silence_long_s = 1.2\n')
        import io
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = daemon_mod.main(["--config", str(config)])
        check("daemon startup: short>=long refuses with exit 2 naming both keys",
              code == 2 and "end_silence_short_s" in err.getvalue()
              and "end_silence_long_s" in err.getvalue())


# ---------------------------------------------------- real-sherpa sections

def test_real_sherpa_reports_the_true_end_of_speech_stable_across_end_silence_settings():
    """The anchor of the hold machine, measured not assumed: seg.start +
    len(seg.samples) is the TRUE end of speech — stable across
    end_silence_s — while the pop ARRIVES at close = true_end +
    end_silence (+ frame quantization). Also proves the dynamic detector
    is built at end_silence_short_s."""
    if not real_stack():
        return
    body = wav_body(Path(__file__).resolve().parents[1]
                    / "tests/audio/pagedown/gate_g5.wav")
    trail = bytes(int(3.0 * SR) * 2)

    def one_pop(end_sil: float) -> tuple[int, int, int]:
        sv = StreamVad(end_silence_s=end_sil)
        sv.reset()
        fed = 0
        for i in range(0, len(body) + len(trail), 2 * FRAME):
            fr = body[i:i + 2 * FRAME] if i < len(body) else \
                trail[i - len(body):i - len(body) + 2 * FRAME]
            fed += len(fr) // 2
            sv.feed(fr)
            if sv.bounds_out:
                b = sv.bounds_out[0]
                out = (fed, b.raw_start, b.raw_end)
                sv.close()
                return out
        sv.close()
        raise AssertionError("gate_g5.wav produced no pop")

    f1, s1, e1 = one_pop(0.5)
    f3, s3, e3 = one_pop(3.0)
    check("real sherpa: raw_end stable across end_silence (true end, not close point)",
          abs(e1 - e3) <= int(0.02 * SR) + 2 and abs(s1 - s3) <= int(0.02 * SR) + 2)
    check("real sherpa: pop arrival moves with end_silence (close point = end+silence)",
          (f3 - e3) - (f1 - e1) >= int(2.0 * SR) - 2 * FRAME)
    sv = StreamVad(1.5, dynamic_end_silence=True, end_silence_short_s=0.5)
    check("real sherpa: dynamic builds the one detector at end_silence_short_s",
          sv._built_end == 0.5)
    sv.close()


def _real_feed(sv: StreamVad, data: bytes) -> list[tuple[int, tuple[int, int]]]:
    """One reset()-ed session over 160 ms frames: [(clock_at_emit,
    (raw_start, raw_end))] — no flush() call, everything must pop live."""
    sv.reset()
    out = []
    fed = 0
    for i in range(0, len(data), 2 * FRAME):
        fr = data[i:i + 2 * FRAME]
        fed += len(fr) // 2
        sv.feed(fr)
        out += [(fed, (b.raw_start, b.raw_end)) for b in sv.bounds_out]
    sv.close()
    return out


def test_real_sherpa_emits_the_short_fixture_at_least_half_a_second_earlier_under_dynamic_than_static():
    """The known short 'page down' fixture
    (gate_g5.wav, ~0.8 s of speech) under dynamic (short 0.5 / long 1.5 /
    after 2.0) pops DURING feed ~short after end-of-speech — at least 0.5 s
    earlier than the static 1.5 s window, same audio span."""
    if not real_stack():
        return
    body = wav_body(Path(__file__).resolve().parents[1]
                    / "tests/audio/pagedown/gate_g5.wav")
    stream = bytes(int(1.0 * SR) * 2) + body + bytes(int(2.5 * SR) * 2)
    dyn_pops = _real_feed(StreamVad(1.5, dynamic_end_silence=True,
                                    end_silence_short_s=0.5,
                                    end_silence_long_s=1.5, long_after_s=2.0),
                           stream)
    static_pops = _real_feed(StreamVad(1.5), stream)
    check("real short fixture: both modes pop exactly one live segment",
          len(dyn_pops) == 1 and len(static_pops) == 1)
    if len(dyn_pops) != 1 or len(static_pops) != 1:
        return
    d_clock, (d_s, d_e) = dyn_pops[0]
    s_clock, (s_s, s_e) = static_pops[0]
    check("real short fixture: dynamic emits ~short after end (0.4..1.1 s)",
          int(0.4 * SR) <= d_clock - d_e <= int(1.1 * SR))
    check("real short fixture: dynamic at least 0.5 s ahead of static",
          s_clock - d_clock >= int(0.5 * SR))
    check("real short fixture: emitted span matches static within 40 ms",
          abs(d_s - s_s) <= int(0.04 * SR) and abs(d_e - s_e) <= int(0.04 * SR))


def test_real_sherpa_keeps_an_utterance_continued_after_a_short_breath_as_one_merged_emission():
    """A ~5 s dictation utterance continued by a short phrase after a ~1 s
    breath (guard_u01.wav + 1.0 s silence + gate_g5.wav) must stay ONE
    emission under dynamic: held at +short, merged (the breath is inside
    the long window — proven by is_speech_detected deferring the deadline),
    emitted ~long after the LAST end, audio a single continuous slice."""
    if not real_stack():
        return
    root = Path(__file__).resolve().parents[1] / "tests/audio/pagedown"
    u1, g5 = wav_body(root / "guard_u01.wav"), wav_body(root / "gate_g5.wav")
    gap = bytes(int(1.0 * SR) * 2)
    stream = u1 + gap + g5 + bytes(int(2.5 * SR) * 2)
    sv = StreamVad(1.5, dynamic_end_silence=True, end_silence_short_s=0.5,
                   end_silence_long_s=1.5, long_after_s=2.0)
    sv.reset()
    fired: list[tuple[int, list[float]]] = []
    segs_bounds: list = []
    for i in range(0, len(stream), 2 * FRAME):
        segs = sv.feed(stream[i:i + 2 * FRAME])
        if segs:
            fired.append((sv._session_sample_position(), segs))
            segs_bounds += list(sv.bounds_out)
    check("real merge: one live emission for the whole chain", len(fired) == 1)
    if len(fired) != 1:
        sv.close()
        return
    clock, segs = fired[0]
    b = segs_bounds[0]
    check("real merge: bounds span first onset .. last true end",
          len(segs_bounds) == 1
          and abs(b.raw_start - 1.12 * SR) < int(0.35 * SR)
          and abs(b.raw_end - (len(u1) // 2 + SR + 1.07 * SR)) < int(0.35 * SR))
    check("real merge: emitted ~long+lag after the last end (1.2..2.4 s)",
          int(1.2 * SR) <= clock - b.raw_end <= int(2.4 * SR))
    lo, hi = b.lo, b.hi
    # head = raw_start - lo: PAD_S with preroll_s=0, the full preroll
    # back-fill when on. The slice must stay ONE continuous raw span
    # across the breath however far the head reaches.
    check("real merge: audio is the continuous raw slice across the breath",
          len(segs) == 1 and segs[0] == decode_pcm_int16_to_float(stream[2 * lo:2 * hi])
          and hi - lo == (b.raw_end - b.raw_start) + PAD + (b.raw_start - lo))
    sv.close()


def test_dynamic_and_static_emit_identical_chunks_on_identical_audio_and_only_the_moment_moves():
    """Chunk equivalence: on identical fixture audio the static window
    and the dynamic machine emit the SAME chunks — equal count, each
    pair's [raw_start, raw_end) within 20 ms — only the emit moment may
    move (dynamic short chunks earlier). The audio set: every
    tests/audio/pagedown utterance, the two corpus wavs test_live.py
    replays (each alone, and the u01+2.0 s gap+u02 chain)."""
    if not real_stack():
        return
    root = Path(__file__).resolve().parents[1]
    streams: list[tuple[str, bytes]] = []
    fix = root / "tests/audio/pagedown"
    for wav in sorted(fix.glob("gate_g*.wav")) + sorted(fix.glob("guard_u*.wav")):
        streams.append((wav.name, wav_body(wav)))
    corpus = root / "tests/audio/corpus"
    u1, u2 = wav_body(corpus / "u01.wav"), wav_body(corpus / "u02.wav")
    streams.append(("u01.wav", u1))
    streams.append(("u02.wav", u2))
    streams.append(("u01+u02 chain", u1 + bytes(int(2.0 * SR) * 2) + u2))
    tol = int(0.02 * SR)
    for name, body in streams:
        stream = bytes(int(1.0 * SR) * 2) + body + bytes(int(2.5 * SR) * 2)
        stat = _real_feed(StreamVad(1.5), stream)
        dyna = _real_feed(StreamVad(1.5, dynamic_end_silence=True,
                                    end_silence_short_s=0.5,
                                    end_silence_long_s=1.5, long_after_s=2.0),
                          stream)
        ok = (len(stat) == len(dyna)
              and all(abs(a[1][0] - b[1][0]) <= tol and abs(a[1][1] - b[1][1]) <= tol
                      for a, b in zip(stat, dyna)))
        check(f"chunk-equivalence static(1.5) vs dynamic(0.5/1.5/2.0): {name} "
              f"({len(stat)} vs {len(dyna)} chunks, tol {tol} samples)", ok)
    # the earlier emit moment is the whole point: at least one short-chunk
    # stream must show the dynamic clock strictly ahead of the static one
    stream = bytes(int(1.0 * SR) * 2) + wav_body(fix / "gate_g5.wav") \
        + bytes(int(2.5 * SR) * 2)
    stat = _real_feed(StreamVad(1.5), stream)
    dyna = _real_feed(StreamVad(1.5, dynamic_end_silence=True,
                                end_silence_short_s=0.5,
                                end_silence_long_s=1.5, long_after_s=2.0), stream)
    check("chunk-equivalence: emit moment differs — dynamic fires earlier",
          len(stat) == len(dyna) == 1 and stat[0][0] > dyna[0][0])


if __name__ == "__main__":
    for test in (test_speech_shorter_than_the_long_floor_emits_at_the_short_end_silence_delay,
                 test_long_speech_is_held_without_emission_and_emits_at_the_long_end_silence_delay,
                 test_a_continuation_inside_the_merge_window_merges_into_one_continuous_slice_and_rearms_the_deadline,
                 test_the_merge_deadline_waits_for_an_in_progress_utterance_inside_the_merge_window,
                 test_speech_outside_the_merge_window_does_not_delay_the_pending_emission,
                 test_a_pop_that_cannot_merge_emits_the_held_segment_first_in_the_same_feed,
                 test_a_merged_span_reaching_the_max_duration_flushes_before_the_re_armed_deadline,
                 test_release_flushes_the_held_segment_merged_with_the_tail_as_one_emission,
                 test_closing_the_session_drops_the_pending_hold_and_the_raw_state,
                 test_reset_clears_the_hold_the_sample_clock_the_queue_and_the_detector_state,
                 test_with_dynamic_off_every_pop_emits_on_arrival_and_the_hold_machine_never_engages,
                 test_ptt_dynamic_config_ships_the_documented_defaults_for_an_empty_ptt_table,
                 test_ptt_dynamic_config_passes_a_fully_specified_ptt_table_through_unchanged,
                 test_ptt_dynamic_config_clamps_every_out_of_range_value_into_its_documented_bounds,
                 test_ptt_dynamic_config_raises_naming_the_key_of_a_value_that_is_not_a_number,
                 test_ptt_dynamic_config_raises_when_short_end_silence_is_not_below_long_end_silence,
                 test_daemon_startup_refuses_a_ptt_table_whose_short_end_silence_is_not_below_the_long,
                 test_real_sherpa_reports_the_true_end_of_speech_stable_across_end_silence_settings,
                 test_real_sherpa_emits_the_short_fixture_at_least_half_a_second_earlier_under_dynamic_than_static,
                 test_real_sherpa_keeps_an_utterance_continued_after_a_short_breath_as_one_merged_emission,
                 test_dynamic_and_static_emit_identical_chunks_on_identical_audio_and_only_the_moment_moves):
        print(f"--- {test.__name__}")
        test()

    print()
    summary()


