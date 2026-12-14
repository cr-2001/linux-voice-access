#!/usr/bin/env python
"""tests/test_preroll.py — HS-76.7 preroll ring + confirmation floor proof.

The detector surfaces an onset ~0.35 s after it happens and its own
back-fill is PAD_S, so a bare word ("down") often never crosses
min_speech_duration and "page down" loses its first word. The fix under
test: every emitted slice starts at raw_start - preroll_s (never before
the previous emitted hi / the session start / the retained audio), with
the last (preroll_s + PAD_S) seconds kept in a ring fed at the top of
feed(), plus a configurable confirmation floor (ptt_min_speech_duration).

Static sections use ScriptDetector (tests/test_dynamic_end_silence.py's
stand-in — the ring machine is the subject, not sherpa); real-sherpa
sections derive bare-word audio in-memory from the pagedown fixtures and
replay the quiet-control capture for the noise guard. Plain script:
PASS/FAIL lines, exit 1 on failure."""
from __future__ import annotations

import math
import sys
import tempfile
import types
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from voicectl.ptt import (DEFAULT_MIN_SPEECH_DURATION, DEFAULT_PREROLL_S,
                          ptt_min_speech_duration, ptt_preroll_s)
from voicectl.stt.engines import SAMPLE_RATE, pcm_float, resolve_offload
from voicectl.vad import PAD_S, SegmentBounds, StreamVad

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


SR = SAMPLE_RATE
PAD = int(PAD_S * SAMPLE_RATE)
FRAME = int(0.16 * SAMPLE_RATE)          # recorder-shaped 160 ms frames
WINDOW = 512                             # the silero frame size (vad.py)
FIXDIR = Path(__file__).resolve().parent / "audio" / "pagedown"
CONTROL = (Path(__file__).resolve().parents[1]
           / "debug-captures" / "session-20261124T051724")
# shipped live values under test in the real sections (Main's bench:
# tests/bench/results/vad-preroll-2026-11-24.md — floor 0.10 is strictly best):
THRESHOLD = 0.3
FLOOR = 0.10
PREROLL_S = 1.0
PREROLL_N = int(PREROLL_S * SR)


class ScriptDetector:
    """Deterministic stand-in for sherpa's detector — the front/empty/pop/
    accept_waveform/flush/reset shape plus current_segment — as in
    tests/test_dynamic_end_silence.py. plan() arms a segment to enter the
    queue once the accepted-sample clock reaches pop_at."""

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


def script_vad(preroll_s: float, dynamic: bool = False,
               cap: float = 15.0) -> tuple[StreamVad, ScriptDetector]:
    """StreamVad WITHOUT sherpa (the object.__new__ shape is
    test_dynamic_end_silence.py's established pattern), with the HS-76.7
    ring fields exactly as __init__ builds them."""
    sv = object.__new__(StreamVad)
    sv.end_silence_s = 1.5
    sv.dynamic_end_silence = dynamic
    sv.end_silence_short_s = 0.5
    sv.end_silence_long_s = 1.5
    sv.long_after_s = 2.0
    sv.preroll_s = max(0.0, float(preroll_s))
    sv._preroll_n = int(sv.preroll_s * SR)
    sv._ring_cap = (2 * math.ceil((sv.preroll_s + PAD_S) * SR)
                    if sv._preroll_n > 0 else 0)
    sv._cfg = (0.5, 0.25, cap)
    det = ScriptDetector()
    sv._det = det
    sv._built_end = 0.5 if dynamic else 1.5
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
        segs = sv.feed(stream[2 * i:2 * (i + FRAME)])
        for audio, b in zip(segs, sv.bounds_out):
            out.append((sv._clock(), b, audio))
    return out


