"""vad.py — Silero VAD trims dead air between capture and the transcribe
boundary (HS-76.2, DESIGN.md pipelines 2-3): engines see speech only.

Source shape matches stt.engines.transcribe(): wav path or (sr, samples) raw.
Only the 16 kHz mic rate is accepted, same rule as the boundary. sherpa_onnx
imports lazily inside _build_detector — its native libs read OMP_NUM_THREADS
at import time, so pin_threads() must be able to run first (stt/engines.py
rule).

Two shapes: Vad.trim() is the batch trims (one clip -> concatenated speech,
HS-76.2), StreamVad is the live segmenter (frames in -> completed segments
out, HS-76.5). They share the detector builder and the PAD_S rule.
"""
from __future__ import annotations

import math
import sys
import wave
from pathlib import Path
from typing import NamedTuple

from .decide import is_transcription_class
from .rawring import RawRing
from .stt.engines import SAMPLE_RATE, Source, pcm_float, resolve_offload

PAD_S = 0.15   # raw audio grabbed back around each segment: the VAD clips
               # word onsets/ends by roughly this much
WINDOW = 512   # samples — the silero frame size at 16 kHz
DETECT_LAG = int(0.42 * 16000)  # samples — a segment's final seg.start is
               # back-filled to the TRUE onset, but the detector only
               # surfaces that onset (current_segment / any pop) ~0.354 s
               # later (min_speech_duration confirmation + window
               # quantization; measured identical on all 14 owner-corpus
               # utterances 2026-11-24, probe documented in
               # tests/test_dynamic_end_silence.py). The dynamic hold's
               # release waits one DETECT_LAG past its deadline so a
               # continuation whose onset is inside the merge window is
               # always visible before the decision; cost: a long
               # utterance's emission lands ~0.4 s after the long window
               # closes, a short one is unaffected (drain-side emit).


class SegmentBounds(NamedTuple):
    """Debug-mode position for one popped segment (HS-76.8): raw_* are
    sherpa's speech boundaries, lo/hi the padded slice actually handed to
    the engine — all session-absolute sample indices. Recorded per feed()
    so the event log can point at byte-exact windows in the continuous
    capture without changing what feed() returns to callers.

    preroll_applied (HS-76.7) counts the samples lo sits BEFORE the start
    the pre-preroll rule would have used (max(previous hi, raw_start -
    PAD_S)) — the audio the preroll back-fill added beyond the PAD_S
    head; 0 = pre-preroll semantics. It is a trailing DEFAULTED field so
    every existing consumer (daemon _gate_slice/_emit_segment, the debug
    merged-bounds rebuild, bench scripts) keeps constructing and reading
    bounds by the original four positions unchanged."""
    raw_start: int
    raw_end: int
    lo: int
    hi: int
    preroll_applied: int = 0


class _Pending(NamedTuple):
    """Dynamic end-silence (HS-76.16): one held candidate emission inside
    StreamVad — raw_start/true_end bound the merged speech span in session-
    absolute samples (true_end = end of the last speech, NOT the close
    point, see _pop_dynamic's measured-semantics note), flush_at is the
    sample-clock value the hold must emit at (re-armed at every merge).
    The raw audio of a pending hold stays in _raw — nothing is consumed
    until the hold emits."""
    raw_start: int
    true_end: int
    flush_at: int


def _build_detector(threshold: float, min_silence_duration: float,
                    min_speech_duration: float, max_speech_duration: float):
    """One sherpa silero detector with these timings (the model path and the
    16 kHz rate are fixed). Used by the resident batch Vad once and by
    StreamVad whenever end_silence_s changes — the silero_vad.onnx is ~2 MB,
    so a load costs tens of ms, not the engine-scale cold start.
    sherpa_onnx imports lazily here, see module docstring."""
    model = resolve_offload() / "models/silero_vad.onnx"
    if not model.is_file():
        raise RuntimeError(f"silero VAD model missing: {model} — run scripts/fetch_models.sh")
    try:
        import sherpa_onnx  # lazy, see module docstring
    except ImportError as e:
        # RuntimeError, not ImportError: the daemon's press/startup gates catch
        # this shape, and the line must name the fix (owner host 2026-11-23: a
        # rebuilt venv silently lost the engine stack — same command, new venv).
        raise RuntimeError(f"silero VAD needs the sherpa-onnx package ({e}) — "
                           "pip install sherpa-onnx into the venv the daemon runs "
                           "in, or re-run scripts/setup_env.sh") from e
    cfg = sherpa_onnx.VadModelConfig(
        silero_vad=sherpa_onnx.SileroVadModelConfig(
            str(model), threshold=threshold,
            min_silence_duration=min_silence_duration,
            min_speech_duration=min_speech_duration,
            window_size=WINDOW,
            max_speech_duration=max_speech_duration),
        sample_rate=SAMPLE_RATE)
    # buffer_size_in_seconds is the detector's internal ring; segments queue
    # there until we drain, and a live session force-ends a segment at
    # max_speech_duration, so nothing queues long — 60 s of headroom (DESIGN.md
    # hot-mic cap) can never overflow it.
    return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)


