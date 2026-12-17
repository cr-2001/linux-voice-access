"""vad.py — Silero VAD trims dead air between capture and the transcribe
boundary: engines see speech only.

Source shape matches stt.engines.transcribe(): wav path or (sr, samples)
raw. Only the 16 kHz mic rate is accepted, same rule as the boundary.
sherpa_onnx imports lazily inside _build_silero_detector — its native libs read
OMP_NUM_THREADS at import time, so pin_threads() must be able to run first.

Two shapes: Vad.trim() is the batch trim (one clip -> concatenated speech),
StreamVad is the live segmenter (frames in -> completed segments out). They
share the detector builder and the PAD_S rule.
"""

from __future__ import annotations

import math
import sys
import wave
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from .decide import is_transcription_class
from .rawring import RawRing
from .stt.engines import SAMPLE_RATE, Source, decode_pcm_int16_to_float, resolve_offload

if TYPE_CHECKING:  # sherpa_onnx stays a lazy runtime import (see module docstring)
    from sherpa_onnx import VoiceActivityDetector

PAD_S = 0.15  # raw audio grabbed back around each segment: the VAD clips
# word onsets/ends by roughly this much
WINDOW = 512  # samples — the silero frame size at 16 kHz
_S16LE_WIDTH = 2  # bytes per sample; capture is mono s16le end to end
DETECT_LAG = int(0.42 * 16000)  # samples — a segment's final seg.start is
# back-filled to the TRUE onset, but the detector only
# surfaces that onset (current_segment / any pop) ~0.354 s
# later (min_speech_duration confirmation + window
# quantization). The dynamic hold's release waits one
# DETECT_LAG past its deadline so a continuation whose onset
# is inside the merge window is always visible before the
# decision; cost: a long utterance's emission lands ~0.4 s
# after the long window closes, a short one is unaffected
# (drain-side emit).


class SegmentBounds(NamedTuple):
    """Debug-mode position for one popped segment: raw_* are sherpa's
    speech boundaries, padded_start/padded_end the padded slice actually
    handed to the engine — all session-absolute sample indices. Recorded
    per feed() so
    the event log can point at byte-exact windows in the continuous capture
    without changing what feed() returns to callers.

    preroll_applied counts the samples padded_start sits BEFORE the start
    the pre-preroll rule would have used
    (max(previous padded_end, raw_start - PAD_S)):
    the head the preroll back-fill added beyond the PAD_S head; 0 =
    pre-preroll semantics. A trailing defaulted field so every existing
    consumer keeps constructing and reading bounds by the original four
    positions unchanged."""

    raw_start: int
    raw_end: int
    padded_start: int
    padded_end: int
    preroll_applied: int = 0


class _Pending(NamedTuple):
    raw_start: int
    true_end: int
    flush_at: int


def _build_silero_detector(
    threshold: float,
    min_silence_duration: float,
    min_speech_duration: float,
    max_speech_duration: float,
):
    # The silero model bakes its timings into the detector, so StreamVad
    # rebuilds on every end_silence_s change; a load costs tens of ms.
    model = resolve_offload() / "models/silero_vad.onnx"
    if not model.is_file():
        raise RuntimeError(f"silero VAD model missing: {model} — run scripts/fetch_models.sh")
    try:
        import sherpa_onnx  # lazy, see module docstring
    except ImportError as e:
        # RuntimeError, not ImportError: the daemon's press/startup gates
        # catch this shape, and the line must name the fix.
        raise RuntimeError(
            f"silero VAD needs the sherpa-onnx package ({e}) — "
            "pip install sherpa-onnx into the venv the daemon runs "
            "in, or re-run scripts/setup_env.sh"
        ) from e
    cfg = sherpa_onnx.VadModelConfig(
        silero_vad=sherpa_onnx.SileroVadModelConfig(
            str(model),
            threshold=threshold,
            min_silence_duration=min_silence_duration,
            min_speech_duration=min_speech_duration,
            window_size=WINDOW,
            max_speech_duration=max_speech_duration,
        ),
        sample_rate=SAMPLE_RATE,
    )
    # buffer_size_in_seconds is the detector's internal ring; segments queue
    # there until we drain, and a live session force-ends a segment at
    # max_speech_duration, so nothing queues long — 60 s of headroom can
    # never overflow it.
    return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)