def real_stack() -> bool:
    """True when the real-sherpa checks can run; a loud SKIP (and False)
    only for the environment halves — sherpa import, silero model."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        print("SKIP real-sherpa checks: sherpa_onnx not importable here "
              "(re-run bench/setup_env.sh)")
        return False
    if not (resolve_offload() / "models/silero_vad.onnx").is_file():
        print("SKIP real-sherpa checks: silero model missing under "
              f"{resolve_offload()} — run bench/fetch_models.sh")
        return False
    return True


def pattern_stream(n_samples: int) -> bytes:
    """Deterministic byte-distinguishable s16le filler of n_samples (no
    two 4-byte windows alike), so emitted bytes compared against
    stream[lo:hi] slices prove real positions."""
    return bytes((i * 37) % 256 if i % 2 else (i * 7) % 253
                 for i in range(2 * n_samples))


# ------------------------------------------------ scripted ring sections

def t_first_segment_starts_preroll_before_onset():
    """Card HS-76.7 acceptance: the FIRST segment's slice starts
    preroll_s of audio before the detected onset — PAD_S is no longer
    the back-fill bound, and the returned bytes are exactly that window."""
    sv, det = script_vad(PREROLL_S)
    onset, dur = 4 * SR, int(0.30 * SR)
    det.plan(onset, dur, int(5.4 * SR))       # pops ~0.5 s after speech end
    stream = pattern_stream(int(6.0 * SR))
    fired = feed_frames(sv, stream)
    check("preroll on: exactly one segment", len(fired) == 1)
    if fired:
        clock, b, audio = fired[0]
        lo_exp = onset - PREROLL_N
        hi_exp = onset + dur + PAD
        check("preroll on: slice starts at onset - preroll_s",
              b.lo == lo_exp and b.hi == hi_exp)
        check("preroll on: >= preroll_s before the detected onset",
              b.raw_start - b.lo >= PREROLL_N)
        check("preroll on: audio bytes == stream[lo:hi]",
              audio == pcm_float(stream[2 * lo_exp:2 * hi_exp]))
        check("preroll on: bounds carry preroll_applied beyond the PAD head",
              b.preroll_applied == PREROLL_N - PAD)


def t_ring_wraps():
    """The ring holds exactly ceil((preroll_s + PAD_S)) s of the fed
    stream and its absolute start tracks the fed clock (wrap), bounded
    whatever the session length; reset()/close() clear it."""
    sv, det = script_vad(0.5)
    check("ring capacity == ceil((preroll_s + PAD_S) s) bytes",
          sv._ring_cap == 2 * 10400)
    fed = 0
    for k in range(30):                        # 4.8 s of frames
        sv.feed(bytes([k % 256]) * 2 * FRAME)
        fed += FRAME
    check("ring capped after 4.8 s of feeding", len(sv._ring) == sv._ring_cap)
    check("ring start == fed clock - ring length",
          sv._ring_start == sv._fed - sv._ring_cap // 2 and sv._fed == fed)
    check("ring holds the NEWEST fed bytes",
          bytes(sv._ring[-2 * FRAME:]) == bytes([29]) * 2 * FRAME)
    sv.reset()
    check("reset() clears the ring", not sv._ring and sv._ring_start == 0
          and sv._fed == 0)
    sv.feed(bytes(2 * FRAME))
    sv.close()
    check("close() clears the ring", not sv._ring and sv._ring_start == 0
          and sv._fed == 0)


def t_duplication_guard():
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
    check("dup guard: two segments emitted", len(fired) == 2)
    if len(fired) == 2:
        (_, b1, _), (_, b2, a2) = fired
        check("dup guard: first slice uses the full preroll",
              b1.lo == s1 - PREROLL_N)
        check("dup guard: second slice starts at the first hi, not earlier",
              b2.lo == b1.hi and b2.lo > s2 - PREROLL_N)
        check("dup guard: second audio == stream[hi1:hi2]",
              a2 == pcm_float(stream[2 * b1.hi:2 * b2.hi]))
        check("dup guard: only a guard-clamped slice reports applied 0",
              b1.preroll_applied == PREROLL_N - PAD and b2.preroll_applied == 0)


def t_zero_preroll_byte_identical():
    """preroll_s = 0.0: emitted bytes and bounds == the pre-HS-76.7
    slicing, recomputed here independently with PAD_S math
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
    check("off: no ring exists", sv_off._ring_cap == 0 and not sv_off._ring
          and sv_off._fed == 0)
    check("off: bounds == the recomputed PAD_S slicing",
          [(b.lo, b.hi, b.raw_start, b.raw_end, b.preroll_applied)
           for _, b, _ in fired_off]
          == [(lo, hi, rs, re, 0) for (lo, hi), (rs, re)
              in zip(legacy, ((s1, s1 + d1), (s2, s2 + d2)))])
    check("off: bytes == stream[lo:hi] recomputed with PAD_S math",
          all(a == pcm_float(stream[2 * lo:2 * hi])
              for (_, b, a), (lo, hi) in zip(fired_off, legacy)))
    check("off vs on: only the slice START moves (hi/raw identical), and "
          "preroll never starts later (segment 2 clamps to the dup guard "
          "on both)",
          len(fired_off) == len(fired_on)
          and [(b.hi, b.raw_start, b.raw_end) for _, b, _ in fired_off]
          == [(b.hi, b.raw_start, b.raw_end) for _, b, _ in fired_on]
          and all(b_on.lo <= b_off.lo for (_, b_off, _), (_, b_on, _)
                  in zip(fired_off, fired_on))
          and fired_on[0][1].lo < fired_off[0][1].lo
          and fired_on[1][1].lo == fired_off[1][1].lo)