class Vad:
    """One resident silero detector; trim() is the only hot API, reusable across
    sessions (model load once, state reset per call)."""

    def __init__(self, threshold: float = 0.5, min_silence_duration: float = 0.35,
                 min_speech_duration: float = 0.25, max_speech_duration: float = 15.0) -> None:
        self._vad = _build_detector(threshold, min_silence_duration,
                                    min_speech_duration, max_speech_duration)
        self._warned_no_speech = False

    def trim(self, source: Source) -> list[float]:
        """wav path or (16000, samples) -> just the speech, 16 kHz floats.
        Each VAD segment gets PAD_S of raw audio added on both ends, segments
        are straight-concatenated (the stitch click is harmless to ASR; the
        overlap clip keeps that true by never duplicating samples).
        No speech found -> the whole input passes through with a one-time
        warning: silently feeding silence to transcribe() would look like the
        user said nothing when the threshold may simply be too high."""
        if isinstance(source, tuple):
            sr, samples = source
            if sr != SAMPLE_RATE:
                raise ValueError(f"raw pcm: {sr} Hz; the vad and the stt boundary "
                                 "are both 16 kHz — resample first")
        else:
            samples = self._read_wav(source)
        self._vad.reset()
        # sherpa_onnx 2.0.1: accept_waveform(samples) takes no sample_rate — the
        # rate lives in VadModelConfig above. Older docs examples pass sr; do not.
        for i in range(0, len(samples), WINDOW):
            self._vad.accept_waveform(samples[i:i + WINDOW])
        self._vad.flush()
        pad = int(PAD_S * SAMPLE_RATE)
        out: list[float] = []
        keep_from = 0  # samples before this are already in out
        while not self._vad.empty():
            seg = self._vad.front
            lo = max(0, int(seg.start) - pad, keep_from)
            hi = min(len(samples), int(seg.start) + len(seg.samples) + pad)
            if lo < hi:
                out.extend(samples[lo:hi])
                keep_from = hi
            self._vad.pop()
        if not out:
            if not self._warned_no_speech:
                print("voicectl.vad: no speech detected — passing the full capture through",
                      file=sys.stderr)
                self._warned_no_speech = True
            return list(samples)
        return out

    @staticmethod
    def _read_wav(path: str | Path) -> list[float]:
        p = Path(path)
        with wave.open(str(p), "rb") as w:
            sr, nch, sw, data = (w.getframerate(), w.getnchannels(),
                                 w.getsampwidth(), w.readframes(w.getnframes()))
        if sr != SAMPLE_RATE:
            raise ValueError(f"{p}: {sr} Hz; the vad and the stt boundary are both "
                             "16 kHz — resample first")
        if nch != 1 or sw != 2:
            raise ValueError(f"{p}: {nch} ch / {sw * 8} bit; capture is 16 kHz mono s16le")
        return pcm_float(data)


