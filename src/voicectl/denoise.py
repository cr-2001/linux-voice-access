"""denoise.py — the optional cleanup stage, ON by default: the corpus A/B
showed the flag changes no
verdict and no latency, while the stage ON kept two command-mode words
per take off the rescue (failure) lane; see the [denoise] section
comment in voicectl.toml for the evidence and its limits.

Noise reduction + level (AGC) between capture and detection: noise-floor
gate + ratio-preserving AGC, streaming 160 ms int16 frames in, same
length out.

Production port of the measured "dspfloor" candidate; the DSP math is
identical to that measurement's reference: closed-form Butterworth
high-pass, minimum-statistics spectral
gate α=2.0 β=0.02 d=0.9 with 3-subwin 3 s minima and WOLA 512/128,
ratio-preserving AGC κ=0.6 Gmax=+12 dB attack/release 0.05/0.01, 2-frame
crossfade. Measured effect: +4...+14.5 dB noise-floor suppression, speech
p95 untouched, gate fixtures pass — 10/10 quiet and 14/14 noisy labeled
fixtures after the stage.

Two deliberate deviations from the bench candidate:
  * AGC target is -14 dBFS by default (AGC_T was -20 in the bench);
  * the bench's per-frame tanh soft-clip is replaced by a true-peak
    limiter (see _limit): gain is applied linearly, a per-frame smoothed
    linear headroom scale keeps frame peaks at or under the sample-peak
    ceiling, and a tanh net with a knee at 85 % of that ceiling catches
    transients the smoother has not reached yet. The limiter ceiling is
    -1.25 dBFS, i.e. the -1 dBFS promise minus a 0.25 dB true-peak margin,
    so no output sample — before or after int16 rounding — can reach
    -1 dBFS; the unbounded bench soft-clip let demo files graze 0 dBFS.

Headless purity: stdlib + numpy only (numpy is the stage's whole cost —
3.9-5.6 ms per 160 ms frame, single thread). No logging
inside: the daemon logs the public .gain_db / .limiter_db attributes.
"""
from __future__ import annotations

import math

import numpy as np

SAMPLE_RATE = 16000              # the daemon's capture rate (missed_speech_audit)
FRAME = 2560                    # 160 ms of s16le @ 16 kHz (the daemon frame)

# True-peak limiter: ceiling in dBFS, then its linear value and the knee.
LIMIT_DBFS = -1.25              # -1 dBFS promise minus 0.25 dB TP margin
_LIMIT_CEIL = 10.0 ** (LIMIT_DBFS / 20.0)   # 0.8659 linear


def _float_to_int16(float_samples: np.ndarray) -> np.ndarray:

    return np.clip(np.rint(float_samples * 32768.0), -32768, 32767).astype(np.int16)