class Vad:
    """One resident silero detector; trim() is the only hot API, reusable across
    sessions (model load once, state reset per call)."""

    def __init__(
        self,
        threshold: float = 0.5,
        min_silence_duration: float = 0.35,
        min_speech_duration: float = 0.25,
        max_speech_duration: float = 15.0,
    ) -> None:
        self._vad = _build_silero_detector(
            threshold, min_silence_duration, min_speech_duration, max_speech_duration
        )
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
            sample_rate, samples = source
            if sample_rate != SAMPLE_RATE:
                raise ValueError(
                    f"raw pcm: {sample_rate} Hz; the vad and the stt boundary "
                    "are both 16 kHz — resample first"
                )
        else:
            samples = self._read_wav(source)
        self._vad.reset()
        # sherpa_onnx 2.0.1: accept_waveform(samples) takes no sample_rate — the
        # rate lives in VadModelConfig above. Older docs examples pass sr; do not.
        for i in range(0, len(samples), WINDOW):
            self._vad.accept_waveform(samples[i : i + WINDOW])
        self._vad.flush()
        pad = int(PAD_S * SAMPLE_RATE)
        out: list[float] = []
        keep_from = 0  # samples before this are already in out
        while not self._vad.empty():
            seg = self._vad.front
            padded_start = max(0, int(seg.start) - pad, keep_from)
            padded_end = min(len(samples), int(seg.start) + len(seg.samples) + pad)
            if padded_start < padded_end:
                out.extend(samples[padded_start:padded_end])
                keep_from = padded_end
            self._vad.pop()
        if not out:
            if not self._warned_no_speech:
                sys.stderr.write(
                    ("voicectl.vad: no speech detected — passing the full capture through") + "\n"
                )
                self._warned_no_speech = True
            return list(samples)
        return out

    @staticmethod
    def _read_wav(path: str | Path) -> list[float]:
        wav_path = Path(path)
        with wave.open(str(wav_path), "rb") as wav_file:
            sample_rate, nch, sample_width_bytes, data = (
                wav_file.getframerate(),
                wav_file.getnchannels(),
                wav_file.getsampwidth(),
                wav_file.readframes(wav_file.getnframes()),
            )
        if sample_rate != SAMPLE_RATE:
            raise ValueError(
                f"{wav_path}: {sample_rate} Hz; the vad and the stt boundary are both "
                "16 kHz — resample first"
            )
        if nch != 1 or sample_width_bytes != _S16LE_WIDTH:
            raise ValueError(
                f"{wav_path}: {nch} ch / {sample_width_bytes * 8} bit; capture is 16 kHz mono s16le"
            )
        return decode_pcm_int16_to_float(data)