class StreamVad:
    """Live segmenter (HS-76.5): feed() s16le frames from the recorder, take
    each completed speech segment the moment end_silence_s of trailing silence
    closes it — that is what pastes an utterance without a keypress.

    One instance is built at daemon start and reset() per session; the sherpa
    detector is rebuilt only when end_silence_s changed in the TOML (sherpa
    fixes min_silence_duration at construction; the silero model is ~2 MB —
    a tens-of-ms load, see _build_detector).

    Segment audio is sliced from the class's own copy of the raw stream,
    mirroring Vad.trim's PAD_S padding exactly — sherpa's segment samples
    start at the speech onset and hide the pre-onset audio the VAD clips.
    Unconsumed raw audio is bounded by max_speech_duration (segments
    force-end) plus one end_silence gap: long dictation sessions never
    accumulate audio here, and it exists only in memory.

    Dynamic end-silence (HS-76.16, dynamic_end_silence=True) puts a
    hold-and-merge machine above ONE detector built at end_silence_short_s:
    a candidate popped `short` after end-of-speech emits straight away when
    its speech is shorter than long_after_s (a command pastes fast), and is
    HELD when it is at least that long — mid-sentence breaths must survive,
    so the hold waits until end_silence_long_s of silence has passed it
    with nothing merging. A later candidate whose onset starts before
    held_true_end + end_silence_long_s merges into the hold; the merged
    span is re-sliced from _raw as one continuous piece (the audio between
    pops is real audio, not stitched) and the deadline re-arms. A held
    candidate consumes no raw audio until it emits. reset()/close() drop
    the hold; flush() releases it merged with the sherpa flush tail. With
    dynamic_end_silence=False none of this runs and the class behaves
    byte-identically to the static path.

    Preroll ring (HS-76.7): single-word recovery is the confirmation
    floor's job (min_speech_duration); the ring is headroom. Measured
    (tests/bench/results/vad-preroll-2026-11-24.md): sherpa's back-filled
    raw_start already lands at or BEFORE the true RMS onset for the
    median word (median −42 ms, p95 96 ms, worst case 278 ms), so the
    ring's role is to cover that worst case with margin and survive a
    future VAD swap whose onset reporting is worse, while PAD_S alone
    would clip the word head on any back-fill undershoot. With
    preroll_s > 0 every emitted slice starts at raw_start - preroll_s
    instead of raw_start - PAD_S, never before the previous emitted
    segment's hi (the duplication guard — a held dynamic segment's hi
    counts only once the hold emits) and never before the session start;
    raw_start/raw_end keep their detector semantics so debug events stay
    honest, and the extra head lands in SegmentBounds.preroll_applied.
    The ring is the last (preroll_s + PAD_S) seconds of frames fed to
    feed() — the back-fill normally reads the longer _raw copy, the ring
    is the bounded history behind it (see _slice_lo). preroll_s = 0.0
    disables all of it and feed()/flush() emit byte-identical audio to
    pre-HS-76.7 (proven in tests/test_preroll.py). reset()/close() clear
    the ring with the rest of the session state.

    Chunk equivalence (owner ruling 2026-11-24): dynamic mode must not
    change WHICH audio is emitted as one chunk on speech whose gaps are
    not short+breath shaped — same chunk count, same [raw_start, raw_end)
    bounds within sherpa's boundary jitter, only the emit moment may be
    earlier for short chunks. Proven in tests/test_dynamic_end_silence.py
    and tests/bench/results/chunk-equivalence-2026-11-24.md."""

    def __init__(self, end_silence_s: float, threshold: float = 0.5,
                 min_speech_duration: float = 0.25,
                 max_speech_duration: float = 15.0,
                 dynamic_end_silence: bool = False,
                 end_silence_short_s: float = 0.5,
                 end_silence_long_s: float = 1.5,
                 long_after_s: float = 2.0,
                 preroll_s: float = 1.0) -> None:
        self.end_silence_s = end_silence_s
        self.dynamic_end_silence = bool(dynamic_end_silence)
        self.end_silence_short_s = end_silence_short_s
        self.end_silence_long_s = end_silence_long_s
        self.long_after_s = long_after_s
        self.preroll_s = max(0.0, float(preroll_s))  # HS-76.7, see _slice_lo
        self._preroll_n = int(self.preroll_s * SAMPLE_RATE)
        # ring capacity in BYTES; a zero-floor preroll means no ring at all —
        # feed() then never touches it and the slicing stays pre-HS-76.7
        self._ring_cap = (2 * math.ceil((self.preroll_s + PAD_S) * SAMPLE_RATE)
                          if self._preroll_n > 0 else 0)
        self._cfg = (threshold, min_speech_duration, max_speech_duration)
        self._det = None
        self._built_end: float | None = None
        self.reset()

    def reset(self) -> None:
        """Fresh streaming state for one live session (the daemon calls this
        on press; the previous session's tail is gone with the state). The
        sherpa detector is reset in place when the silence window it was
        built with is unchanged — the instance the daemon built at startup
        stays warm across sessions — and rebuilt when it changed (sherpa
        fixes min_silence_duration at construction, and the TOML may differ
        between sessions). In dynamic mode the detector is built at
        end_silence_short_s: the LONG window is this class's hold machine,
        never a sherpa construction parameter."""
        det_silence = (self.end_silence_short_s if self.dynamic_end_silence
                       else self.end_silence_s)
        if self._det is None or self._built_end != det_silence:
            threshold, min_speech, max_speech = self._cfg
            self._det = _build_detector(threshold, det_silence,
                                        min_speech, max_speech)
            self._built_end = det_silence
        else:
            self._det.reset()
        self._raw = bytearray()  # samples no popped segment has claimed
        self._consumed = 0       # absolute sample index of _raw[0]; also the
                                 # hi of the last EMITTED segment (the
                                 # duplication guard _slice_lo floors at)
        self._part = b""         # trailing bytes that did not fill a WINDOW
        self._ring = bytearray()  # preroll ring (HS-76.7): the last
        # _ring_cap bytes feed() received; _ring_start its absolute sample
        # index, _fed the samples feed() has taken this session.
        self._ring_start = 0
        self._fed = 0
        self.bounds_out: list[SegmentBounds] = []
        self._pending: _Pending | None = None

    def _clock(self) -> int:
        """Samples accepted by the detector so far. _raw holds every
        consumed-else-open sample of the session, and a feed() accepts every
        sample it received except its sub-chunk _part tail (always shorter
        than one accept chunk) — so consumed + kept is exactly the clock
        (the same identity _pop's hi clamp relies on)."""
        return self._consumed + len(self._raw) // 2

    def feed(self, frame: bytes) -> list[list[float]]:
        """s16le frame (any length) -> the segments this frame completed, in
        speech order, each a PAD_S-padded 16 kHz float list ready for
        transcribe(). Empty list: the current utterance is still open.

        bounds_out holds one SegmentBounds per segment returned, parallel to
        the result — debug mode's (HS-76.8) only view of where those segments
        sit in the session's sample stream. In dynamic mode a segment popped
        by the detector may instead be emitted by a LATER feed() (hold and
        merge, see the class docstring); bounds_out still parallels exactly
        what this call returns."""
        self.bounds_out = []
        if self._ring_cap:  # preroll ring (HS-76.7), fed the same frame the
            # detector sees, before anything consumes: the last
            # (preroll_s + PAD_S) seconds of the session stay addressable
            # by session-absolute sample index.
            ring = RawRing(self._ring, self._ring_cap // 2, self._ring_start)
            ring.append(frame)
            self._ring_start, self._fed = ring.start, ring.fed
        self._raw.extend(frame)
        buf = self._part + frame
        end = len(buf) - len(buf) % (WINDOW * 2)
        self._part = buf[end:]
        for i in range(0, end, WINDOW * 2):
            self._det.accept_waveform(pcm_float(buf[i:i + WINDOW * 2]))
        if not self.dynamic_end_silence:
            return self._pop()
        return self._pop_dynamic()

    def in_utterance(self) -> bool:
        """True while the segmentation pipeline still owns the live audio:
        detector mid-utterance (sherpa is_speech_detected) or a popped
        candidate pending hold/emission (the dynamic long-window machine's
        _pending — after sherpa pops at +0.5 s the detector says not-speech
        while a >= 2 s held sentence waits until +1.5 s to emit). Used by
        the rescue offer gate (HS-76.18): no rescue candidate may be
        offered while an emission covering it could still arrive."""
        return (self._det is not None and self._det.is_speech_detected()
                or self._pending is not None)

    def open_speech_s(self) -> float:
        """Seconds the LIVE DETECTOR has been inside the utterance it is
        still holding: detector clock minus the in-progress segment's
        (back-filled) onset, 0.0 when no detector utterance is open,
        -1.0 when speech is detected but no onset is surfaced yet
        (unmeasurable — callers must treat a span they cannot measure
        as "stay guarded"; a sentinel that PASSES a >= threshold test,
        like inf, is the wrong polarity for that).

        The measure counts the detector's trailing-silence wait (speech
        detected through min_silence until the pop), so it is an UPPER
        bound on the open utterance's eventual segment span, and the
        popped-but-HELD dynamic candidate is excluded: its emission can
        reach the suppression ring any time, which is exactly what the
        HS-76.19 offer floor waits for. The rescue offer gate (VS-100)
        reads this to tell a command-class utterance (still able to pop a
        segment the gate lane may route) from a transcription-class one
        (>= long_after_s of speech — decide.segment_route will skip the
        gate for its emission, so the command lane may take bursts inside
        it without a double-fire)."""
        if self._det is None or not self._det.is_speech_detected():
            return 0.0
        cs = self._det.current_segment
        onset = -1 if cs is None else int(cs.start)
        if onset < 0:
            return -1.0
        return max(0.0, (self._clock() - onset) / SAMPLE_RATE)

    def flush(self) -> list[float]:
        """Session end (release): complete an in-progress segment as if
        silence had closed it and return the remaining tail (may be empty) —
        the dictation that was mid-sentence when the user stopped the session.
        The caller enqueues it like any completed segment. bounds_out is
        parallel to the popped segments, not to the returned merged tail.

        Dynamic mode: a held candidate is emitted FIRST, merged with whatever
        sherpa's flush completes — audio still in progress at release is the
        held utterance continuing, so it becomes one emission, not two. A pop
        that surfaces at flush is never held: the session is over."""
        self._det.flush()
        if not self.dynamic_end_silence:
            return [x for seg in self._pop() for x in seg]  # straight concat, trim() rule
        segs: list[list[float]] = []
        p = self._pending
        self._pending = None
        while not self._det.empty():
            seg = self._det.front
            self._det.pop()
            start, end = int(seg.start), int(seg.start) + len(seg.samples)
            if p is not None:
                p = _Pending(min(p.raw_start, start),
                             max(p.true_end, end), 0)
            else:
                segs.extend(self._emit_slice(start, end))
        if p is not None:
            segs.extend(self._emit_slice(p.raw_start, p.true_end))
        return [x for seg in segs for x in seg]  # straight concat, trim() rule

    def close(self) -> None:
        """Session end (release/teardown): drop this class's audio copy and
        the detector's segment ring right away — not left sitting in there
        until the next reset() — while the loaded model stays warm for the
        next session. A pending dynamic hold dies with the session, exactly
        like unconsumed raw audio. Calling feed()/flush() after close() is a
        caller bug."""
        if self._det is not None:
            self._det.reset()
        self._raw = bytearray()
        self._consumed = 0
        self._part = b""
        self._ring = bytearray()
        self._ring_start = 0
        self._fed = 0
        self._pending = None

    def _slice_lo(self, raw_start: int) -> int:
        """First session-absolute sample of one emitted slice (HS-76.7).

        preroll_s = 0.0 returns the pre-HS-76.7 rule exactly —
        max(_consumed, raw_start - PAD_S, 0) — byte-identity, no ring math.

        Otherwise the back-fill grows from PAD_S to the whole preroll:
        lo = max(previous emitted hi, oldest sample still held,
        raw_start - preroll_s, 0). _consumed IS the previous emitted hi
        (both _pop and _emit_slice advance it to the emitted hi, and a
        dynamic hold consumes nothing while pending, so its hi only
        counts once the hold emits/merges) — the duplication guard. The
        floor term is the ring's contract: never demand audio older than
        the retained copies. _raw holds everything since the last emit
        and the ring the last (preroll_s + PAD_S) seconds behind it, so
        the union starts at min(_consumed, _ring_start) — and the guard
        already floors at _consumed, so in this class the floor only
        states the bound where the rule lives (a slice can never reach
        audio neither copy holds). The segment's audio start may be
        earlier than raw_start - PAD_S now; raw_start/raw_end keep their
        detector semantics and the extra head is reported as
        SegmentBounds.preroll_applied."""
        if self._preroll_n == 0:
            return max(self._consumed, raw_start - int(PAD_S * SAMPLE_RATE), 0)
        floor = (min(self._consumed, self._ring_start) if self._ring
                 else self._consumed)
        return max(self._consumed, floor, raw_start - self._preroll_n, 0)

    @staticmethod
    def _preroll_applied(legacy_lo: int, lo: int) -> int:
        """SegmentBounds.preroll_applied: how many samples earlier than the
        pre-preroll start (the caller passes max(_consumed, raw_start -
        PAD_S, 0) computed BEFORE _consumed moves) this slice begins;
        0 = pre-preroll semantics. Never negative: the guard/floor terms
        could place lo later than the legacy start."""
        return max(0, legacy_lo - lo)

    def _take(self, lo: int, hi: int) -> bytes:
        """s16le bytes of [lo, hi) from the retained copies: _ring covers
        [ring_start, _consumed) — reachable only if a future trim lets a
        slice start below _consumed, today the guard floors lo at
        _consumed — _raw covers [_consumed, clock)."""
        parts = []
        if lo < self._consumed and self._ring:
            chunk = RawRing(self._ring, self._ring_cap // 2,
                            self._ring_start).slice(lo, min(hi, self._consumed))
            if chunk:
                parts.append(chunk)
        if hi > self._consumed:
            a = (max(lo, self._consumed) - self._consumed) * 2
            parts.append(bytes(self._raw[a:(hi - self._consumed) * 2]))
        return b"".join(parts)

    def _pop(self) -> list[list[float]]:
        """Drain completed sherpa segments; seg.start is the session-absolute
        sample index, so the pad comes from _raw exactly as Vad.trim slices
        it. Raw audio older than the padding horizon is dropped per pop —
        the segment force-end keeps the kept region to seconds of audio.

        The explicit 0 floor mirrors Vad.trim's max(0, ...): a segment whose
        onset falls within PAD_S of the press has no captured audio to
        back-fill before session sample 0. _consumed >= 0 already guarantees
        lo >= 0; the clamp states that bound where the slicing rule lives.
        Where the slice STARTS — the preroll back-fill and the duplication
        guard (HS-76.7) — lives in _slice_lo."""
        pad = int(PAD_S * SAMPLE_RATE)
        out: list[list[float]] = []
        while not self._det.empty():
            seg = self._det.front
            total = self._consumed + len(self._raw) // 2
            raw_start = int(seg.start)
            raw_end = raw_start + len(seg.samples)
            legacy_lo = max(self._consumed, raw_start - pad, 0)  # before
            lo = self._slice_lo(raw_start)                       # _consumed moves
            hi = min(total, raw_end + pad)
            data = self._take(lo, hi)
            if data:
                out.append(pcm_float(data))
                self.bounds_out.append(
                    SegmentBounds(raw_start, raw_end, lo, hi,
                                  self._preroll_applied(legacy_lo, lo)))
            b = (hi - self._consumed) * 2
            if b > 0:
                del self._raw[:b]
            self._consumed = hi
            self._det.pop()
        return out

    def _pop_dynamic(self) -> list[list[float]]:
        """Drain sherpa pops through the hold-and-merge machine (HS-76.16),
        then let the sample clock release a hold whose long window passed.

        MEASURED sherpa semantics (sherpa_onnx 2.0.1 + silero_vad.onnx,
        host venv 2026-11-24) — this anchors true_end: seg.start +
        len(seg.samples) is the TRUE end of the speech, it does NOT include
        the trailing silence the detector waited through. Proof:
        tests/fixtures/pagedown/gate_g5.wav + 3 s silence through
        StreamVad with end_silence_s in {0.5,1.0,1.5,3.0} popped raw_end
        33344..33664 in all four runs (±1 512-sample window) while the pop
        ARRIVED at fed = raw_end + end_silence + frame quantization
        (+0.63/+1.10/+1.60/+3.03 s). Cross-check: the quiet control capture
        debug-captures/session-20261124T051724 (events.jsonl, end_silence_s
        1.5) carries vad_offset — same formula — at sample 40512 = 2.53 s,
        while chunk-000.wav's voice ends ~2.4 s and the following silence
        lasts seconds: the offset tracks speech, not speech+silence.
        Re-run the probe with the semantics check in
        tests/test_dynamic_end_silence.py. So raw_end/true_end needs no
        correction here, and the pop's arrival time (fed - true_end) is
        the detector's min_silence window, which in dynamic mode is
        end_silence_short_s.

        Hold rules, in order of this loop:
        1. a pop whose onset starts before held_true_end + end_silence_long_s
           MERGES: the hold extends its true_end and re-arms its deadline
           (flush_at = latest_true_end + long) — a mid-sentence breath under
           the long window stays inside one emission.
        2. the merged span reaching max_speech_duration flushes immediately
           (the detector's own force-end cap, mirrored above the machine so
           a merged hold cannot grow unbounded).
        3. a pop that cannot merge closes the old hold first (the clock
           check below may not have run yet if the pop surfaced first),
           then classifies: speech < long_after_s emits now (delay ≈
           end_silence_short_s), longer speech becomes the new hold.
        4. deadline + detection lag: the clock passed flush_at + DETECT_LAG
           and no visible in-progress segment could still merge into the
           hold — emit. Two measured sherpa_onnx 2.0.1 facts drive this
           gate (probed 2026-11-24, all 14 owner-corpus utterances):
           (a) the in-progress signal is current_segment — an always-
               present SpeechSegment whose .start is the in-progress
               onset, -1 while idle; is_speech_detected alone is NOT
               enough, it stays False ~0.25 s after a quiet onset (chain
               probe: onset 7.58 s, flag still False at 7.84 s).
           (b) that onset is surfaced ~0.354 s AFTER the back-filled
               seg.start it will pop with (min_speech confirmation), so
               releasing exactly at flush_at could split a continuation
               that was audible but not yet visible. Waiting DETECT_LAG
               makes the merge window watertight: any onset < the window
               edge is visible well before the release fires. The visible
               band -2*WINDOW around the window edge defers a hold whose
               in-progress pop has not surfaced yet but will merge."""
        out: list[list[float]] = []
        long_n = int(self.end_silence_long_s * SAMPLE_RATE)
        long_after_n = int(self.long_after_s * SAMPLE_RATE)
        cap_n = int(self._cfg[2] * SAMPLE_RATE)
        while not self._det.empty():
            seg = self._det.front
            self._det.pop()
            start, end = int(seg.start), int(seg.start) + len(seg.samples)
            p = self._pending
            if p is not None and start < p.true_end + long_n:
                merged = _Pending(p.raw_start, max(p.true_end, end), 0)
                if merged.true_end - merged.raw_start >= cap_n:
                    out.extend(self._emit_slice(merged.raw_start, merged.true_end))
                    self._pending = None
                else:
                    self._pending = _Pending(merged.raw_start, merged.true_end,
                                             merged.true_end + long_n)
                continue
            if p is not None:
                out.extend(self._emit_slice(p.raw_start, p.true_end))
                self._pending = None
            if is_transcription_class(end - start, long_after_n):
                self._pending = _Pending(start, end, end + long_n)
            else:
                out.extend(self._emit_slice(start, end))
        p = self._pending
        if p is not None and self._clock() >= p.flush_at + DETECT_LAG:
            cs = self._det.current_segment
            onset = -1 if cs is None else int(cs.start)
            if onset < 0 or onset - 2 * WINDOW >= p.true_end + long_n:
                out.extend(self._emit_slice(p.raw_start, p.true_end))
                self._pending = None
        return out

    def _emit_slice(self, raw_start: int, raw_end: int) -> list[list[float]]:
        """Engine audio + SegmentBounds for one emitted speech span, with
        _pop()'s exact slicing rule — including the preroll back-fill and
        the duplication guard, both in _slice_lo (HS-76.7): a pending
        dynamic hold consumes no _raw, so it does not move the guard until
        this runs. PAD_S of raw back on the tail, clamped to the kept
        window, one bounds entry per emission, and the raw audio consumed
        up to the slice — the hold's audio stays in _raw until this runs,
        which is the whole point of holding."""
        pad = int(PAD_S * SAMPLE_RATE)
        total = self._consumed + len(self._raw) // 2
        legacy_lo = max(self._consumed, raw_start - pad, 0)  # before
        lo = self._slice_lo(raw_start)                       # _consumed moves
        hi = min(total, raw_end + pad)
        seg = self._take(lo, hi)
        if not seg:
            return []
        self.bounds_out.append(SegmentBounds(raw_start, raw_end, lo, hi,
                                             self._preroll_applied(legacy_lo, lo)))
        b = (hi - self._consumed) * 2
        if b > 0:
            del self._raw[:b]
        self._consumed = hi
        return [pcm_float(seg)]
