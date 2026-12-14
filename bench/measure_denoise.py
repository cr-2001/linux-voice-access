#!/usr/bin/env python3
"""measure_denoise.py — HS-76.11 audio-cleanup candidate measurement.

Scores the four shortlisted cleanup candidates (research record
tests/bench/results/audio-cleanup-research-2026-11-24.md) against the raw control on
the three debug captures. Per candidate x session:

  (a) full-session replay: cleaned stream -> StreamVad(threshold=0.3) in
      160 ms frames (the bench/find_missed_utterances.py replay method), then
      every popped segment -> the daemon's parakeet engine; "empty" = the
      engine heard nothing (empty text);
  (b) noise-floor suppression: median envelope (debuganalyze.envelope) raw
      minus cleaned, dB (higher = more suppression);
  (c) speech preservation: p95 envelope delta cleaned - raw (want >= -2 dB);
  (d) per-160 ms-frame wall time p50/p95, single thread;
  (e) cleaned session audio -> <session>/cleaned-<candidate>.wav (16 kHz mono
      s16le). Sample count = raw ± the denoiser's hop latency; adapter
      residuals are queued, never dropped.

Plus the gate-fixture no-detrim check (AC#4 subset): each of the 12
tests/audio/pagedown/*.wav through each candidate (whole-file offline) and
through vosk exactly like tests/test_gate.py.

Run (from the repo root, venv python):
    .venv/bin/python bench/measure_denoise.py [--sessions A B C] [--out FILE]
Prints a summary and writes a JSON manifest next to the report.

Imports no voicectl engine at import time (bench/denoise_page_down.py imports
this module for its candidate builders). OMP_NUM_THREADS=1 is set before any
sherpa import — the vad.py pin_threads rule, honored for single-thread timing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from voicectl import debuganalyze as da               # noqa: E402
from voicectl.grammar import normalize                # noqa: E402
from voicectl.vad import StreamVad                    # noqa: E402

SR = da.SAMPLE_RATE
FRAME = 2560                    # 160 ms of s16le @ 16 kHz (the daemon frame)
FRAME_BYTES = FRAME * 2
THRESHOLD = 0.3                 # voicectl.toml:61 vad_threshold
END_SILENCE = 1.5               # the captures' session_open cfg value
MIN_SPEECH = 0.25               # StreamVad default (daemon default)
MODELS = REPO_ROOT / "bench/models"
FIXTURES = REPO_ROOT / "tests/audio/pagedown"
PHRASE = "page down"
SESSIONS = ("session-20261124T035131", "session-20261124T035709",
            "session-20261123T233329")

# Parakeet budget: if the raw/gtcrn/dspfloor transcriptions burn more than
# this, the remaining candidates report seg-text n/a (ticket fallback).
TRANSCRIBE_BUDGET_S = 600.0
# Order matters: the fallback set (raw, gtcrn, dspfloor) transcribes first.
CANDIDATE_ORDER = ("raw", "gtcrn", "dspfloor", "webrtc", "dpdfnet")
NN_HOP = {"gtcrn": 256, "dpdfnet": 160}   # frame_shift_in_samples (probed)


def percentile(sorted_vals: list[float], q: float) -> float:
    """Nearest-rank percentile on a pre-sorted list (find_missed's rule)."""
    idx = round(q * (len(sorted_vals) - 1))
    return sorted_vals[idx]


def f2i16(x: np.ndarray) -> np.ndarray:
    """float [-1,1] -> int16 with rounding and clipping."""
    return np.clip(np.rint(x * 32768.0), -32768, 32767).astype(np.int16)


# --------------------------------------------------------------- candidates

class Raw:
    """Control: the daemon's current input, unmodified."""
    name = "raw"

    def feed(self, frame: np.ndarray) -> np.ndarray:
        return frame

    def flush(self) -> np.ndarray:
        return np.zeros(0, np.int16)


class Webrtc:
    """webrtc-noise-gain 1.3.0: NS level 3, AGC DISABLED.

    Actual constructor kwargs (probed 2026-11-24 with help(AudioProcessor);
    the docs' name auto_gain_dbfs is not the kwarg):
        AudioProcessor(auto_gain=0, noise_suppression=3)
    auto_gain is the AGC target in dBFS (0-31); 0 disables the AGC.
    Process10ms(320 bytes) -> ProcessedAudioChunk(.audio bytes, .is_speech);
    is_speech is the legacy WebRTC VAD — ignored, silero stays authoritative.
    """
    name = "webrtc"
    BLOCK = 160                 # 10 ms @ 16 kHz; Process10ms is strict 320 B

    def __init__(self) -> None:
        import webrtc_noise_gain as w
        self._p = w.AudioProcessor(auto_gain=0, noise_suppression=3)
        self._hold = b""

    def feed(self, frame: np.ndarray) -> np.ndarray:
        buf = self._hold + frame.tobytes()
        n = len(buf) - len(buf) % (self.BLOCK * 2)
        self._hold = buf[n:]
        out = bytearray()
        for i in range(0, n, self.BLOCK * 2):
            out += self._p.Process10ms(buf[i:i + self.BLOCK * 2]).audio
        return np.frombuffer(bytes(out), dtype=np.int16).copy()

    def flush(self) -> np.ndarray:
        # A leftover < 10 ms block cannot enter Process10ms; it is kept as-is
        # (queue, never drop) so the session length is exact.
        out = np.frombuffer(self._hold, dtype=np.int16).copy()
        self._hold = b""
        return out


class OnlineNN:
    """sherpa-onnx OnlineSpeechDenoiser streaming adapter (GTCRN / DPDFNet).

    run() wants exactly frame_shift_in_samples (gtcrn 256, dpdfnet 160 —
    probed), so 160 ms frames are buffered and fed in hop-sized chunks; every
    sample run() returns is queued out to the caller (never dropped). At
    session end flush() settles the model state; the denoiser then releases
    nothing further (probed), so the cleaned stream is exactly one model hop
    shorter than the input — the ticket's accepted hop-latency difference.
    """

    def __init__(self, kind: str) -> None:
        import sherpa_onnx as so
        self.name = kind
        model = MODELS / ("gtcrn_simple.onnx" if kind == "gtcrn"
                          else "dpdfnet_baseline.onnx")
        model_cfg = getattr(so, "OfflineSpeechDenoiser%sModelConfig"
                            % ("Gtcrn" if kind == "gtcrn" else "DpdfNet"))(
            model=str(model))
        cfg = so.OnlineSpeechDenoiserConfig(
            model=so.OfflineSpeechDenoiserModelConfig(
                **{kind: model_cfg}, num_threads=1, provider="cpu"))
        self._d = so.OnlineSpeechDenoiser(cfg)
        self._fs = int(self._d.frame_shift_in_samples)
        self._hold = np.zeros(0, np.float32)

    def feed(self, frame: np.ndarray) -> np.ndarray:
        buf = np.concatenate((self._hold, frame.astype(np.float32) / 32768.0))
        n = len(buf) - len(buf) % self._fs
        self._hold = buf[n:]
        outs = []
        for i in range(0, n, self._fs):
            outs.append(np.asarray(self._d.run(buf[i:i + self._fs], SR).samples,
                                   dtype=np.float32))
        return f2i16(np.concatenate(outs)) if outs else np.zeros(0, np.int16)

    def flush(self) -> np.ndarray:
        self._d.flush()
        # One full hop is still buffered inside the model + the sub-hop tail
        # held here; the sub-hop tail passes through so the loss is exactly
        # one frame_shift.
        out, self._hold = self._hold, np.zeros(0, np.float32)
        return f2i16(out) if len(out) else np.zeros(0, np.int16)


class DspFloor:
    """Zero-dependency DSP floor — research §4 implemented exactly:
    §4.1 HP (closed-form Butterworth, DF2T, per-frame state), §4.2 minimum-
    statistics spectral gate (α=2.0 β=0.02 d=0.9, Med-FilterFast-style 3-subwin
    minima over a 3 s / 375-hop window, F=1.9m, WOLA), §4.3 ratio-preserving
    AGC (T=-20 dBFS, κ=0.6, Gmax=+12 dB, attack/release 0.05/0.01, 2-frame
    crossfade, tanh soft-clip). Two documented spec choices:
      * the one-pole PSD smoother uses α=1/5 (τ = 5 hops = 40 ms);
      * during the first 375 hops (3 s) the min-statistics window is still
        filling, so the gate holds OPEN there (G=1) — a fill-phase estimate
        m=S would clamp the mask to β and mute the session's first utterances.
    """
    name = "dspfloor"
    N = 512
    HOP = 128
    SUBWIN = 125                # 3 subwindows x 125 hops x 8 ms = 3.0 s
    ALPHA = 2.0                 # over-subtraction
    BETA = 0.02                 # mask floor (no-detrim guard)
    D = 0.9                     # prop_decrease mix
    EPS = 1e-12
    AGC_T = -20.0               # dBFS target
    AGC_K = 0.6
    AGC_GMAX = 12.0             # dB
    ATTACK = 0.05               # gain-up one-pole per 160 ms frame (τ≈3 s)
    RELEASE = 0.01              # gain-down (τ≈16 s)
    XFADE = 2 * FRAME           # 2-frame crossfade in samples

    def __init__(self) -> None:
        # §4.1 high-pass, closed form
        w = math.tan(math.pi * 80.0 / SR)
        k = w * w + math.sqrt(2.0) * w + 1.0
        self._b = np.array([1.0, -2.0, 1.0]) / k
        self._a = np.array([1.0, 2.0 * (w * w - 1.0) / k,
                            (w * w - math.sqrt(2.0) * w + 1.0) / k])
        self._s1 = 0.0
        self._s2 = 0.0
        n = self.N
        self._win = 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(n) / n))  # periodic Hann
        self._xwin = np.zeros(n)
        self._hold = np.zeros(0)
        self._s = None          # smoothed PSD (257,)
        self._m1 = self._m2 = self._m3 = None
        self._hop = 0
        self._gm1 = self._gm2 = None   # previous hop masks for the 3-hop smooth
        self._acc = np.zeros(0)        # WOLA accumulator
        self._acc_off = 0              # global sample index of _acc[0]
        self._emit = 0                 # next global sample index to emit
        self._ready = 0                # first not-yet-fully-summed index
        self._fed = 0                  # input samples fed (emit limit)
        # §4.3 AGC state
        self._g = 1.0
        self._ramp_a = 1.0
        self._ramp_pos = self.XFADE   # ramp complete -> next frame starts one
        self._prev_g = 1.0

    # -- §4.1 ----------------------------------------------------------------
    def _highpass(self, x: np.ndarray) -> np.ndarray:
        b0, b1, b2 = self._b
        a1, a2 = self._a[1], self._a[2]
        s1, s2 = self._s1, self._s2
        y = np.empty_like(x)
        for i in range(len(x)):
            xi = x[i]
            yi = b0 * xi + s1
            s1 = b1 * xi - a1 * yi + s2
            s2 = b2 * xi - a2 * yi
            y[i] = yi
        self._s1, self._s2 = s1, s2
        return y

    # -- §4.2 (one hop) ------------------------------------------------------
    def _gate_hop(self, c: np.ndarray) -> None:
        """Process one 128-sample hop (c shorter than a hop is zero-padded —
        the session tail; the emit limit _fed keeps padded samples out)."""
        if len(c) < self.HOP:
            c = np.concatenate((c, np.zeros(self.HOP - len(c))))
        k = self._hop
        self._xwin = np.concatenate((self._xwin[self.HOP:], c))
        frame = self._xwin
        x = self._highpass(frame)
        X = np.fft.rfft(x * self._win)
        P = X.real * X.real + X.imag * X.imag
        if self._s is None:
            self._s = P.copy()
        else:
            self._s += 0.2 * (P - self._s)          # one-pole, tau = 5 hops
        if self._m1 is None:                        # init min-stat at first hop
            self._m1 = self._s.copy()
            self._m2 = self._s.copy()
            self._m3 = self._s.copy()
        elif k % self.SUBWIN == 0:
            self._m3 = self._m2
            self._m2 = self._m1
            self._m1 = self._s.copy()
        else:
            np.minimum(self._m1, self._s, out=self._m1)
        m = np.median(np.stack([self._m1, self._m2, self._m3]), axis=0)
        F = 1.9 * m
        G = np.maximum((self._s - self.ALPHA * F) / (self._s + self.EPS),
                       self.BETA)
        G = 1.0 - self.D * (1.0 - G)
        if self._gm1 is None:                       # mask history warmup
            self._gm1 = self._gm2 = G
        Gs = (G + self._gm1 + self._gm2) / 3.0      # 3-hop causal smooth
        self._gm2 = self._gm1
        self._gm1 = G
        Gs = self._bin_smooth(Gs, 8)                # 8-bin (~250 Hz) box
        if k < 3 * self.SUBWIN:                     # min-stat fill: gate open
            Gs = np.ones_like(Gs)
        y = np.fft.irfft(Gs * X, n=self.N)
        start = k * self.HOP
        need = start + self.N - self._acc_off
        if need > len(self._acc):
            self._acc = np.concatenate(
                (self._acc, np.zeros(need - len(self._acc))))
        lo = start - self._acc_off
        self._acc[lo:lo + self.N] += self._win * y
        # samples up to start+HOP are now summed by all 4 overlapping frames
        self._ready = max(self._ready, min(start + self.HOP, self._fed))
        self._hop += 1

    def _drain(self) -> np.ndarray:
        """Take fully-summed emitted samples, trimming the accumulator."""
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

    # -- §4.3 ----------------------------------------------------------------
    def _agc(self, y: np.ndarray) -> np.ndarray:
        if len(y) == 0:
            return y
        r = math.sqrt(float(np.mean(y * y)))
        r_db = 20.0 * math.log10(max(r, 1e-6))
        target_db = min(max(self.AGC_K * (self.AGC_T - r_db), 0.0),
                        self.AGC_GMAX)
        g_t = 10.0 ** (target_db / 20.0)
        alpha = self.ATTACK if g_t > self._g else self.RELEASE
        self._g += alpha * (g_t - self._g)
        if self._ramp_pos >= self.XFADE:            # start a new 2-frame ramp
            self._ramp_a = self._prev_g
            self._ramp_pos = 0
        n = len(y)
        t = (self._ramp_pos + np.arange(n)) / self.XFADE
        t = np.minimum(t, 1.0)
        g = self._ramp_a + (self._g - self._ramp_a) * t
        self._ramp_pos += n
        self._prev_g = self._g
        return np.tanh(1.2 * g * y) / math.tanh(1.2)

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
        # §4.2 WOLA normalization: Σw² = 3N/8 = 192 per window; at hop 128
        # every output sample accumulates 192/128 = 1.5 -> unit gain at G=1.
        return self._agc(y / 1.5)

    def feed(self, frame: np.ndarray) -> np.ndarray:
        x = frame.astype(np.float64) / 32768.0
        self._fed += len(x)
        self._hold = np.concatenate((self._hold, x))
        return f2i16(self._run_hops(True))

    def flush(self) -> np.ndarray:
        y = self._run_hops(False)                   # zero-padded tail hops
        return f2i16(y) if len(y) else np.zeros(0, np.int16)