class StreamVad:
    """Live segmenter: feed() s16le frames from the recorder, take each
    completed speech segment the moment end_silence_s of trailing silence
    closes it — that is what pastes an utterance without a keypress.

    One instance is built at daemon start and reset() per session; the
    sherpa detector is rebuilt only when end_silence_s changed in the TOML
    (sherpa fixes min_silence_duration at construction; the model load is
    tens of ms, see _build_silero_detector).

    Segment audio is sliced from the class's own copy of the raw stream,
    mirroring Vad.trim's PAD_S padding exactly — sherpa's segment samples
    start at the speech onset and hide the pre-onset audio the VAD clips.
    Unconsumed raw audio is bounded by max_speech_duration (segments
    force-end) plus one end_silence gap; it exists only in memory.

    Dynamic end-silence (dynamic_end_silence=True) runs a hold-and-merge
    machine above ONE detector built at end_silence_short_s: a candidate
    popped `short` after end-of-speech emits straight away when its speech
    is shorter than long_after_s (a command pastes fast), and is HELD when
    it is at least that long — mid-sentence breaths must survive, so the
    hold waits until end_silence_long_s of silence has passed it with
    nothing merging. A later candidate whose onset starts before
    held_true_end + end_silence_long_s merges into the hold; the merged
    span is re-sliced from _raw as one continuous piece (the audio between
    pops is real audio, not stitched) and the deadline re-arms. A held
    candidate consumes no raw audio until it emits. reset()/close() drop
    the hold; flush() releases it merged with the sherpa flush tail. With
    dynamic_end_silence=False none of this runs and the class behaves
    identically to the static path.

    Preroll ring (preroll_s): single-word recovery is the confirmation
    floor's job (min_speech_duration); the ring is headroom. sherpa's
    back-filled raw_start lands at or BEFORE the true RMS onset for the
    median word (worst observed case ~278 ms late), so the ring covers the
    worst case with margin and survives a future VAD swap whose onset
    reporting is worse, while PAD_S alone would clip the word head on any
    back-fill undershoot. With preroll_s > 0 every emitted slice starts at
    raw_start - preroll_s, never before the previous emitted segment's
    padded_end (the duplication guard — a held dynamic segment's padded_end
    counts only once
    the hold emits) and never before the session start; raw_start/raw_end
    keep their detector semantics so debug events stay honest, and the
    extra head lands in SegmentBounds.preroll_applied. The ring is the last
    (preroll_s + PAD_S) seconds of frames fed to feed() — the back-fill
    normally reads the longer _raw copy, the ring is the bounded history
    behind it (see _first_sample_of_slice). preroll_s = 0.0 disables all of it.
    reset()/close() clear the ring with the rest of the session state.

    Chunk equivalence: dynamic mode must not change WHICH audio is emitted
    as one chunk on speech whose gaps are not short+breath shaped — same
    chunk count, same [raw_start, raw_end) bounds within sherpa's boundary
    jitter; only the emit moment may be earlier for short chunks."""

    def __init__(
        self,
        end_silence_s: float,
        threshold: float = 0.5,
        min_speech_duration: float = 0.25,
        max_speech_duration: float = 15.0,
        dynamic_end_silence: bool = False,
        end_silence_short_s: float = 0.5,
        end_silence_long_s: float = 1.5,
        long_after_s: float = 2.0,
        preroll_s: float = 1.0,
    ) -> None:
        self.end_silence_s = end_silence_s
        self.dynamic_end_silence = bool(dynamic_end_silence)
        self.end_silence_short_s = end_silence_short_s
        self.end_silence_long_s = end_silence_long_s
        self.long_after_s = long_after_s
        self.preroll_s = max(0.0, float(preroll_s))  # see _first_sample_of_slice
        self._preroll_n = int(self.preroll_s * SAMPLE_RATE)
        # ring capacity in BYTES; a zero-floor preroll means no ring at all —
        # feed() then never touches it and the slicing stays at PAD_S
        self._ring_cap = (
            2 * math.ceil((self.preroll_s + PAD_S) * SAMPLE_RATE) if self._preroll_n > 0 else 0
        )
        self._cfg = (threshold, min_speech_duration, max_speech_duration)
        self._det: VoiceActivityDetector | None = None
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
        det_silence = self.end_silence_short_s if self.dynamic_end_silence else self.end_silence_s
        if self._det is None or self._built_end != det_silence:
            threshold, min_speech, max_speech = self._cfg
            self._det = _build_silero_detector(threshold, det_silence, min_speech, max_speech)
            self._built_end = det_silence
        else:
            self._det.reset()
        self._raw = bytearray()  # samples no popped segment has claimed
        self._consumed = 0  # absolute sample index of _raw[0]; also the
        # padded_end of the last EMITTED segment (the
        # duplication guard _first_sample_of_slice floors at)
        self._part = b""  # trailing bytes that did not fill a WINDOW
        self._ring = bytearray()  # preroll ring: the last
        # _ring_cap bytes feed() received; _ring_start its absolute sample
        # index, _fed the samples feed() has taken this session.
        self._ring_start = 0
        self._fed = 0
        self.bounds_out: list[SegmentBounds] = []
        self._pending: _Pending | None = None

    def _session_sample_position(self) -> int:

        return self._consumed + len(self._raw) // 2

    def feed(self, frame: bytes) -> list[list[float]]:
        """s16le frame (any length) -> the segments this frame completed, in
        speech order, each a PAD_S-padded 16 kHz float list ready for
        transcribe(). Empty list: the current utterance is still open.

        bounds_out holds one SegmentBounds per segment returned, parallel to
        the result — debug mode's only view of where those segments sit in
        the session's sample stream. In dynamic mode a segment popped by the
        detector may instead be emitted by a LATER feed() (hold and merge,
        see the class docstring); bounds_out still parallels exactly what
        this call returns."""
        self.bounds_out = []
        if self._ring_cap:  # preroll ring, fed the same frame the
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
        assert self._det is not None  # __init__ ran reset(): the detector is built
        for i in range(0, end, WINDOW * 2):
            self._det.accept_waveform(decode_pcm_int16_to_float(buf[i : i + WINDOW * 2]))
        if not self.dynamic_end_silence:
            return self._pop_detector_segments()
        return self._pop_with_dynamic_end_silence()

    def in_utterance(self) -> bool:
        """True while the segmentation pipeline still owns the live audio:
        detector mid-utterance (sherpa is_speech_detected) or a popped
        candidate pending hold/emission (the dynamic long-window machine's
        _pending — after sherpa pops at +0.5 s the detector says not-speech
        while a >= 2 s held sentence waits until +1.5 s to emit). Used by
        the rescue offer gate: no rescue candidate may be offered while an
        emission covering it could still arrive."""
        return (
            self._det is not None and self._det.is_speech_detected()
        ) or self._pending is not None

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
        reach the suppression ring any time, which is exactly what the offer
        floor waits for. The rescue offer gate reads this to
        tell a command-class utterance (still able to pop a
        segment the gate lane may route) from a transcription-class one
        (>= long_after_s of speech — decide.segment_route will skip the
        gate for its emission, so the command lane may take bursts inside
        it without a double-fire)."""
        if self._det is None or not self._det.is_speech_detected():
            return 0.0
        current_segment = self._det.current_segment
        onset = -1 if current_segment is None else int(current_segment.start)
        if onset < 0:
            return -1.0
        return max(0.0, (self._session_sample_position() - onset) / SAMPLE_RATE)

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
        assert self._det is not None  # __init__ ran reset(): the detector is built
        self._det.flush()
        if not self.dynamic_end_silence:
            return [
                chunk for seg in self._pop_detector_segments() for chunk in seg
            ]  # straight concat, trim() rule
        segs: list[list[float]] = []
        pending = self._pending
        self._pending = None
        while not self._det.empty():
            seg = self._det.front
            self._det.pop()
            start, end = int(seg.start), int(seg.start) + len(seg.samples)
            if pending is not None:
                pending = _Pending(min(pending.raw_start, start), max(pending.true_end, end), 0)
            else:
                segs.extend(self._emit_segment_for_raw_range(start, end))
        if pending is not None:
            segs.extend(self._emit_segment_for_raw_range(pending.raw_start, pending.true_end))
        return [chunk for seg in segs for chunk in seg]  # straight concat, trim() rule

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

    def _first_sample_of_slice(self, raw_start: int) -> int:
        # Duplication guard: _consumed IS the previous emitted padded_end. The ring
        # floor (oldest retained sample) bounds the preroll back-fill.
        if self._preroll_n == 0:
            return max(self._consumed, raw_start - int(PAD_S * SAMPLE_RATE), 0)
        floor = min(self._consumed, self._ring_start) if self._ring else self._consumed
        return max(self._consumed, floor, raw_start - self._preroll_n, 0)

    @staticmethod
    def _preroll_applied_sample_count(legacy_lo: int, padded_start: int) -> int:

        return max(0, legacy_lo - padded_start)

    def _read_retained_audio(self, padded_start: int, padded_end: int) -> bytes:

        parts = []
        if padded_start < self._consumed and self._ring:
            chunk = RawRing(self._ring, self._ring_cap // 2, self._ring_start).slice(
                padded_start, min(padded_end, self._consumed)
            )
            if chunk:
                parts.append(chunk)
        if padded_end > self._consumed:
            byte_start = (max(padded_start, self._consumed) - self._consumed) * 2
            parts.append(bytes(self._raw[byte_start : (padded_end - self._consumed) * 2]))
        return b"".join(parts)

    def _pop_detector_segments(self) -> list[list[float]]:
        assert self._det is not None  # __init__ ran reset(): the detector is built
        pad = int(PAD_S * SAMPLE_RATE)
        out: list[list[float]] = []
        while not self._det.empty():
            seg = self._det.front
            total = self._consumed + len(self._raw) // 2
            raw_start = int(seg.start)
            raw_end = raw_start + len(seg.samples)
            legacy_lo = max(self._consumed, raw_start - pad, 0)  # before
            padded_start = self._first_sample_of_slice(raw_start)  # _consumed moves
            padded_end = min(total, raw_end + pad)
            data = self._read_retained_audio(padded_start, padded_end)
            if data:
                out.append(decode_pcm_int16_to_float(data))
                self.bounds_out.append(
                    SegmentBounds(
                        raw_start,
                        raw_end,
                        padded_start,
                        padded_end,
                        self._preroll_applied_sample_count(legacy_lo, padded_start),
                    )
                )
            consumed_bytes = (padded_end - self._consumed) * 2
            if consumed_bytes > 0:
                del self._raw[:consumed_bytes]
            self._consumed = padded_end
            self._det.pop()
        return out

    def _pop_with_dynamic_end_silence(self) -> list[list[float]]:
        assert self._det is not None  # __init__ ran reset(): the detector is built
        # sherpa: seg.start + len(seg.samples) is the TRUE end of the speech —
        # it does NOT include the trailing silence the detector waited through
        # (verified across four end_silence values). The clock release waits
        # DETECT_LAG past flush_at because an in-progress onset is surfaced
        # ~0.354 s after the back-filled seg.start it will pop with, and
        # is_speech_detected stays False ~0.25 s after a quiet onset — the
        # in-progress signal is current_segment.start (-1 when idle).
        out: list[list[float]] = []
        long_n = int(self.end_silence_long_s * SAMPLE_RATE)
        long_after_n = int(self.long_after_s * SAMPLE_RATE)
        cap_n = int(self._cfg[2] * SAMPLE_RATE)
        while not self._det.empty():
            seg = self._det.front
            self._det.pop()
            start, end = int(seg.start), int(seg.start) + len(seg.samples)
            pending = self._pending
            if pending is not None and start < pending.true_end + long_n:
                merged = _Pending(pending.raw_start, max(pending.true_end, end), 0)
                if merged.true_end - merged.raw_start >= cap_n:
                    out.extend(self._emit_segment_for_raw_range(merged.raw_start, merged.true_end))
                    self._pending = None
                else:
                    self._pending = _Pending(
                        merged.raw_start, merged.true_end, merged.true_end + long_n
                    )
                continue
            if pending is not None:
                out.extend(self._emit_segment_for_raw_range(pending.raw_start, pending.true_end))
                self._pending = None
            if is_transcription_class(end - start, long_after_n):
                self._pending = _Pending(start, end, end + long_n)
            else:
                out.extend(self._emit_segment_for_raw_range(start, end))
        pending = self._pending
        if pending is not None and self._session_sample_position() >= pending.flush_at + DETECT_LAG:
            current_segment = self._det.current_segment
            onset = -1 if current_segment is None else int(current_segment.start)
            if onset < 0 or onset - 2 * WINDOW >= pending.true_end + long_n:
                out.extend(self._emit_segment_for_raw_range(pending.raw_start, pending.true_end))
                self._pending = None
        return out

    def _emit_segment_for_raw_range(self, raw_start: int, raw_end: int) -> list[list[float]]:

        pad = int(PAD_S * SAMPLE_RATE)
        total = self._consumed + len(self._raw) // 2
        legacy_lo = max(self._consumed, raw_start - pad, 0)  # before
        padded_start = self._first_sample_of_slice(raw_start)  # _consumed moves
        padded_end = min(total, raw_end + pad)
        seg = self._read_retained_audio(padded_start, padded_end)
        if not seg:
            return []
        self.bounds_out.append(
            SegmentBounds(
                raw_start,
                raw_end,
                padded_start,
                padded_end,
                self._preroll_applied_sample_count(legacy_lo, padded_start),
            )
        )
        consumed_bytes = (padded_end - self._consumed) * 2
        if consumed_bytes > 0:
            del self._raw[:consumed_bytes]
        self._consumed = padded_end
        return [decode_pcm_int16_to_float(seg)]