def t_dynamic_hold_and_merge_preroll():
    """Dynamic mode coexists with the ring: a held candidate + merged
    continuation emits ONE slice starting preroll_s before the merged
    onset — the hold consumed no _raw while pending (its hi counted only
    at emission) and the merged audio is continuous through the breath."""
    sv, det = script_vad(PREROLL_S, dynamic=True)
    s1, d1 = 4 * SR, int(2.4 * SR)             # >= long_after_s: HELD
    s2, d2 = int(6.6 * SR), int(0.30 * SR)     # merges (< true_end + long)
    det.plan(s1, d1, int(6.9 * SR))            # popped short+0.4 s after end
    det.plan(s2, d2, int(7.4 * SR))
    stream = pattern_stream(int(9.2 * SR))
    fired = feed_frames(sv, stream)
    check("dynamic: hold+merge emits exactly one segment", len(fired) == 1)
    check("dynamic: no hold left pending after emission", sv._pending is None)
    if len(fired) == 1:
        clock, b, a = fired[0]
        hi_exp = s2 + d2 + PAD
        check("dynamic: merged slice starts preroll before the merged onset",
              b.lo == s1 - PREROLL_N and b.raw_start == s1
              and b.raw_end == s2 + d2)
        check("dynamic: merged audio == stream[lo:hi] (continuous span)",
              b.hi == hi_exp and a == pcm_float(stream[2 * b.lo:2 * b.hi]))
        check("dynamic: merged bounds carry preroll_applied",
              b.preroll_applied == PREROLL_N - PAD)


def t_ptt_preroll_config():
    """ptt_preroll_s / ptt_min_speech_duration: documented defaults,
    clamps, type raises (bools rejected) — the [ptt].end_silence_s
    validation style."""
    check("defaults shipped: preroll 1.0, floor 0.10",
          DEFAULT_MIN_SPEECH_DURATION == 0.10 and DEFAULT_PREROLL_S == 1.0)
    with tempfile.TemporaryDirectory() as d:
        def cfg(body: str) -> Path:
            p = Path(d) / f"p{abs(hash(body))}.toml"
            p.write_text(body, encoding="utf-8")
            return p
        lo = cfg('[ptt]\npreroll_s = 0.2\nmin_speech_duration = 0.01\n')
        hi = cfg('[ptt]\npreroll_s = 9.0\nmin_speech_duration = 4.0\n')
        ok = cfg('[ptt]\npreroll_s = 0.7\nmin_speech_duration = 0.2\n')
        bad = cfg('[ptt]\npreroll_s = "1"\n')
        badm = cfg('[ptt]\nmin_speech_duration = true\n')
        check("preroll clamped into (0.5, 2.0)",
              ptt_preroll_s(lo) == 0.5 and ptt_preroll_s(hi) == 2.0)
        check("floor clamped into (0.05, 0.5)",
              ptt_min_speech_duration(lo) == 0.05
              and ptt_min_speech_duration(hi) == 0.5)
        check("in-range values pass through",
              ptt_preroll_s(ok) == 0.7 and ptt_min_speech_duration(ok) == 0.2)
        check("unset keys give the defaults",
              ptt_preroll_s(cfg("[ptt]\n")) == 1.0
              and ptt_min_speech_duration(cfg("[ptt]\n")) == 0.10)
        for what, fn, path in (("preroll_s", ptt_preroll_s, bad),
                               ("min_speech_duration",
                                ptt_min_speech_duration, badm)):
            try:
                fn(path)
                raised = False
            except ValueError as e:
                raised = what in str(e)
            check(f"non-numeric [ptt].{what} raises naming the key", raised)