BUILDERS = {"raw": Raw, "gtcrn": lambda: OnlineNN("gtcrn"),
            "dpdfnet": lambda: OnlineNN("dpdfnet"), "webrtc": Webrtc,
            "dspfloor": DspFloor}


def clean_stream(cand, samples: array, ms_out: list[float]) -> array:
    """Whole session through one candidate instance; records per-frame wall
    ms; returns the cleaned int16 samples (queue, never drop)."""
    x = np.frombuffer(samples.tobytes(), dtype=np.int16)
    out_parts = []
    for i in range(0, len(x), FRAME):
        frame = x[i:i + FRAME]
        t0 = time.perf_counter()
        out = cand.feed(frame)
        ms_out.append((time.perf_counter() - t0) * 1e3)
        if len(out):
            out_parts.append(out)
    tail = cand.flush()
    if len(tail):
        out_parts.append(tail)
    return (array("h", np.concatenate(out_parts).tobytes()) if out_parts
            else array("h"))


def write_wav(samples: array, path: Path) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(samples.tobytes())


# ------------------------------------------------------------------ replay

def replay_vad(samples: array) -> list[dict]:
    """Full cleaned stream through StreamVad(threshold=0.3) in 160 ms frames
    (the find_missed_utterances.replay method); one row per popped segment."""
    vad = StreamVad(end_silence_s=END_SILENCE, threshold=THRESHOLD,
                    min_speech_duration=MIN_SPEECH)
    vad.reset()
    pcm = samples.tobytes()
    pops: list[dict] = []

    def drain(kind: str) -> None:
        for bnd in vad.bounds_out:
            lo = max(0, bnd.lo)
            hi = min(len(samples), bnd.hi)
            pops.append({"kind": kind, "raw_start": bnd.raw_start,
                         "raw_end": bnd.raw_end, "lo": lo, "hi": hi})

    for i in range(0, len(pcm), FRAME_BYTES):
        vad.feed(pcm[i:i + FRAME_BYTES])
        drain("end_silence")
    vad.flush()
    drain("flush")
    return pops


