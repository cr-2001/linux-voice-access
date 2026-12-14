"""rescue.py — the energy catcher for utterances the VAD never claims (HS-76.18).

Proven on the host (tests/bench/results/vad-preroll-2026-11-24.md, probe
HS-76.7 notes): the silero VAD misses isolated 100-200 ms words ("up")
entirely — no vad_onset event at any threshold down to 0.1 — while the same
windows decoded by the vosk restricted-grammar gate hit 11/11. The live VAD
sees the CLEANED stream; the denoise stage attenuates exactly these short
words (HS-76.17). So the rescue taps the RAW pre-denoise frames and runs
only the command-gate decode on what it catches: a map-phrase match fires
the command, anything else is dropped silently. Rescue NEVER transcribes,
never pastes text, never persists audio.

Detector shape (bench/find_missed_utterances.py + bench/vad_preroll_measure.py
— the floor-relative envelope, made streaming):

- each recorder frame (160 ms s16le) becomes one RMS dBFS value into a
  rolling ~30 s window; floor = p20 of that window (the quietest fifth is
  the room's own noise floor — bench/vad_preroll_measure.py's envelope rule,
  nearest-rank percentile like bench/find_missed_utterances.py);
- the first ~2 s only seed the window: no rescue decision before warm, so a
  session that opens mid-sentence or on a door slam cannot fire on frame 1;
- a burst opens on a frame >= floor + min_snr_db (default 8.0 dB — the
  missed 'up' words measured 12-18 dB over a -41 dBFS floor, and the guard
  is a clamp 4..16: below 4 the room's own transients open bursts, above 16
  the target words stop being catchable);
- the burst closes after ~250 ms (clamped 150..500) of sub-threshold
  frames; a burst whose audio exceeds 2.5 s is probably dictation, not a
  command word: it is dropped uncandidated (counted in .capped) because the
  gate match can never mean multi-phrase audio;
- burst audio is sliced from a bounded raw ring (context 0.5 s on both
  sides + the 3 s a burst can occupy at most) — the same rolling-copy
  pattern and privacy bound as LiveSession's gate ring.

Speech-mode latch (owner ruling 2026-11-24): the same per-frame loud/quiet
decision also tracks merged loud runs. A run spanning speech_mode_s seconds
means the user is dictating, and .in_speech_mode stays True until
SPEECH_MODE_END_S of continuous quiet; the daemon uses it to drop rescue
candidates fired from mid-sentence speech (the toggle-mode double-fire).
With speech_mode_s = 0.0/None the latch is off and the property is False.

The returned candidate carries the RAW samples (floats, the pre-denoise
stream — the whole point) plus session-absolute burst/window positions so
the caller can suppress it against VAD emissions and log positions only.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from .stt.engines import pcm_float

# Recorder.frame() shape: 160 ms of s16le at 16 kHz. The detector's timing
# rules (warmup, close window, cap, ring) are all expressed in these frames.
FRAME_SAMPLES = 2560

# Timing/level defaults, documented in the module docstring; the [commands]
# config block carries min_snr_db (daemon.commands_rescue_config).
DEFAULT_MIN_SNR_DB = 8.0
MIN_SNR_RANGE = (4.0, 16.0)      # clamp bounds, see __init__
DEFAULT_CLOSE_MS = 250.0         # sub-floor time that closes a burst
CLOSE_MS_RANGE = (150.0, 500.0)  # clamp bounds, see __init__
DEFAULT_WARMUP_S = 2.0           # floor-seeding only; no decision before
DEFAULT_CAP_S = 2.5              # longer burst audio -> dictation, no candidate
CONTEXT_S = 0.5                  # raw context kept on both sides of a burst
                                 # (the gate's proven window, GATE_CTX_S)
WINDOW_S = 30.0                  # rolling floor window
FLOOR_PERCENTILE = 0.20          # p20 = the room's own noise floor

# Speech-mode latch (owner ruling 2026-11-24, "speech mode kills command
# detection"): loud frames (the burst threshold, floor + min_snr_db) merged
# across gaps shorter than SPEECH_GAP_S form a speech run; a run spanning
# >= speech_mode_s is transcription-length speech, so the command lane
# stands down until SPEECH_MODE_END_S of continuous quiet ends the mode.
SPEECH_GAP_S = 0.4               # gap shorter than this merges into the run
SPEECH_MODE_END_S = 1.0          # continuous quiet that ends speech mode


@dataclass(frozen=True)
class RescueCandidate:
    """One completed rescue burst: the raw (pre-denoise) float samples of
    [burst_start - CONTEXT_S, burst_end + CONTEXT_S] clamped to the ring,
    and the session-absolute sample positions of the returned window
    (start_sample/stop_sample) and of the burst itself (burst_*_sample —
    what the caller overlaps against VAD emissions)."""

    samples: list[float]
    start_sample: int
    stop_sample: int
    burst_start_sample: int
    burst_end_sample: int

    @property
    def duration_s(self) -> float:
        """Wall length of the returned window (the stt boundary is 16 kHz —
        engines._check_rate; a candidate never exists at another rate)."""
        return len(self.samples) / 16000.0


class EnergyRescuer:
    """feed(raw_int16_frame_bytes) -> RescueCandidate | None, streaming.

    One object per live session (the caller builds it when rescue is wired
    and drops it with the session); reset()/close() clear all state. A
    completed burst is returned by the feed() call whose trailing
    sub-floor frames closed it — with recorder-shaped frames (one frame per
    feed) at most one burst can close per call.

    Level math is numpy RMS per frame in dBFS (same envelope as
    bench/vad_preroll_measure.py: rms + 1e-12 inside the log, so a digital
    zero frame is just very quiet, never -inf)."""

    def __init__(self, *, min_snr_db: float = DEFAULT_MIN_SNR_DB,
                 close_ms: float = DEFAULT_CLOSE_MS,
                 warmup_s: float = DEFAULT_WARMUP_S,
                 cap_s: float = DEFAULT_CAP_S,
                 context_s: float = CONTEXT_S,
                 window_s: float = WINDOW_S,
                 sample_rate: int = 16000,
                 frame_samples: int = FRAME_SAMPLES,
                 speech_mode_s: float = 2.0) -> None:
        # Clamps are the config contract (README [commands]); values outside
        # them were measured to be useless or harmful, so a caller that
        # bypasses the loader still cannot configure a deaf or twitchy catcher.
        self._min_snr_db = float(min(max(float(min_snr_db), MIN_SNR_RANGE[0]),
                                     MIN_SNR_RANGE[1]))
        self._close_ms = float(min(max(float(close_ms), CLOSE_MS_RANGE[0]),
                                   CLOSE_MS_RANGE[1]))
        self._sr = int(sample_rate)
        self._frame = max(1, int(frame_samples))
        frame_ms = 1000.0 * self._frame / self._sr
        self._close_frames = max(1, math.ceil(self._close_ms / frame_ms))
        self._warm_frames = max(1, math.ceil(float(warmup_s) * self._sr
                                             / self._frame))
        self._cap_samples = float(cap_s) * self._sr
        self._window_frames = max(2, int(round(float(window_s) * self._sr
                                               / self._frame)))
        self._ctx_samples = int(float(context_s) * self._sr)
        # speech-mode latch: 0.0/None disables it (in_speech_mode is then
        # always False); the daemon wires the toggle session's long_after_s
        # so the latch boundary matches the end-silence machine's own
        # transcription-class cutoff (owner ruling 2026-11-24).
        self._speech_mode_samples = float(speech_mode_s or 0.0) * self._sr
        self._sm_gap_frames = max(1, math.ceil(SPEECH_GAP_S * self._sr
                                               / self._frame))
        self._sm_end_frames = max(1, math.ceil(SPEECH_MODE_END_S * self._sr
                                               / self._frame))
        # Bounded raw ring: the longest a burst can occupy (the cap plus the
        # close hangover, rounded to the contract's 3 s) plus context both
        # sides. Audio older than that can never be part of a candidate.
        ring_samples = int(3.0 * self._sr) + 2 * self._ctx_samples
        self._ring_cap_bytes = ring_samples * 2
        self.reset()

    @property
    def warm(self) -> bool:
        """False until the warmup window has been fed: no decision before."""
        return self._fed >= self._warm_frames

    @property
    def floor_db(self) -> float | None:
        """Current p20 floor of the rolling window (None before any frame)."""
        return self._floor if self._fed else None

    @property
    def capped(self) -> int:
        """Count of burst closes dropped for exceeding the duration cap."""
        return self._capped

    @property
    def in_speech_mode(self) -> bool:
        """True while the user is dictating: merged loud frames (gaps
        < SPEECH_GAP_S count as one run) have spanned >= speech_mode_s, and
        fewer than SPEECH_MODE_END_S seconds of continuous quiet have since
        followed — a loud frame resets that timer and re-latches. False
        when the latch is disabled (speech_mode_s 0.0/None), during warmup,
        and after reset()."""
        return (self.warm and self._speech_mode_samples > 0.0
                and self._in_speech_mode)

    def reset(self) -> None:
        """Full state clear — the per-session reset, and the privacy clear:
        no audio and no burst history survives it."""
        self._db_window: deque[float] = deque(maxlen=self._window_frames)
        self._ring = bytearray()
        self._ring_base = 0          # absolute sample index of _ring[0:2]
        self._pos = 0                # absolute sample index fed so far
        self._fed = 0                # frames seen (warmup counter)
        self._floor: float | None = None
        self._open = False
        self._burst_start = 0        # absolute sample of the first loud frame
        self._burst_end = 0          # end of the last loud frame
        self._silence = 0            # consecutive sub-floor frames
        self._carry = bytearray()    # sub-frame remainder between feed() calls
        self._capped = 0
        # speech-mode latch state (see in_speech_mode): the merged loud run
        # and the continuous-quiet counter that ends the mode
        self._in_speech_mode = False
        self._speech_run_start: int | None = None  # first loud frame's start
        self._speech_run_end = 0                   # last loud frame's end
        self._speech_quiet = 0                     # consecutive quiet frames

    close = reset                # alias: the session-end call is a reset

    def feed(self, frame: bytes) -> RescueCandidate | None:
        """One raw frame in; a completed candidate out when this frame closed
        a burst, else None. Bytes are buffered to whole detector frames, so
        any chunk size works as long as sizes stay sample-aligned."""
        if len(frame) % 2:
            raise ValueError("EnergyRescuer.feed: odd byte count — s16le "
                             "frames only")
        if self._carry:
            frame = bytes(self._carry) + frame
            self._carry.clear()
        n = len(frame) // 2
        whole = n - n % self._frame
        if whole < n:
            self._carry.extend(frame[whole * 2:])
        out: RescueCandidate | None = None
        for off in range(0, whole, self._frame):
            chunk = frame[off * 2:(off + self._frame) * 2]
            cand = self._step(chunk)
            if cand is not None:
                out = cand  # recorder-shaped feeds close <= 1 burst per call
        return out

    # ------------------------------------------------------------------ core

    def _step(self, chunk: bytes) -> RescueCandidate | None:
        """One full detector frame: ring append, floor track, burst rules."""
        x = np.frombuffer(chunk, dtype=np.int16)
        rms = math.sqrt(float(np.mean(x.astype(np.float64) ** 2)))
        db = 20.0 * math.log10(rms / 32768.0 + 1e-12)
        self._ring.extend(chunk)
        over = len(self._ring) - self._ring_cap_bytes
        if over > 0:
            del self._ring[:over]
            self._ring_base += over // 2
        self._db_window.append(db)
        self._floor = self._p20()
        start = self._pos
        self._pos += len(x)
        self._fed += 1
        if self._fed <= self._warm_frames:
            return None  # warmup seeds the floor only — no decision, no burst
        loud = db >= self._floor + self._min_snr_db
        self._track_speech_mode(loud, start)
        if loud:
            if not self._open:
                self._open = True
                self._burst_start = start
            self._burst_end = self._pos
            self._silence = 0
            return None
        if self._open:
            self._silence += 1
            if self._silence >= self._close_frames:
                self._open = False
                return self._finish()
        return None

    def _track_speech_mode(self, loud: bool, start: int) -> None:
        """Speech-mode latch state machine (see the in_speech_mode property).
        A loud frame extends the merged run — across quiet shorter than the
        gap limit — and a run spanning >= speech_mode_samples latches the
        mode. The latch itself is only ever dropped by continuous quiet of
        SPEECH_MODE_END_S or more: a loud frame inside that window resets
        the quiet timer and re-latches, which is what keeps dictation with
        word gaps inside the mode while an isolated blip after >= 1.0 s of
        quiet must start a fresh run and re-earn the span."""
        if self._speech_mode_samples <= 0.0:
            return  # latch disabled (speech_mode_s 0.0/None): never latches
        if loud:
            if (self._speech_run_start is None
                    or self._speech_quiet >= self._sm_gap_frames):
                self._speech_run_start = start  # gap too long: new run
            self._speech_run_end = self._pos
            self._speech_quiet = 0
            if (self._speech_run_end - self._speech_run_start
                    >= self._speech_mode_samples):
                self._in_speech_mode = True
            return
        self._speech_quiet += 1
        if self._speech_quiet >= self._sm_end_frames:
            self._in_speech_mode = False
            self._speech_run_start = None

    def _finish(self) -> RescueCandidate | None:
        """Burst closed: cap check, then slice the contextual window from the
        ring. Over-cap bursts are counted and dropped — dictation belongs to
        the VAD/parakeet path, never to the command gate."""
        if self._burst_end - self._burst_start > self._cap_samples:
            self._capped += 1
            return None
        lo = max(self._burst_start - self._ctx_samples, self._ring_base)
        hi = min(self._burst_end + self._ctx_samples,
                 self._ring_base + len(self._ring) // 2)
        if lo >= hi:
            return None  # ring already rolled past the burst (cannot happen
                         # within the cap; never slice a lying window)
        raw = bytes(self._ring[(lo - self._ring_base) * 2:
                               (hi - self._ring_base) * 2])
        return RescueCandidate(
            samples=pcm_float(raw),
            start_sample=lo, stop_sample=hi,
            burst_start_sample=self._burst_start,
            burst_end_sample=self._burst_end)

    def _p20(self) -> float:
        """Nearest-rank 20th percentile of the rolling dB window (the rule
        bench/find_missed_utterances.py uses; the window is short so sorting
        per frame costs microseconds)."""
        vals = sorted(self._db_window)
        return vals[round(FLOOR_PERCENTILE * (len(vals) - 1))]