# ---------------------------------------------------- real-sherpa sections

def _rms_env(x: np.ndarray, win: int = 160) -> np.ndarray:
    """RMS envelope over `win`-sample windows (cumsum moving average)."""
    p2 = x.astype(np.float64) ** 2
    c = np.concatenate(([0.0], np.cumsum(p2)))
    e = (c[win:] - c[:-win]) / win
    return np.sqrt(np.concatenate((e[:1], e, e[-1:])))[:len(x)]


def _trim_bare_word(s16: bytes) -> tuple[bytes, int] | None:
    """Derive a bare word in-memory with a LOCAL simplification of the
    bench's RMS-valley trim (the measured rule and its split table:
    tests/bench/results/vad-preroll-2026-11-24.md; the bench script itself is
    deliberately not read or imported). Same ideas, fewer fallbacks:
    1. localize the speech span with the VAD itself (threshold 0.3,
       floor 0.10, end_silence 0.5 — the bench's span rule), so gate
       noise outside the utterance never joins the split scan;
    2. 10 ms RMS envelope + 3-point running maximum (the gate-processed
       envelope is fragmentary; ±10 ms stitches word fragments without
       bridging a real word gap);
    3. thr = p20 + 0.45*(p90 - p20) over the WHOLE envelope (p20 = the
       gate noise floor), mask restricted to the span, runs >= 40 ms;
    4. the cut is the deepest point of the FIRST word-transition gap —
       20..400 ms wide, followed by a >= 40 ms run — the word after the
       cut is the bare word; 50 ms of the gap's tail goes with it;
    5. 1.6 s of silence prepended so the preroll has room to show.
    Returns (s16 bytes, absolute sample index of the word's envelope
    onset in the returned stream); None = the clip offers no
    recoverable split (the bench's skip classes: gate-smeared gap, run
    too short to hold two words; the bench's fallback-dip machinery that
    still splits gate_g14 is not rebuilt here — that file reports SKIP)."""
    sv = StreamVad(0.5, threshold=THRESHOLD, min_speech_duration=FLOOR,
                   preroll_s=0.0)
    padded = s16 + b"\x00\x00" * int(0.8 * SR)
    span = None
    for i in range(0, len(padded), 2 * FRAME):
        sv.feed(padded[i:i + 2 * FRAME])
        if sv.bounds_out:
            span = sv.bounds_out[0]
            break
    sv.close()
    if span is None:
        return None
    x = np.frombuffer(s16, dtype="<i2").astype(np.float64)
    e = _rms_env(x)[::160]                       # 10 ms grid
    e = np.concatenate((                         # ±10 ms running max
        e[:1],
        np.max(np.lib.stride_tricks.sliding_window_view(e, 3), axis=1),
        e[-1:]))
    lo, hi = int(span.raw_start) // 160, min(len(e), int(span.raw_end) // 160 + 1)
    p20, p90 = np.percentile(e, [20, 90])
    above = e > p20 + 0.45 * (p90 - p20)
    above[:lo] = False
    above[hi:] = False
    edges = np.flatnonzero(above[1:] != above[:-1]) + 1
    bounds = [0, *edges.tolist(), len(e)]
    runs = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)
            if above[bounds[i]] and bounds[i + 1] - bounds[i] >= 4]   # >= 40 ms
    if len(runs) < 2:
        return None
    for i in range(len(runs) - 1):
        gap = runs[i + 1][0] - runs[i][1]
        if 2 <= gap <= 40 and runs[i + 1][1] - runs[i + 1][0] >= 4:
            cut10 = runs[i][1] + int(np.argmin(e[runs[i][1]:runs[i + 1][0]]))
            break
    else:
        return None
    cut = max(0, cut10 * 160 - int(0.05 * SR))   # 50 ms of gap tail with the word
    pre = int(1.6 * SR)
    stream = np.zeros(pre, dtype="<i2").tobytes() + x[cut:].astype("<i2").tobytes()
    wenv = e[cut10:]
    thr = 0.10 * float(wenv.max())
    w_above = np.flatnonzero(wenv > thr)
    if len(w_above) < 5:                         # >= 50 ms of burst
        return None
    return stream, pre + int(w_above[0]) * 160


