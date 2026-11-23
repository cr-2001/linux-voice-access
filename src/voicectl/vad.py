"""vad.py — Silero VAD trims dead air between capture and the transcribe
boundary (HS-76.2, DESIGN.md pipelines 2-3): engines see speech only.

Source shape matches stt.engines.transcribe(): wav path or (sr, samples) raw.
Only the 16 kHz mic rate is accepted, same rule as the boundary. sherpa_onnx
imports lazily inside Vad.__init__ — its native libs read OMP_NUM_THREADS at
import time, so pin_threads() must be able to run first (stt/engines.py rule).
"""
from __future__ import annotations

import sys
import wave
from pathlib import Path

from .stt.engines import SAMPLE_RATE, Source, pcm_float, resolve_offload

PAD_S = 0.15   # raw audio grabbed back around each segment: the VAD clips
               # word onsets/ends by roughly this much
WINDOW = 512   # samples — the silero frame size at 16 kHz


class Vad:
    """One resident silero detector; trim() is the only hot API, reusable across
    sessions (model load once, state reset per call)."""

    def __init__(self, threshold: float = 0.5, min_silence_duration: float = 0.35,
                 min_speech_duration: float = 0.25, max_speech_duration: float = 15.0) -> None:
        model = resolve_offload() / "models/silero_vad.onnx"
        if not model.is_file():
            raise RuntimeError(f"silero VAD model missing: {model} — run bench/fetch_models.sh")
        import sherpa_onnx  # lazy, see module docstring
        cfg = sherpa_onnx.VadModelConfig(
            silero_vad=sherpa_onnx.SileroVadModelConfig(
                str(model), threshold=threshold,
                min_silence_duration=min_silence_duration,
                min_speech_duration=min_speech_duration,
                window_size=WINDOW,
                max_speech_duration=max_speech_duration),
            sample_rate=SAMPLE_RATE)
        # buffer_size_in_seconds is the detector's internal ring; segments queue
        # there until we drain, and a PTT capture is capped at 15 s — 60 s of
        # headroom (DESIGN.md hot-mic cap) can never overflow it.
        self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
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
