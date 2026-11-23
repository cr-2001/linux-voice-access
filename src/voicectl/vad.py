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

import sys
import wave
from pathlib import Path
from typing import NamedTuple

from .stt.engines import SAMPLE_RATE, Source, pcm_float, resolve_offload

PAD_S = 0.15   # raw audio grabbed back around each segment: the VAD clips
               # word onsets/ends by roughly this much
WINDOW = 512   # samples — the silero frame size at 16 kHz


class SegmentBounds(NamedTuple):
    """Debug-mode position for one popped segment (HS-76.8): raw_* are
    sherpa's speech boundaries, lo/hi the padded slice actually handed to
    the engine — all session-absolute sample indices. Recorded per feed()
    so the event log can point at byte-exact windows in the continuous
    capture without changing what feed() returns to callers."""
    raw_start: int
    raw_end: int
    lo: int
    hi: int


def _build_detector(threshold: float, min_silence_duration: float,
                    min_speech_duration: float, max_speech_duration: float):
    """One sherpa silero detector with these timings (the model path and the
    16 kHz rate are fixed). Used by the resident batch Vad once and by
    StreamVad whenever end_silence_s changes — the silero_vad.onnx is ~2 MB,
    so a load costs tens of ms, not the engine-scale cold start.
    sherpa_onnx imports lazily here, see module docstring."""
    model = resolve_offload() / "models/silero_vad.onnx"
    if not model.is_file():
        raise RuntimeError(f"silero VAD model missing: {model} — run bench/fetch_models.sh")
    try:
        import sherpa_onnx  # lazy, see module docstring
    except ImportError as e:
        # RuntimeError, not ImportError: the daemon's press/startup gates catch
        # this shape, and the line must name the fix (owner host 2026-11-23: a
        # rebuilt venv silently lost the engine stack — same command, new venv).
        raise RuntimeError(f"silero VAD needs the sherpa-onnx package ({e}) — "
                           "pip install sherpa-onnx into the venv the daemon runs "
                           "in, or re-run bench/setup_env.sh") from e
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
    accumulate audio here, and it exists only in memory."""

    def __init__(self, end_silence_s: float, threshold: float = 0.5,
                 min_speech_duration: float = 0.25,
                 max_speech_duration: float = 15.0) -> None:
        self.end_silence_s = end_silence_s
        self._cfg = (threshold, min_speech_duration, max_speech_duration)
        self._det = None
        self._built_end: float | None = None
        self.reset()

    def reset(self) -> None:
        """Fresh streaming state for one live session (the daemon calls this
        on press; the previous session's tail is gone with the state). The
        sherpa detector is reset in place when end_silence_s is unchanged —
        the instance the daemon built at startup stays warm across sessions —
        and rebuilt when it changed (sherpa fixes min_silence_duration at
        construction, and the TOML may differ between sessions)."""
        if self._det is None or self._built_end != self.end_silence_s:
            threshold, min_speech, max_speech = self._cfg
            self._det = _build_detector(threshold, self.end_silence_s,
                                        min_speech, max_speech)
            self._built_end = self.end_silence_s
        else:
            self._det.reset()
        self._raw = bytearray()  # samples no popped segment has claimed
        self._consumed = 0       # absolute sample index of _raw[0]
        self._part = b""         # trailing bytes that did not fill a WINDOW
        self.bounds_out: list[SegmentBounds] = []

    def feed(self, frame: bytes) -> list[list[float]]:
        """s16le frame (any length) -> the segments this frame completed, in
        speech order, each a PAD_S-padded 16 kHz float list ready for
        transcribe(). Empty list: the current utterance is still open.

        bounds_out holds one SegmentBounds per segment returned, parallel to
        the result — debug mode's (HS-76.8) only view of where those segments
        sit in the session's sample stream."""
        self.bounds_out = []
        self._raw.extend(frame)
        buf = self._part + frame
        end = len(buf) - len(buf) % (WINDOW * 2)
        self._part = buf[end:]
        for i in range(0, end, WINDOW * 2):
            self._det.accept_waveform(pcm_float(buf[i:i + WINDOW * 2]))
        return self._pop()

    def flush(self) -> list[float]:
        """Session end (release): complete an in-progress segment as if
        silence had closed it and return the remaining tail (may be empty) —
        the dictation that was mid-sentence when the user stopped the session.
        The caller enqueues it like any completed segment. bounds_out is
        parallel to the popped segments, not to the returned merged tail."""
        self._det.flush()
        return [x for seg in self._pop() for x in seg]  # straight concat, trim() rule

    def close(self) -> None:
        """Session end (release/teardown): drop this class's audio copy and
        the detector's segment ring right away — not left sitting in there
        until the next reset() — while the loaded model stays warm for the
        next session. Calling feed()/flush() after close() is a caller bug."""
        if self._det is not None:
            self._det.reset()
        self._raw = bytearray()
        self._consumed = 0
        self._part = b""

    def _pop(self) -> list[list[float]]:
        """Drain completed sherpa segments; seg.start is the session-absolute
        sample index, so the pad comes from _raw exactly as Vad.trim slices
        it. Raw audio older than the padding horizon is dropped per pop —
        the segment force-end keeps the kept region to seconds of audio.

        The explicit 0 floor mirrors Vad.trim's max(0, ...): a segment whose
        onset falls within PAD_S of the press has no captured audio to
        back-fill before session sample 0. _consumed >= 0 already guarantees
        lo >= 0; the clamp states that bound where the slicing rule lives."""
        pad = int(PAD_S * SAMPLE_RATE)
        out: list[list[float]] = []
        while not self._det.empty():
            seg = self._det.front
            total = self._consumed + len(self._raw) // 2
            lo = max(self._consumed, int(seg.start) - pad, 0)
            hi = min(total, int(seg.start) + len(seg.samples) + pad)
            a, b = (lo - self._consumed) * 2, (hi - self._consumed) * 2
            if a < b:
                out.append(pcm_float(bytes(self._raw[a:b])))
                self.bounds_out.append(
                    SegmentBounds(int(seg.start),
                                  int(seg.start) + len(seg.samples), lo, hi))
            del self._raw[:b]
            self._consumed = hi
            self._det.pop()
        return out