def transcribe_segments(eng, samples: array, pops: list[dict],
                        spent: dict) -> tuple[list[dict], bool]:
    """Parakeet over each popped segment; budget-aware — returns
    (rows, complete). 'empty' = engine heard nothing / empty text."""
    from voicectl.stt.engines import pcm_float
    rows = []
    for p in pops:
        seg = pcm_float(samples[p["lo"]:p["hi"]].tobytes())
        t0 = time.perf_counter()
        try:
            text = eng.transcribe((SR, seg)).strip()
        except Exception as e:                    # empty/degenerate input
            text = ""
            p["err"] = f"{type(e).__name__}: {e}"
        spent["s"] += time.perf_counter() - t0
        rows.append({"raw_start_s": round(p["raw_start"] / SR, 3),
                     "dur_s": round((p["raw_end"] - p["raw_start"]) / SR, 2),
                     "text": text, "empty": text == "",
                     "err": p.get("err")})
        if spent["s"] > TRANSCRIBE_BUDGET_S:
            return rows, False
    return rows, True


# ------------------------------------------------------- gate fixtures (AC#4)

def gate_fixtures(vosk) -> dict:
    """Each of the 12 pagedown fixtures through each candidate (whole-file
    offline) + vosk, exactly like tests/test_gate.py's real-vosk section."""
    from voicectl.commandgate import CommandGate
    from voicectl.stt.engines import pcm_float
    expected = json.loads((FIXTURES / "expected.json").read_text())
    gate = CommandGate(vosk)
    table: dict[str, dict] = {}
    for cand_name in CANDIDATE_ORDER:
        row = {"hits": 0, "guards_off": 0, "detail": {}}
        for name in sorted(expected):
            with wave.open(str(FIXTURES / name), "rb") as fh:
                assert (fh.getframerate(), fh.getnchannels(),
                        fh.getsampwidth()) == (SR, 1, 2), name
                body = fh.readframes(fh.getnframes())
            cand = BUILDERS[cand_name]()
            ms: list[float] = []
            out = clean_stream(cand, array("h", body), ms)
            norm = normalize(gate.text(pcm_float(out.tobytes())))
            fired = norm == normalize(PHRASE)
            exp = expected[name]["expect"] == PHRASE
            ok = fired == exp
            if exp:
                row["hits"] += fired
            else:
                row["guards_off"] += not fired
            row["detail"][name] = {"norm": norm, "ok": ok}
        row["pass"] = row["hits"] == 10 and row["guards_off"] == 2
        table[cand_name] = row
    return table