def t_real_bare_words_open_at_floor():
    """The owner complaint, end to end: bare words derived in-memory from
    the quiet pagedown fixtures must each produce a segment at the
    shipped values (floor 0.10, threshold 0.3, preroll 1.0) — and the
    segment audio must contain the word's RMS onset with the full
    preroll in front (transcribable front). Expected passes follow the
    bench's split table, not a wish: gate files whose word gap the noise
    gate destroyed skip with the bench citation."""
    sv = StreamVad(1.5, threshold=THRESHOLD, min_speech_duration=FLOOR,
                   preroll_s=PREROLL_S)
    wavs = sorted(FIXDIR.glob("gate_*.wav")) + sorted(FIXDIR.glob("guard_u*.wav"))
    # Honest expectations (tests/bench/results/vad-preroll-2026-11-24.md):
    # must = words the local rule verifiably trims AND the bench
    # detected at every floor down to 0.10 (g5/g16/g23 tails = "down")
    # plus the two guard dictations' tail words. Everything else the
    # local rule cannot split (gate-smeared gap, fragmentary runs — the
    # bench's skip classes, and gate_g14 whose split needs the bench's
    # fallback-dip machinery) or whose trim opens nothing reports a loud
    # SKIP with the citation; bonus opens pass as extra floor coverage.
    must = {"gate_g5.wav", "gate_g16.wav", "gate_g23.wav",
            "guard_u01.wav", "guard_u02.wav"}
    n_trimmed = 0
    passed: set[str] = set()
    for w in wavs:
        with wave.open(str(w), "rb") as fh:
            body = fh.readframes(fh.getnframes())
        trimmed = _trim_bare_word(body)
        if trimmed is None:
            if w.name in must:
                check(f"{w.name}: bare word derivable (must)", False)
            else:
                print(f"SKIP {w.name}: local simplified rule finds no "
                      "word gap (bench skip class; the bench's "
                      "fallback-dip machinery is not rebuilt here)")
            continue
        n_trimmed += 1
        stream, onset_abs = trimmed
        stream += b"\x00\x00" * int(1.8 * SR)   # trailing silence closes it
        segs: list[tuple[list[float] | None, SegmentBounds]] = []
        sv.reset()
        for i in range(0, len(stream), 2 * FRAME):
            audios = sv.feed(stream[i:i + 2 * FRAME])
            segs += list(zip(audios, sv.bounds_out))
        pre = len(sv.bounds_out)
        sv.flush()
        segs += [(None, b) for b in sv.bounds_out[pre:]]
        ok = False
        for audio, b in segs:
            if (b.lo <= onset_abs and b.hi >= onset_abs + int(0.10 * SR)
                    and abs(b.raw_start - onset_abs) <= 8 * WINDOW
                    and b.lo <= b.raw_start - PREROLL_N + 8 * WINDOW
                    and b.preroll_applied > 0
                    and (audio is None
                         or len(audio) == b.hi - b.lo)):
                ok = True
                break
        if not ok and w.name not in must:
            print(f"SKIP {w.name}: split opened nothing — sub-threshold "
                  "energy the gate left behind (bench skip-table class)")
            continue
        check(f"{w.name}: bare word opened at floor {FLOOR} with preroll front",
              ok)
        if ok:
            passed.add(w.name)
    check(f"the {len(must)} must-words (bench-detected at every floor) "
          f"all opened at floor {FLOOR}; trims derived: {n_trimmed}, "
          f"opened: {len(passed)}", must <= passed)
    sv.close()


