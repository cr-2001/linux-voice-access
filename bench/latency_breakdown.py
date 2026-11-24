#!/usr/bin/env python3
"""latency_breakdown.py — per-stage latency report for the debug captures.

Reads the five capture sessions under debug-captures/session-*/ (READ-ONLY —
never writes there) and answers one question with numbers: when the user stops
speaking, how long until the pipeline closes the segment, and how much of that
wait is the configured end_silence_s window versus compute.

Two kinds of numbers, deliberately kept apart:

  LOGGED   — everything events.jsonl carries: wall-clock ``ts`` per event and
             the engine ``ms`` inside the transcribe event. Stage gaps between
             events are pure log arithmetic.
  ESTIMATED — the true end of speech per segment, from the continuous chunk
             WAVs: 10 ms frame RMS (16 kHz mono s16le). Per segment, the
             noise floor = median RMS in [offset+0.4 s, offset+1.4 s] — the
             tail of the silence window the VAD itself just accepted — and
             the speech threshold = max(Otsu split of the segment window's
             log-RMS histogram, 1.15*floor). The last frame at/above the
             threshold in [onset, offset] ends the speech; the close
             wall-time minus that anchor (mapped through the sample clock)
             is the silence-wait share. Segments whose window p90 stays below
             2.5*floor (speech indistinguishable from noise by energy alone)
             anchor at the offset sample and are counted separately.
             Session-wide p20 floor is the fallback when a segment sits too
             close to EOF for a tail sample.

The wall-clock↔sample mapping assumes the live mic sample clock runs at real
rate from session_open; each session's recorder_eof/close frame count versus
its wall span is printed so the reader can see the drift is small (<1%).

sherpa seg.samples semantics, measured from these logs (not assumed): the
vad_offset sample sits ~0.1 s AFTER the RMS-estimated true speech end, and
the vad_offset WALL time sits ~1.6-1.9 s after that same audio instant — so
seg.samples (hence raw_end = onset + len(samples)) tracks the true end of
speech and the extra ~1.5 s is the end_silence wait, not samples content.
Prove it again:  ../.venv/bin/python bench/latency_breakdown.py

p95 is nearest-rank: the value at ceil(0.95*n) in the sorted list (1-based).

Usage: cd /project/voicectl && .venv/bin/python bench/latency_breakdown.py
Output: stdout tables only. Deterministic given the (frozen) capture dirs.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
CAPTURES = REPO / "debug-captures"
SAMPLE_RATE = 16000
FRAME = 160  # 10 ms RMS frames
ABS_SPEECH_FLOOR = 0.01   # absolute floor used only with the fixed-multiple fallback
RELATIVE_FLOOR_PCT = 20   # noise-floor percentile over all session frames


def parse_ts(s: str) -> float:
    """ISO-8601 '...Z' -> POSIX seconds."""
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def load_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def tolerant_wav_samples(path: Path) -> np.ndarray:
    """PCM s16le mono payload, tolerating placeholder RIFF sizes on killed runs.

    The debuglog contract says every reader must find the 'data' chunk-id and
    read to EOF instead of trusting the size fields; a truncated final sample
    is dropped.
    """
    raw = path.read_bytes()
    i = raw.find(b"data", 12)
    if i < 0:
        raise ValueError(f"no data chunk in {path}")
    payload = raw[i + 4 + 4:]
    n = len(payload) - (len(payload) % 2)
    return np.frombuffer(payload[:n], dtype="<i2")


class SessionAudio:
    """Global-sample view over one session's chunk-NNN.wav files.

    Chunk N covers global samples [N*CHUNK_SAMPLES, (N+1)*CHUNK_SAMPLES) per
    the debuglog contract; chunks are cached as int16, converted on slice.
    """

    CHUNK_SAMPLES = 300 * SAMPLE_RATE  # debuglog.DEFAULT_CHUNK_S * SAMPLE_RATE

    def __init__(self, session_dir: Path):
        self.dir = session_dir
        self._cache: dict[int, np.ndarray] = {}

    def chunk(self, n: int) -> np.ndarray | None:
        if n not in self._cache:
            p = self.dir / f"chunk-{n:03d}.wav"
            if not p.exists():
                return None
            self._cache[n] = tolerant_wav_samples(p)
        return self._cache[n]

    def slice(self, lo: int, hi: int) -> np.ndarray:
        """float64 samples in [lo, hi), clipped to available audio."""
        out = []
        pos = lo
        while pos < hi:
            c = pos // self.CHUNK_SAMPLES
            buf = self.chunk(c)
            if buf is None:
                break
            a = pos - c * self.CHUNK_SAMPLES
            if a >= len(buf):  # window starts past this chunk's EOF
                break
            b = min(hi - c * self.CHUNK_SAMPLES, len(buf))
            out.append(buf[a:b].astype(np.float64) / 32768.0)
            if len(buf) < self.CHUNK_SAMPLES:
                break  # short chunk = end of capture (contract: middles are full)
            pos = c * self.CHUNK_SAMPLES + len(buf)
        return np.concatenate(out) if out else np.empty(0)

    def frame_rms(self, lo: int, hi: int) -> tuple[np.ndarray, int]:
        """Per-10ms RMS over [lo, hi); returns (values, base_sample)."""
        base = lo - (lo % FRAME)
        x = self.slice(base, hi)
        n = len(x) // FRAME
        if n == 0:
            return np.empty(0), base
        return np.sqrt((x[: n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1)), base


TAIL_LO, TAIL_HI = 0.4, 1.4          # seconds, see module docstring
FLOOR_GUARD = 1.15        # threshold never below this multiple of the tail floor
FALLBACK_MULT = 3.0       # fixed multiple used when a window is too short for Otsu
RESOLVE_MULT = 2.5        # p90 of window RMS must clear this * floor, else offset-anchor
OTSU_BINS = 64
MIN_OTSU_FRAMES = 20


def speech_threshold(rms: np.ndarray, floor: float) -> float:
    """Otsu split of the window's log-RMS histogram, guarded at FLOOR_GUARD*floor.

    Otsu handles sessions whose speech-to-tail-noise SNR is under ~10 dB
    (session-20261123T233329: noise 0.03, speech peak 0.077 — no fixed
    multiple of the floor clears the noise without eating the speech).
    The floor guard stops a noise-only window from self-selecting a sub-noise
    cut. Both inputs are per-segment, so the estimate stays deterministic.
    """
    v = np.log10(rms + 1e-9)
    lo, hi = float(v.min()), float(v.max())
    if len(rms) < MIN_OTSU_FRAMES or hi <= lo:
        return max(FALLBACK_MULT * floor, ABS_SPEECH_FLOOR)
    hist, edges = np.histogram(v, bins=OTSU_BINS, range=(lo, hi))
    p = hist.astype(np.float64) / hist.sum()
    omega = np.cumsum(p)
    mu = np.cumsum(p * (edges[:-1] + edges[1:]) / 2)
    var = ((mu[-1] * omega - mu) ** 2 / np.maximum(omega * (1.0 - omega), 1e-12))
    otsu = 10.0 ** float((edges[:-1] + edges[1:])[int(np.argmax(var))] / 2)
    return max(otsu, FLOOR_GUARD * floor)


def seg_floor(audio: SessionAudio, offset: int, next_onset: int | None,
              session_floor: float) -> tuple[float, bool]:
    """Noise floor from the silence window the VAD just accepted.

    Tail is [offset+TAIL_LO, min(offset+TAIL_HI, next_onset)]; Returns
    (floor, used_session_fallback); fallback when too few clean frames.
    """
    hi = offset + int(TAIL_HI * SAMPLE_RATE)
    if next_onset is not None:
        hi = min(hi, next_onset)
    rms, _ = audio.frame_rms(offset + int(TAIL_LO * SAMPLE_RATE), hi)
    if len(rms) < 8:
        return session_floor, True
    return float(np.median(rms)), False


def est_speech_end(audio: SessionAudio, onset: int, offset: int,
                   floor: float) -> tuple[int, float, str]:
    """RMS-estimated true end of speech inside [onset, offset].

    Returns (end_sample, thr, anchor). anchor is "rms" when the last
    at/above-threshold frame is usable, "offset" when the segment's speech is
    too close to the noise floor to resolve by energy (window p90 below
    RESOLVE_MULT * floor — measured: clean sessions run 3-30x, the one noisy
    session 1.5-2.4x) and the VAD's own end point is used instead, and
    "empty" when no audio covers the window.
    """
    rms, base = audio.frame_rms(onset, offset)
    if len(rms) == 0:
        return offset, 0.0, "empty"
    thr = speech_threshold(rms, floor)
    if np.percentile(rms, 90) < RESOLVE_MULT * floor:
        return offset, thr, "offset"
    above = np.nonzero(rms >= thr)[0]
    if len(above) == 0:
        return offset, thr, "offset"
    return base + int(above[-1] + 1) * FRAME, thr, "rms"


def med_p95(vals: list[float]) -> str:
    if not vals:
        return "  --  /  -- "
    s = sorted(vals)
    med = s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2
    p95 = s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]
    return f"{med:6.0f} /{p95:6.0f}"


def fmt_col(label: str, vals: list[float]) -> str:
    return f"  {label:<28}{med_p95(vals)}"


def seconds(s: list) -> list[float]:
    return [v * 1000.0 for v in s]


def analyse(session_dir: Path) -> dict:
    evs = load_events(session_dir / "events.jsonl")
    open_ev = evs[0]
    assert open_ev["ev"] == "session_open", session_dir
    close_ev = next(e for e in evs if e["ev"] == "session_close")
    t_open, t_close = parse_ts(open_ev["ts"]), parse_ts(close_ev["ts"])
    frames = close_ev["frames"]
    audio_s = frames * 0.16  # recorder frame = 160 ms; close ts ~= last frame

    rows: list[dict] = []
    by_g: dict[str, dict] = {}
    for e in evs:
        g = e.get("g")
        if g is None:
            continue
        r = by_g.setdefault(g, {})
        r[e["ev"]] = e
    audio = SessionAudio(session_dir)

    # Session-wide p20 floor: fallback only, per-segment tail floor wins.
    all_frames: list[np.ndarray] = []
    n = 0
    while audio.chunk(n) is not None:
        rms, _ = audio.frame_rms(n * SessionAudio.CHUNK_SAMPLES,
                                 n * SessionAudio.CHUNK_SAMPLES + len(audio.chunk(n)))
        all_frames.append(rms)
        n += 1
    session_floor = float(np.percentile(np.concatenate(all_frames), RELATIVE_FLOOR_PCT))

    gs = sorted(by_g, key=lambda g: by_g[g].get("vad_onset", {}).get("sample", 0))
    n_fallback = 0
    for gi, g in enumerate(gs):
        r = by_g[g]
        if "vad_offset" not in r or not r["vad_offset"].get("emitted", False):
            continue
        onset_s = r["vad_onset"]["sample"]
        offset_s = r["vad_offset"]["sample"]
        next_onset = None
        if gi + 1 < len(gs):
            next_onset = by_g[gs[gi + 1]].get("vad_onset", {}).get("sample")
        floor, fb = seg_floor(audio, offset_s, next_onset, session_floor)
        n_fallback += fb
        est_end, thr, anchor = est_speech_end(audio, onset_s, offset_s, floor)
        row = {
            "g": g,
            "why": r["vad_offset"].get("why"),
            "onset": onset_s,
            "offset": offset_s,
            "est_end": est_end,
            "anchor": anchor,
            "thr": thr,
            "floor": floor,
            "close_ts": parse_ts(r["vad_offset"]["ts"]),
            "rms_end_gap_ms": None if anchor != "rms" else (offset_s - est_end) / SAMPLE_RATE * 1000.0,
            "decode_ms": r.get("transcribe", {}).get("ms"),
        }
        wall_est = t_open + est_end / SAMPLE_RATE * (t_close - t_open) / audio_s
        row["speech_to_close"] = row["close_ts"] - wall_est
        if "segment_emit" in r:
            row["close_to_emit"] = parse_ts(r["segment_emit"]["ts"]) - row["close_ts"]
        if "segment_emit" in r and "transcribe" in r:
            row["emit_to_transcribe"] = parse_ts(r["transcribe"]["ts"]) - parse_ts(r["segment_emit"]["ts"])
        if "transcribe" in r and "deliver" in r:
            row["transcribe_to_deliver"] = parse_ts(r["deliver"]["ts"]) - parse_ts(r["transcribe"]["ts"])
        if "deliver" in r:
            row["close_to_deliver"] = parse_ts(r["deliver"]["ts"]) - row["close_ts"]
            if "speech_to_close" in row:
                row["speech_to_deliver"] = row["close_to_deliver"] + row["speech_to_close"]
        rows.append(row)

    wall_minus_audio = [(r["close_ts"] - t_open) - r["offset"] / SAMPLE_RATE for r in rows]
    routes: dict[str, int] = {}
    for e in evs:
        if e["ev"] == "deliver":
            routes[e.get("route", "?")] = routes.get(e.get("route", "?"), 0) + 1
    return {
        "name": session_dir.name,
        "cfg": open_ev["cfg"],
        "t_open": t_open,
        "t_close": t_close,
        "frames": frames,
        "n_segments": len(rows),
        "n_flush": sum(1 for r in rows if r["why"] != "end_silence"),
        "n_rms": sum(1 for r in rows if r["anchor"] == "rms"),
        "n_offset_anchor": sum(1 for r in rows if r["anchor"] != "rms"),
        "floor": session_floor,
        "n_fallback": n_fallback,
        "routes": routes,
        "rows": rows,
        "drift_pct": (audio_s / (t_close - t_open) - 1.0) * 100.0,
        "wall_minus_audio_ms": seconds(wall_minus_audio),
    }


def stage_stats(rows: list[dict]) -> list[str]:
    return [
        fmt_col("decode (logged transcribe ms)", [r["decode_ms"] for r in rows if r["decode_ms"] is not None]),
        fmt_col("close->emit (logged)", seconds([r["close_to_emit"] for r in rows if "close_to_emit" in r])),
        fmt_col("emit->transcribe (logged)", seconds([r["emit_to_transcribe"] for r in rows if "emit_to_transcribe" in r])),
        fmt_col("transcribe->deliver (logged)", seconds([r["transcribe_to_deliver"] for r in rows if "transcribe_to_deliver" in r])),
        fmt_col("close->deliver (logged)", seconds([r["close_to_deliver"] for r in rows if "close_to_deliver" in r])),
        fmt_col("rms_end->offset (est)", [r["rms_end_gap_ms"] for r in rows if r["rms_end_gap_ms"] is not None]),
        fmt_col("speech_end->close (est wall)", seconds([r["speech_to_close"] for r in rows if "speech_to_close" in r])),
        fmt_col("speech_end->deliver (est wall)", seconds([r["speech_to_deliver"] for r in rows if "speech_to_deliver" in r])),
    ]


def main() -> int:
    dirs = sorted(d for d in CAPTURES.glob("session-*") if (d / "events.jsonl").exists())
    if not dirs:
        print(f"no sessions under {CAPTURES}")
        return 1
    results = [analyse(d) for d in dirs]

    print(f"latency_breakdown — {len(dirs)} sessions under {CAPTURES}")
    print(f"RMS estimator: {FRAME}-sample frames; per-segment noise floor = median RMS in "
          f"[offset+{TAIL_LO}, offset+{TAIL_HI}] s of the accepted silence window "
          f"(fallback session p{RELATIVE_FLOOR_PCT}); speech threshold = "
          f"max(Otsu of window log-RMS, {FLOOR_GUARD}*floor); speech end = last frame above it "
          f"in [onset, offset]; unresolvable segments (window p90 < {RESOLVE_MULT}*floor) anchor "
          f"at the offset sample itself")
    print("All values ms, med/p95 (p95 = nearest-rank ceil(0.95*n)).\n")

    hdr = f"  {'stage':<28}{'  med /   p95'}"
    for res in results:
        end_sil = res["cfg"].get("end_silence_s")
        span = res["t_close"] - res["t_open"]
        print(f"== {res['name']}  (engine={res['cfg'].get('engine')} mode={res['cfg'].get('mode')} "
              f"end_silence_s={end_sil})")
        print(f"  segments={res['n_segments']}  why!=end_silence={res['n_flush']}  "
              f"anchor=rms:{res['n_rms']}/offset:{res['n_offset_anchor']}  "
              f"floor-fallbacks={res['n_fallback']}  routes={res['routes']}")
        floors = sorted(r["floor"] for r in res["rows"])
        thrs = sorted(r["thr"] for r in res["rows"])
        print(f"  span={span:.1f}s  recorder_frames={res['frames']}  clock_drift={res['drift_pct']:+.2f}%  "
              f"seg_floor(med)={floors[len(floors)//2] if floors else 0:.5f}  "
              f"seg_thr(med)={thrs[len(thrs)//2] if thrs else 0:.5f}  "
              f"(noise vs speech cut; fallback_floor={res['floor']:.5f})")
        print(f"  close_ts - offset_sample_time: {med_p95(res['wall_minus_audio_ms'])} "
              f"(= end_silence + capture/queue overhead)")
        print(hdr)
        print("\n".join(stage_stats(res["rows"])))
        print()

    all_rows = [r for res in results for r in res["rows"]]
    all_rows = [r for r in all_rows if r["why"] == "end_silence"]
    print(f"== OVERALL  ({len(all_rows)} end_silence segments across {len(results)} sessions)")
    print(hdr)
    print("\n".join(stage_stats(all_rows)))

    s2c = sorted(r["speech_to_close"] for r in all_rows if "speech_to_close" in r)
    thr_s = float(results[0]["cfg"].get("end_silence_s", 1.5))
    half = len(s2c) // 2
    med_s2c = s2c[half] if len(s2c) % 2 else (s2c[half - 1] + s2c[half]) / 2
    print("\nHEADLINE")
    print(f"  median end-of-speech -> VAD close: {med_s2c * 1000:.0f} ms")
    print(f"  configured end_silence_s: {thr_s:.1f} s = {thr_s / med_s2c * 100:.0f}% of it "
          f"(remaining {med_s2c * 1000 - thr_s * 1000:.0f} ms = frame quantization + capture/queue)")
    gaps = [r["rms_end_gap_ms"] for r in all_rows if r["rms_end_gap_ms"] is not None]
    print(f"  vad_offset sample sits median {np.median(gaps):.0f} ms of audio after the RMS "
          f"speech end — seg.samples does NOT include the trailing silence window")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