# ---------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench/measure_denoise.py")
    ap.add_argument("--sessions", nargs="*", default=list(SESSIONS),
                    help="session dir names under debug-captures/")
    ap.add_argument("--out", default=str(REPO_ROOT /
                    "tests/bench/results/audio-cleanup-2026-11-24.json"))
    ap.add_argument("--skip-gate", action="store_true")
    args = ap.parse_args(argv)

    from voicectl.stt.engines import ENGINES, get_engine, load_profile

    manifest: dict = {"started": time.strftime("%F %T"), "sessions": {},
                      "transcribe_budget_s": TRANSCRIBE_BUDGET_S,
                      "transcribe_spent_s": 0.0}

    # baseline live numbers from the captures' own events (context only)
    for sname in args.sessions:
        sess = da.read_session(REPO_ROOT / "debug-captures" / sname)
        manifest["sessions"].setdefault(sname, {})["live_events"] = {
            "vad_onsets": sum(1 for e in sess.events
                              if e.get("ev") == "vad_onset"),
            "empty_transcriptions": sum(
                1 for e in sess.events
                if e.get("ev") == "transcribe" and e.get("chars") == 0),
            "seconds": round(len(sess.samples) / SR, 1)}

    parakeet = get_engine("parakeet", load_profile(None))
    spent = {"s": 0.0}
    text_n_a: str | None = None
    raw_env_cache: dict[str, list[float]] = {}

    for cand_name in CANDIDATE_ORDER:
        manifest.setdefault("candidates", {})[cand_name] = {}
        for sname in args.sessions:
            sess = da.read_session(REPO_ROOT / "debug-captures" / sname)
            cand = BUILDERS[cand_name]()
            ms: list[float] = []
            cleaned = clean_stream(cand, sess.samples, ms)
            ms_sorted = sorted(ms)
            if sname not in raw_env_cache:
                raw_env_cache[sname] = da.envelope(sess.samples)
            raw_env = raw_env_cache[sname]
            clean_env = da.envelope(cleaned)
            raw_floor = statistics.median(raw_env)
            clean_floor = statistics.median(clean_env)
            raw_p95 = percentile(sorted(raw_env), 0.95)
            clean_p95 = percentile(sorted(clean_env), 0.95)
            pops = replay_vad(cleaned)
            wav = (REPO_ROOT / "debug-captures" / sname /
                   f"cleaned-{cand_name}.wav")
            write_wav(cleaned, wav)
            row = {
                "seconds": round(len(sess.samples) / SR, 1),
                "raw_samples": len(sess.samples),
                "cleaned_samples": len(cleaned),
                "length_delta_samples": len(cleaned) - len(sess.samples),
                "wav": str(wav),
                "onsets": len(pops),
                "floor_raw_db": round(raw_floor, 2),
                "floor_cleaned_db": round(clean_floor, 2),
                "suppression_db": round(raw_floor - clean_floor, 2),
                "p95_raw_db": round(raw_p95, 2),
                "p95_cleaned_db": round(clean_p95, 2),
                "p95_delta_db": round(clean_p95 - raw_p95, 2),
                "ms_frame_p50": round(percentile(ms_sorted, 0.5), 2),
                "ms_frame_p95": round(percentile(ms_sorted, 0.95), 2),
                "ms_total": round(sum(ms), 1),
            }
            if text_n_a is not None:
                row["segments"] = "seg-text n/a: " + text_n_a
            else:
                segs, ok = transcribe_segments(parakeet, cleaned, pops, spent)
                row["segments"] = segs
                row["empty"] = sum(1 for r in segs if r["empty"])
                if not ok:
                    text_n_a = ("budget %.0f s exceeded after %s/%s"
                                % (TRANSCRIBE_BUDGET_S, cand_name, sname))
            manifest["candidates"][cand_name][sname] = row
            print(f"[{cand_name:8s} {sname}] onsets={row['onsets']:3d} "
                  f"empties={row.get('empty', '-')} "
                  f"supp={row['suppression_db']:+6.2f} dB "
                  f"p95d={row['p95_delta_db']:+6.2f} dB "
                  f"p50={row['ms_frame_p50']:.2f} p95={row['ms_frame_p95']:.2f} "
                  f"ms/frame dl={row['length_delta_samples']}", flush=True)

    manifest["transcribe_spent_s"] = round(spent["s"], 1)
    if args.skip_gate:
        manifest["gate"] = "skipped (--skip-gate)"
    else:
        why = ENGINES["vosk"].missing_reason()
        if why:
            manifest["gate"] = f"n/a: vosk unavailable ({why})"
        else:
            manifest["gate"] = gate_fixtures(get_engine("vosk"))
            for c, r in manifest["gate"].items():
                print(f"[gate    {c:8s}] hits={r['hits']}/10 "
                      f"guards_off={r['guards_off']}/2 pass={r['pass']}",
                      flush=True)

    manifest["finished"] = time.strftime("%F %T")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1) + "\n")
    print("manifest:", out, "transcribe spent s:", manifest["transcribe_spent_s"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