def t_noise_guard_quiet_control():
    """Noise guard on the quiet-room control capture (READ ONLY) at the
    shipped values (threshold 0.3 / floor 0.10 / preroll 1.0, owner's
    dynamic policy). FINDING, documented not tuned around: the capture
    named 'quiet control' is NOT a silence — its events.jsonl logs 12
    real 'page down' commands the owner spoke into it (threshold 0.3 at
    recording time), so 'zero segments opened' is impossible without
    raising the threshold (and the bench confirms exactly 12 opens —
    zero delta — at every floor down to 0.10). The guard: the floor-0.10
    replay opens the baseline's 12 segments (±1), each open matching a
    logged vad_onset apart from any deviation reported below; the
    0.25 -> 0.10 floor drop opens no extra segment across the 301 s.
    Every open prints; any deviation reports, never tuned.

    Measured (this run): 13 opens vs the 12-open baseline (inside ±1).
    The single deviation — raw_start 3491136, 218.20 s, 0.41 s long — is
    the dynamic short window (0.5 s) closing what the live session's
    static 1.5 s window logged as one utterance; it opens identically at
    the pre-change floor 0.25, i.e. it is the HS-76.16 policy shape, not
    a floor-created segment."""
    import json
    events = []
    for line in (CONTROL / "events.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("ev") == "vad_onset":
            events.append(int(e["sample"]))
    chunks = sorted((CONTROL / "chunk-000.wav").parent.glob("chunk-*.wav"))
    if not chunks or not events:
        check("noise guard: control capture + event log present", False)
        return
    check(f"noise guard: capture logs {len(events)} real utterances "
          "(it is NOT a silence)", len(events) >= 1)

    def replay(floor: float) -> tuple[list[SegmentBounds], int]:
        sv = StreamVad(1.5, threshold=THRESHOLD, min_speech_duration=floor,
                       dynamic_end_silence=True, preroll_s=PREROLL_S)
        opened: list[SegmentBounds] = []
        fed = 0
        for c in chunks:
            with wave.open(str(c), "rb") as fh:
                while frames := fh.readframes(FRAME):
                    sv.feed(frames)
                    opened += list(sv.bounds_out)
                    fed += len(frames) // 2
        pre = len(sv.bounds_out)
        sv.flush()
        opened += list(sv.bounds_out[pre:])
        sv.close()
        return opened, fed

    near = lambda a, b: abs(a - b) <= 6 * WINDOW
    opened, fed = replay(FLOOR)
    for b in opened:
        tag = "match" if any(near(b.raw_start, e) for e in events) else "UNLOGGED"
        print(f"  replay open: raw_start={b.raw_start} ({b.raw_start / SR:7.2f}s) "
              f"dur={(b.raw_end - b.raw_start) / SR:.3f}s lo={b.lo} "
              f"hi={b.hi} preroll_applied={b.preroll_applied} -> {tag}")
    check(f"noise guard: floor {FLOOR} opens the baseline's {len(events)} "
          f"segments ±1, no more ({len(opened)} opened over "
          f"{fed / SR:.0f} s)", abs(len(opened) - len(events)) <= 1)
    noise = [b for b in opened
             if not any(near(b.raw_start, e) for e in events)]
    opened_old, _ = replay(0.25)
    for b in noise:
        print(f"  BASELINE-DEVIATION: raw_start={b.raw_start} "
              f"({b.raw_start / SR:.2f}s, {(b.raw_end - b.raw_start) / SR:.3f}s) "
              "— not a logged onset; candidate cause: the dynamic short "
              "window closing what the live session's static 1.5 s window "
              "logged as one utterance (see the printed position against "
              "events.jsonl)")
    check("noise guard: every open beyond the logged onsets also opens at "
          "the pre-change floor 0.25 (dynamic-split shape, floor-independent)",
          all(any(near(b.raw_start, c.raw_start) for c in opened_old)
              for b in noise))
    extra = [b for b in opened
             if not any(near(b.raw_start, c.raw_start) for c in opened_old)]
    for b in extra[:8]:
        print(f"  FLOOR-EXTRA segment: at {b.raw_start / SR:.2f}s "
              f"raw=[{b.raw_start},{b.raw_end}] lo={b.lo} hi={b.hi}")
    check(f"noise guard: floor 0.25 -> {FLOOR} opens no extra segment "
          f"({len(opened_old)} -> {len(opened)} segments)", not extra)


if __name__ == "__main__":
    for test in (t_first_segment_starts_preroll_before_onset,
                 t_ring_wraps,
                 t_duplication_guard,
                 t_zero_preroll_byte_identical,
                 t_dynamic_hold_and_merge_preroll,
                 t_ptt_preroll_config):
        test()
    if real_stack():
        for test in (t_real_bare_words_open_at_floor,
                     t_noise_guard_quiet_control):
            test()
    if FAILS:
        print(f"{len(FAILS)} CHECK(S) FAILED")
        sys.exit(1)
    print("ALL CHECKS PASSED")
