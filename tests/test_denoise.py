#!/usr/bin/env python
"""tests/test_denoise.py — the production cleanup stage (denoise.py):
streaming invariants plus the measured promises, on seeded synthetic audio
only — no fixtures, no models, no bench/ or debug-captures/ dependency.

Run:  <venv>/bin/python tests/test_denoise.py   (plain script, no framework,
the test_gate/test_live convention)

Checks: frame shape (2560 int16 in, 2560 int16 out, per feed and across a
200-frame stream); the noise floor drops >= 2.5 dB in speechless audio while
the speech-band SNR is ratio-preserving (within 0.5 dB — the bench promise
is floor suppression WITHOUT speech loss); AGC pushes -35 dBFS quiet speech
toward the -14 dBFS target (+6..+14 dB) and leaves -8 dBFS loud speech
unducked (gain <= +2 dB); the true-peak limiter keeps a 0.95 burst below
-1 dBFS (0.891 linear) even with the AGC gain pumped up first; streaming
equals a whole-file feed after a 50-frame warmup skip (<= 2 LSB); reset()
restores a bit-exact fresh-session state; p95 per-frame cost < 25 ms (the
bench measured 4-6 ms/frame — this bound is CI slack).

Synthetic signals are the test_live convention carried to float: white
noise, and "pseudo-speech" = 5 sine partials of a 110 Hz fundamental under
a per-frame random envelope with silent gaps (real speech pauses), all
scaled to a target RMS in dBFS, then quantized to s16le exactly like the
recorder delivers them.
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from voicectl.denoise import DenoiseStage

FAILS: list[str] = []

SR = 16000
FRAME = 2560
SEED = 20261124
LSB = 1.0 / 32768.0


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


# ----------------------------------------------------------- synthetic audio

def set_rms(x: np.ndarray, target_dbfs: float) -> np.ndarray:
    """Scale so the RMS lands at target_dbfs (float full-scale = 1.0)."""
    r = math.sqrt(float(np.mean(x * x)))
    return x * ((10.0 ** (target_dbfs / 20.0)) / max(r, 1e-12))


def white_noise(n_frames: int, rng, level_dbfs: float) -> np.ndarray:
    return set_rms(rng.standard_normal(n_frames * FRAME), level_dbfs)


def pseudo_speech(n_frames: int, rng, rms_dbfs: float,
                  f0: float = 110.0, p_gap: float = 0.25) -> np.ndarray:
    """Sum of 5 partials (1/k amplitude, seeded phases) under a per-frame
    random envelope (0.6..1.0, connected-speech dynamics) with ~p_gap
    silent gaps. The gap minima must reach the floor: with a wide envelope
    range the subwin minima would track the speech's own lows and α=2.0
    over-subtraction would crush the quiet frames (the known min-stat
    limit). Bandlimited to <= 550 Hz."""
    n = n_frames * FRAME
    t = np.arange(n) / SR
    shape = np.zeros(n)
    for k in range(1, 6):
        phi = rng.uniform(0.0, 2.0 * math.pi)
        shape += np.sin(2.0 * math.pi * f0 * k * t + phi) / k
    env = rng.uniform(0.6, 1.0, n_frames)
    if p_gap > 0.0:
        env[rng.random(n_frames) < p_gap] = 0.02
    env = np.interp(np.linspace(0.0, n_frames - 1.0, n),
                    np.arange(n_frames, dtype=float), env)
    return set_rms(shape * env, rms_dbfs)


def to_i16(x: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(x * 32768.0), -32768, 32767).astype(np.int16)


def run_frames(sig_i16: np.ndarray, stage: DenoiseStage) -> np.ndarray:
    """Whole int16 stream through stage in FRAME steps; joined output."""
    outs = [stage.feed(sig_i16[i:i + FRAME])
            for i in range(0, len(sig_i16), FRAME)]
    return np.concatenate(outs)


def rms_db(x: np.ndarray) -> float:
    return 20.0 * math.log10(max(math.sqrt(float(np.mean(
        (x.astype(np.float64) * LSB) ** 2))), 1e-9))


def band_db(x_f: np.ndarray, lo: float, hi: float) -> float:
    """Mean FFT-bin power in [lo, hi] Hz of a float block, dB."""
    P = np.abs(np.fft.rfft(x_f)) ** 2
    f = np.fft.rfftfreq(len(x_f), 1.0 / SR)
    band = P[(f >= lo) & (f <= hi)]
    return 10.0 * math.log10(max(float(np.mean(band)), 1e-24))


# ------------------------------------------------------------------- checks

def t_frame_shape():
    """Every feed returns int16 of the input's length, and a 200-frame
    stream (noise room, then speech over noise) returns exactly 200*2560
    samples in total — the recorder/VAD frame contract."""
    rng = np.random.default_rng(SEED)
    sig = to_i16(np.concatenate((
        white_noise(60, rng, -38.0),
        pseudo_speech(140, rng, -24.0) + white_noise(140, rng, -38.0))))
    stage = DenoiseStage()
    outs = []
    ok_len = True
    for i in range(0, len(sig), FRAME):
        out = stage.feed(sig[i:i + FRAME])
        ok_len = ok_len and len(out) == FRAME and out.dtype == np.int16
        outs.append(out)
    total = np.concatenate(outs)
    check("every feed returns 2560 int16", ok_len)
    check("200-frame stream keeps the sample count", len(total) == len(sig)
          == 200 * FRAME)


def t_noise_floor_and_snr():
    """The measured promise, synthetic form: in speechless noise the floor
    drops >= 2.5 dB (bench: +4...+14.5 dB), and over speech + noise the
    SNR (550 Hz-partial band vs 3-7 kHz noise band) never worsens by more
    than 0.5 dB — suppression must be ratio-preserving."""
    rng = np.random.default_rng(SEED + 1)
    noise_only = white_noise(80, rng, -38.0)
    i16 = to_i16(noise_only)
    clean = run_frames(i16, DenoiseStage()).astype(np.float64) * LSB
    lo = 50 * FRAME            # past the 3 s min-stat fill (~19 frames)
    sup = rms_db(i16[lo:].astype(np.float64) * LSB) - rms_db(clean[lo:])
    check(f"speechless noise floor drops >= 2.5 dB (got {sup:.1f})",
          sup >= 2.5)

    sig = np.concatenate((white_noise(30, rng, -38.0),
                          pseudo_speech(60, rng, -24.0)
                          + white_noise(60, rng, -38.0)))
    i16 = to_i16(sig)
    clean = run_frames(i16, DenoiseStage())
    a = slice(60 * FRAME, 88 * FRAME)   # deep inside the speech block
    raw_f = i16[a].astype(np.float64) * LSB
    cln_f = clean[a].astype(np.float64) * LSB
    snr_raw = band_db(raw_f, 80, 1200) - band_db(raw_f, 3000, 7000)
    snr_cln = band_db(cln_f, 80, 1200) - band_db(cln_f, 3000, 7000)
    check(f"speech-band SNR kept within 0.5 dB "
          f"(raw {snr_raw:.1f} -> cleaned {snr_cln:.1f} dB)",
          snr_cln >= snr_raw - 0.5)


def t_agc_quiet_speech():
    """-35 dBFS speech over a -42 dBFS floor: the AGC ramps toward the
    -14 dBFS target — settled gain in +6..+14 dB (Gmax clamps at +12),
    and the actual output rise over the raw signal is +5..+15 dB."""
    rng = np.random.default_rng(SEED + 2)
    sig = to_i16(pseudo_speech(150, rng, -35.0) + white_noise(150, rng, -42.0))
    stage = DenoiseStage()                     # default target -14 dBFS
    clean = run_frames(sig, stage)
    g = stage.gain_db
    check(f"quiet-speech settled gain in +6..+14 dB (got {g:+.1f})",
          6.0 <= g <= 14.0)
    a = slice(100 * FRAME, 150 * FRAME)
    rise = rms_db(clean[a]) - rms_db(sig[a])
    check(f"quiet-speech output rise in +5..+15 dB (got {rise:+.1f})",
          5.0 <= rise <= 15.0)


def t_agc_loud_no_duck():
    """-8 dBFS speech is already above the -14 target: the AGC clamps at
    0 dB — settled gain <= +2 dB, no ducking (output RMS within 2.5 dB
    below input). Continuous speech (p_gap=0), 18 frames: inside the 3 s
    min-stat fill phase the gate holds open, so this isolates the AGC.
    (The clamp can only be shown without silent gaps: the gate crushes
    silent frames ~18 dB, the AGC (correctly per its bench contract — the
    +4...+10 dB p95 lift it measured on real sessions) then targets them
    and raises the gain during pauses, on loud speech as on quiet.)"""
    rng = np.random.default_rng(SEED + 3)
    sig = to_i16(pseudo_speech(18, rng, -8.0, p_gap=0.0)
                 + white_noise(18, rng, -42.0))
    stage = DenoiseStage()
    clean = run_frames(sig, stage)
    check(f"loud-speech gain <= +2 dB (got {stage.gain_db:+.1f})",
          stage.gain_db <= 2.0)
    a = slice(6 * FRAME, None)      # past the crossfade's first frames
    rise = rms_db(clean[a]) - rms_db(sig[a])
    check(f"loud speech not ducked (delta {rise:+.1f} dB)", rise >= -2.5)


def t_limiter_ceiling():
    """The bench demo flaw: 0 dBFS grazing. Pump the gain up on quiet
    speech, then feed a 0.95-amplitude burst: no output sample — every
    frame, even mid-limiter-attack — may reach -1 dBFS (0.891 linear)."""
    rng = np.random.default_rng(SEED + 4)
    quiet = pseudo_speech(40, rng, -30.0) + white_noise(40, rng, -42.0)
    t = np.arange(20 * FRAME) / SR
    burst = 0.95 * np.sin(2.0 * math.pi * 900.0 * t) + white_noise(20, rng, -42.0)
    sig = to_i16(np.concatenate((quiet, burst)))
    stage = DenoiseStage()
    peak = 0.0
    for i in range(0, len(sig), FRAME):
        out = stage.feed(sig[i:i + FRAME])
        peak = max(peak, float(np.max(np.abs(out))) * LSB)
    check(f"max |out| < 0.891 linear, -1 dBFS (got {peak:.4f})",
          peak < 0.891)


def t_streaming_equals_whole_file():
    """Chunking must not change a single LSB after warmup: feeding the
    stream frame by frame equals one feed() of the whole array (AGC and
    limiter work on fixed FRAME steps by construction)."""
    rng = np.random.default_rng(SEED + 5)
    sig = to_i16(np.concatenate((
        white_noise(40, rng, -38.0),
        pseudo_speech(80, rng, -24.0) + white_noise(80, rng, -38.0))))
    streamed = run_frames(sig, DenoiseStage())
    whole = DenoiseStage().feed(sig)
    skip = 50 * FRAME
    diff = int(np.max(np.abs(streamed[skip:].astype(np.int32)
                             - whole[skip:].astype(np.int32))))
    check(f"streaming == whole-file within 2 LSB (diff {diff})",
          len(whole) == len(streamed) and diff <= 2)


def t_reset_clears_floor():
    """reset() must erase the floor memory: after a warm 40-frame session,
    resetting and replaying gives output bit-identical to a fresh stage."""
    rng = np.random.default_rng(SEED + 6)
    sig = to_i16(white_noise(40, rng, -36.0)
                 + pseudo_speech(40, rng, -26.0))
    stage = DenoiseStage()
    run_frames(sig, stage)          # warm it up (floor memory filled)
    stage.reset()
    after_reset = run_frames(sig, stage)
    fresh = run_frames(sig, DenoiseStage())
    check("reset() output is bit-identical to a fresh stage",
          np.array_equal(after_reset, fresh))


def t_speed():
    """p95 per-frame cost over 2000 frames < 25 ms — generous CI slack on
    the measured 3.9-5.6 ms/frame (bench report §3)."""
    rng = np.random.default_rng(SEED + 7)
    sig = to_i16(np.concatenate((
        white_noise(1000, rng, -38.0),
        pseudo_speech(1000, rng, -26.0) + white_noise(1000, rng, -38.0))))
    stage = DenoiseStage()
    times: list[float] = []
    for i in range(0, len(sig), FRAME):
        t0 = time.perf_counter()
        stage.feed(sig[i:i + FRAME])
        times.append(time.perf_counter() - t0)
    times.sort()
    p95 = times[int(0.95 * (len(times) - 1))]
    check(f"p95 frame cost < 25 ms over {len(times)} frames "
          f"(got {1000 * p95:.1f} ms)", p95 < 0.025)


# -------------------------------------------------------------------- runner

for test in (t_frame_shape,
             t_noise_floor_and_snr,
             t_agc_quiet_speech,
             t_agc_loud_no_duck,
             t_limiter_ceiling,
             t_streaming_equals_whole_file,
             t_reset_clears_floor,
             t_speed):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  - {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