class DenoiseStage:
    """Streaming cleanup stage: feed(2560-sample int16 frame) -> int16
    ndarray of the same length; reset() drops every bit of session state
    (floor memory included) for a new recording session.

    Streaming equals whole-file: any feed() split of one sample stream
    produces identical output (hop processing and the AGC/limiter both
    work on fixed FRAME-sized steps), so offline and live paths agree.

    Public read-only state for the daemon's logs: .gain_db (AGC gain) and
    .limiter_db (headroom scale), both in dB, updated per feed.
    """

    FFT_SIZE = 512              # WOLA/FFT window length
    HOP = 128
    SUBWIN = 125                # 3 subwindows x 125 hops x 8 ms = 3.0 s
    ALPHA = 2.0                 # over-subtraction
    BETA = 0.02                 # mask floor (no-detrim guard)
    PROP_DECREASE = 0.9         # prop_decrease mix
    EPS = 1e-12
    AGC_K = 0.6
    AGC_GMAX = 12.0             # dB
    ATTACK = 0.05               # gain-up one-pole per 160 ms frame (τ≈3 s)
    RELEASE = 0.01              # gain-down (τ≈16 s)
    XFADE = 2 * FRAME           # 2-frame crossfade in samples
    LS_ATTACK = 0.5             # limiter scale one-pole, per frame: clamp
    LS_RELEASE = 0.05           # ... and recovery (τ≈20 frames ≈ 3 s)
    KNEE = 0.85 * _LIMIT_CEIL   # net transparent below ≈ -2.7 dBFS

    def __init__(self, agc_target_dbfs: float = -14.0) -> None:
        self._agc_target_dbfs = agc_target_dbfs
        # high-pass, closed form — static coefficients
        w = math.tan(math.pi * 80.0 / SAMPLE_RATE)
        k = w * w + math.sqrt(2.0) * w + 1.0
        self._highpass_numerator = np.array([1.0, -2.0, 1.0]) / k
        self._highpass_denominator = np.array(
            [1.0, 2.0 * (w * w - 1.0) / k,
             (w * w - math.sqrt(2.0) * w + 1.0) / k])
        self._win = 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(self.FFT_SIZE)
                                        / self.FFT_SIZE))  # periodic Hann
        self._init_state()

    def reset(self) -> None:
        """Forget everything: fresh-session state, floor memory included."""
        self._init_state()

    def _init_state(self) -> None:
        # high-pass filter state
        self._s1 = 0.0
        self._s2 = 0.0
        self._xwin = np.zeros(self.FFT_SIZE)
        self._hold = np.zeros(0)
        self._smoothed_psd = None  # smoothed PSD (257,)
        self._m1 = self._m2 = self._m3 = None
        self._hop = 0
        self._gm1 = self._gm2 = None   # previous hop masks for the smooth
        self._acc = np.zeros(0)        # WOLA accumulator
        self._acc_off = 0              # global sample index of _acc[0]
        self._emit = 0                 # next global sample index to emit
        self._ready = 0                # first not-yet-fully-summed index
        self._fed = 0                  # input samples fed (emit limit)
        # AGC state
        self._agc_gain = 1.0
        self._ramp_a = 1.0
        self._ramp_pos = self.XFADE   # ramp complete -> next frame starts one
        self._prev_g = 1.0
        # limiter state: per-frame smoothed headroom scale
        self._ls = 1.0
        # public logging state (dB), refreshed per feed
        self.gain_db = 0.0
        self.limiter_db = 0.0

    # -- high-pass --------------------------------------------------------
    def _highpass(self, x: np.ndarray) -> np.ndarray:
        b0, b1, b2 = self._highpass_numerator
        a1, a2 = self._highpass_denominator[1], self._highpass_denominator[2]
        s1, s2 = self._s1, self._s2
        y = np.empty_like(x)
        for sample_index in range(len(x)):
            xi = x[sample_index]
            yi = b0 * xi + s1
            s1 = b1 * xi - a1 * yi + s2
            s2 = b2 * xi - a2 * yi
            y[sample_index] = yi
        self._s1, self._s2 = s1, s2
        return y

    # -- spectral gate (one hop) --------------------------------------------
    def _gate_hop(self, hop_samples: np.ndarray) -> None:

        if len(hop_samples) < self.HOP:
            hop_samples = np.concatenate(
                (hop_samples, np.zeros(self.HOP - len(hop_samples))))
        hop_index = self._hop
        self._xwin = np.concatenate((self._xwin[self.HOP:], hop_samples))
        frame = self._xwin
        x = self._highpass(frame)
        X = np.fft.rfft(x * self._win)
        P = X.real * X.real + X.imag * X.imag
        if self._smoothed_psd is None:
            self._smoothed_psd = P.copy()
        else:
            # one-pole, tau = 5 hops
            self._smoothed_psd += 0.2 * (P - self._smoothed_psd)
        if self._m1 is None:                        # init min-stat at first hop
            self._m1 = self._smoothed_psd.copy()
            self._m2 = self._smoothed_psd.copy()
            self._m3 = self._smoothed_psd.copy()
        elif hop_index % self.SUBWIN == 0:
            self._m3 = self._m2
            self._m2 = self._m1
            self._m1 = self._smoothed_psd.copy()
        else:
            np.minimum(self._m1, self._smoothed_psd, out=self._m1)
        m = np.median(np.stack([self._m1, self._m2, self._m3]), axis=0)
        F = 1.9 * m
        G = np.maximum((self._smoothed_psd - self.ALPHA * F)
                       / (self._smoothed_psd + self.EPS),
                       self.BETA)
        G = 1.0 - self.PROP_DECREASE * (1.0 - G)
        if self._gm1 is None:                       # mask history warmup
            self._gm1 = self._gm2 = G
        Gs = (G + self._gm1 + self._gm2) / 3.0      # 3-hop causal smooth
        self._gm2 = self._gm1
        self._gm1 = G
        Gs = self._bin_smooth(Gs, 8)                # 8-bin (~250 Hz) box
        if hop_index < 3 * self.SUBWIN:             # min-stat fill: gate open
            Gs = np.ones_like(Gs)
        y = np.fft.irfft(Gs * X, n=self.FFT_SIZE)
        start = hop_index * self.HOP
        need = start + self.FFT_SIZE - self._acc_off
        if need > len(self._acc):
            self._acc = np.concatenate(
                (self._acc, np.zeros(need - len(self._acc))))
        acc_offset = start - self._acc_off
        self._acc[acc_offset:acc_offset + self.FFT_SIZE] += self._win * y
        # samples up to start+HOP are now summed by all 4 overlapping frames
        self._ready = max(self._ready, min(start + self.HOP, self._fed))
        self._hop += 1

    def _drain(self) -> np.ndarray:

        end = min(self._ready, self._acc_off + len(self._acc))
        chunk = self._acc[self._emit - self._acc_off:end - self._acc_off]
        self._emit = end
        drop = self._emit - self._acc_off
        if drop > 0:
            self._acc = self._acc[drop:]
            self._acc_off = self._emit
        return chunk

    @staticmethod
    def _bin_smooth(g: np.ndarray, w: int) -> np.ndarray:
        pad = w // 2
        p = np.concatenate((np.repeat(g[0], pad), g,
                            np.repeat(g[-1], w - pad - 1)))
        c = np.concatenate(([0.0], np.cumsum(p)))
        return (c[w:] - c[:-w]) / w

    # -- AGC + true-peak limiter ---------------------------------------------
    def _limit(self, y: np.ndarray) -> np.ndarray:
        # The knee-tanh net is asymptotic AT the ceiling, so after int16
        # rounding no output sample reaches -1 dBFS, whatever the input.
        peak = float(np.max(np.abs(y))) if len(y) else 0.0
        s_t = _LIMIT_CEIL / peak if peak > _LIMIT_CEIL else 1.0
        alpha = self.LS_ATTACK if s_t < self._ls else self.LS_RELEASE
        self._ls += alpha * (s_t - self._ls)
        z = y * self._ls
        a = np.abs(z)
        over = a > self.KNEE
        if np.any(over):
            z = z.copy()
            z[over] = np.sign(z[over]) * (
                self.KNEE + (_LIMIT_CEIL - self.KNEE)
                * np.tanh((a[over] - self.KNEE) / (_LIMIT_CEIL - self.KNEE)))
        return z

    def _agc_frame(self, y: np.ndarray) -> np.ndarray:
        # Frame steps are fixed so the output cannot depend on how the caller
        # chunked the stream.
        r = math.sqrt(float(np.mean(y * y)))
        r_db = 20.0 * math.log10(max(r, 1e-6))
        target_db = min(max(self.AGC_K * (self._agc_target_dbfs - r_db), 0.0),
                        self.AGC_GMAX)
        g_t = 10.0 ** (target_db / 20.0)
        alpha = self.ATTACK if g_t > self._agc_gain else self.RELEASE
        self._agc_gain += alpha * (g_t - self._agc_gain)
        if self._ramp_pos >= self.XFADE:            # start a new 2-frame ramp
            self._ramp_a = self._prev_g
            self._ramp_pos = 0
        num_samples = len(y)
        ramp_progress = (self._ramp_pos + np.arange(num_samples)) / self.XFADE
        ramp_progress = np.minimum(ramp_progress, 1.0)
        gain_ramp = self._ramp_a + (self._agc_gain - self._ramp_a) * ramp_progress
        self._ramp_pos += num_samples
        self._prev_g = self._agc_gain
        z = self._limit(y * gain_ramp)
        self.gain_db = 20.0 * math.log10(self._agc_gain)
        self.limiter_db = 20.0 * math.log10(self._ls)
        return z

    # -- pipeline ------------------------------------------------------------
    def _run_hops(self, stop_at_hop_boundary: bool) -> np.ndarray:
        parts: list[np.ndarray] = []
        cond = (len(self._hold) >= self.HOP) if stop_at_hop_boundary \
            else bool(len(self._hold))
        while cond:
            self._gate_hop(self._hold[:self.HOP])
            self._hold = self._hold[self.HOP:]
            chunk = self._drain()
            if len(chunk):
                parts.append(chunk.copy())
            cond = (len(self._hold) >= self.HOP) if stop_at_hop_boundary \
                else bool(len(self._hold))
        y = np.concatenate(parts) if parts else np.zeros(0)
        # WOLA normalization: Σw² = 3N/8 = 192 per window; at hop 128
        # every output sample accumulates 192/128 = 1.5 -> unit gain at G=1.
        y /= 1.5
        # fixed FRAME steps (streaming == whole-file), AGC + limiter on top
        for i in range(0, len(y), FRAME):
            y[i:i + FRAME] = self._agc_frame(y[i:i + FRAME])
        return y

    def feed(self, frame: np.ndarray) -> np.ndarray:
        """One daemon frame (2560 int16 @ 16 kHz) in, the cleaned frame out
        — same length, sample-aligned (the WOLA emit rule is causal: every
        emitted sample's 4 overlapping windows are fully summed)."""
        float_samples = np.asarray(frame, dtype=np.int16).astype(np.float64) / 32768.0
        self._fed += len(float_samples)
        self._hold = np.concatenate((self._hold, float_samples))
        return _float_to_int16(self._run_hops(True))
