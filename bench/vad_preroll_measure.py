#!/usr/bin/env python
"""bench/vad_preroll_measure.py — HS-76.7 measurement: how low must the VAD
confirmation floor go for bare single words, and how big must the preroll
ring be (owner complaint: "down" alone never activates; "page down" arrives
as "down").

One run answers three questions with the REAL detector (sherpa silero v5 via
StreamVad, threshold 0.3, end_silence_s 1.5 — the live config):

1. words: bare "page" and "down" are carved IN MEMORY out of every
   'page down' fixture (tests/fixtures/pagedown/gate_*.wav +
   pagedown-noisy-raw/n*.wav; the GUARD-DICTATION files are not two-word
   commands and are excluded). Trim rule:
     - speech span: the fixture is fed (plus 1.5 s silence) through
       StreamVad at threshold 0.3 / min_speech 0.10 / end_silence 0.5;
       span = first popped raw_start .. last popped raw_end (measured
       semantics: raw_start is the back-filled true onset, raw_end the
       true speech end — vad.py).
     - envelope: 10 ms RMS frames, dBFS. floor = 20th percentile of the
       whole file (quietest fifth = the file's own noise floor); level_in =
       90th percentile inside the VAD span; thr = floor + 0.45 *
       (level_in - floor) — a speech/noise split relative to THIS file,
       not an absolute dBFS guess; files with level_in - floor < 6 dB are
       SKIPPED (speech not separable from noise by RMS at all).
     - runs: maximal envelope runs above thr (runs < 40 ms dropped =
       plosive closures; gaps NOT merged — the inter-word gap in this
       corpus is as short as 20 ms).
     - inter-word VALLEY: the gap between consecutive runs that is largest
       among gaps of 20..250 ms whose deepest smoothed (70 ms) point lies
       within [span_start-60 ms, span_end+50 ms] (run lists additionally
       drop trailing runs starting past span_end+50 ms and runs detached
       from the speech body by > 200 ms of silence — post-utterance noise
       is not a word boundary). No valid gap -> the longest run is split
       at its deepest smoothed dip; dip < 2 dB or a split word > 0.85 s ->
       SKIP (reported, not counted — the gate-processed pagedown/ files
       are near-continuous RMS, a cut there is not trustworthy, so it is
       not made).
     - head word = onset (first run start) .. valley; tail word =
       valley - 50 ms .. end (last run end); the 50 ms keeps the tail
       word's plosive onset.
   Each bare word is fed surrounded by 1 s of silence as real 160 ms
   frames, plus 2 s of closing silence so a confirmed segment always
   pops inside the session, at every floor in {0.25, 0.20, 0.15, 0.10}.

2. lag: for every detected word, (SegmentBounds.raw_start - session lead)
   minus the word's own RMS onset (first envelope frame above the file
   threshold inside the clip), in ms — how far behind the true onset the
   detector's reported onset lands. This sizes the preroll ring.

3. noise: the quiet control capture (debug-captures/session-20261124T051724/
   chunk-*.wav, read-only, 300.64 s, replayed as ONE session, 160 ms
   frames) through the same StreamVad per floor; a popped segment = an
   open. The capture is not silent: events.jsonl records 12 vad_onset
   events for the live session (today's floor 0.25), so the live baseline
   is parsed and printed next to the raw replay count — a floor is noise
   CLEAN when it adds nothing over that baseline.

Output: trim table, per-word per-floor table, the floor x
{words-detected, noise-opens(+delta), onset-lag med/p95} summary, and the
recommendation: highest floor with all words detected and zero opens over
the live baseline, ring >= onset-lag p95 at that floor + MARGIN_S.

Verbatim output lives in bench/results/vad-preroll-2026-11-24.md.
Deterministic: fixed fixtures, fixed frame shape, no randomness.

Run:  cd /project/voicectl && VOICECTL_OFFLOAD=/offload/voicectl \
          .venv/bin/python bench/vad_preroll_measure.py
"""
from __future__ import annotations

import math
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl.stt.engines import SAMPLE_RATE, resolve_offload
from voicectl.vad import SegmentBounds, StreamVad

SR = SAMPLE_RATE
FLOORS = (0.25, 0.20, 0.15, 0.10)   # min_speech_duration candidates, seconds
THRESHOLD = 0.3                     # live owner config
END_SILENCE = 1.5                   # live owner config (static path)
FRAME_S = 0.16                      # recorder-shaped feed frame
LEAD_S = 1.0                        # silence around each bare word (spec)
TRAIL_S = 1.0
CLOSE_S = 2.0                       # extra tail so the pop lands inside the session
VALLEY_BACK_S = 0.05                # tail word starts this far before the valley
ENV_S = 0.01                        # RMS envelope frame
SPAN_FR = (0.5, 0.10)               # span probe: end_silence_s, min_speech_duration
MIN_RUN_S = 0.04                    # envelope runs this short are dropped
MIN_GAP_S = 0.02                    # inter-word gap bounds (corpus: 20-130 ms)
MAX_GAP_S = 0.25
MIN_SPAN_S = 0.25                   # a span shorter than this cannot split
MIN_SNR_DB = 6.0                    # p90-in-span above p20 floor to split at all
MIN_DIP_DB = 2.0                    # valley must sit this far below both sides
MAX_WORD_S = 0.85                   # a bare word longer than this = bad valley
MARGIN_S = 0.10                     # ring margin on top of onset-lag p95

FIXTURES = (
    ("pagedown", sorted((ROOT / "tests/fixtures/pagedown").glob("gate_*.wav"))),
    ("noisy-raw", sorted((ROOT / "tests/fixtures/pagedown-noisy-raw").glob("n*.wav"))),
)
CAPTURE = ROOT / "debug-captures/session-20261124T051724"
GUARDS_SKIPPED = sorted(p.name for p in
                        (ROOT / "tests/fixtures/pagedown").glob("guard_*.wav"))

ENV = int(ENV_S * SR)


def read_s16(path: Path) -> np.ndarray:
    """wav -> float32 mono samples in [-1, 1)."""
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        data = w.readframes(w.getnframes())
    return (np.frombuffer(data, dtype="<i2").astype(np.float32)) / 32768.0


def envelope_db(x: np.ndarray) -> np.ndarray:
    """10 ms RMS envelope in dBFS (silent tail frames dropped)."""
    n = len(x) - len(x) % ENV
    rms = np.sqrt(np.mean(x[:n].reshape(-1, ENV).astype(np.float64) ** 2, axis=1))
    return 20.0 * np.log10(rms + 1e-12)


def run_segments(e: np.ndarray, thr: float, lo: int, hi: int) -> list[list[int]]:
    """[start_frame, end_frame) runs above thr in [lo, hi), runs < MIN_RUN_S
    dropped, in time order. NO gap merging: the inter-word gap in this
    corpus is as short as 20 ms and must survive."""
    above = e[lo:hi] > thr
    runs: list[list[int]] = []
    i, n = 0, len(above)
    while i < n:
        if above[i]:
            j = i
            while j + 1 < n and above[j + 1]:
                j += 1
            if j - i + 1 >= int(MIN_RUN_S / ENV_S):
                runs.append([lo + i, lo + j + 1])
            i = j + 1
        else:
            i += 1
    return runs


def span_probe(sv: StreamVad, x: np.ndarray) -> list[SegmentBounds]:
    """Feed one fixture + 1.5 s silence; return the popped segments."""
    data = (np.clip(np.concatenate((x, np.zeros(int(1.5 * SR), np.float32))),
                    -1.0, 0.999) * 32768.0).astype("<i2").tobytes()
    sv.reset()
    segs: list[SegmentBounds] = []
    n = int(FRAME_S * SR) * 2
    for i in range(0, len(data), n):
        sv.feed(data[i:i + n])
        segs.extend(sv.bounds_out)
    sv.flush()
    segs.extend(sv.bounds_out)
    return segs


def trim_words(name: str, x: np.ndarray, sv: StreamVad) -> dict | None:
    """Apply the trim rule (see module docstring); dict with skip=reason if
    the file cannot be split into two trustworthy bare words."""
    segs = span_probe(sv, x)
    if not segs:
        return {"name": name, "skip": "no VAD segment at thr 0.3"}
    db = envelope_db(x)
    f0 = int(segs[0].raw_start / ENV)
    f1 = int(min(segs[-1].raw_end / ENV, len(db)))
    if f1 - f0 < int(MIN_SPAN_S / ENV_S):
        return {"name": name, "skip": f"span {(f1 - f0) * ENV_S:.2f}s < {MIN_SPAN_S}s"}
    floor = float(np.percentile(db, 20))
    inside = float(np.percentile(db[f0:f1], 90))
    if inside - floor < MIN_SNR_DB:
        return {"name": name,
                "skip": f"speech/noise spread {inside - floor:.1f} dB < {MIN_SNR_DB} dB"}
    thr = floor + 0.45 * (inside - floor)
    fr = lambda s: int(round(s / ENV_S))
    # runs live in the VAD span widened by onset back-fill / weak-end slack;
    # p20 floor and gap bounds, not the span, keep post-utterance noise out
    runs = run_segments(db, thr, max(0, f0 - fr(0.35)),
                        min(len(db), f1 + fr(0.15)))
    runs = [r for r in runs if r[0] <= f1 + fr(0.05)]      # trailing noise runs
    while len(runs) > 1 and runs[-1][0] - runs[-2][1] > fr(0.20):
        runs.pop()                                          # detached from speech
    if not runs:
        return {"name": name, "skip": f"no run above thr {thr:.1f} dBFS"}
    smooth = np.convolve(db, np.ones(7) / 7.0, mode="same")
    v_lo, v_hi = f0 - fr(0.06), f1 + fr(0.05)   # valley window: onset back-fill
    # candidates: valleys of gaps of 20..250 ms between consecutive runs
    cands = []
    for a, b in zip(runs, runs[1:]):
        g = b[0] - a[1]
        if fr(MIN_GAP_S) <= g <= fr(MAX_GAP_S):
            iv = a[1] + int(np.argmin(smooth[a[1]:b[0] + 1]))
            if v_lo <= iv <= v_hi:
                cands.append((g, a, b, iv))
    if cands:
        gap, a, b, iv = max(cands, key=lambda c: (c[0], c[3]))
        dip = min(smooth[a[0] + int(np.argmax(db[a[0]:a[1]]))],
                  smooth[b[0] + int(np.argmax(db[b[0]:b[1]]))]) - smooth[iv]
        how = f"gap {gap * ENV_S * 1000:.0f}ms"
    else:  # fused run: split it at its deepest smoothed dip
        r = max(runs, key=lambda r: r[1] - r[0])
        lo, hi = r[0] + fr(0.15), r[1] - fr(0.15)
        if hi <= lo:
            return {"name": name, "skip": f"longest run {(r[1] - r[0]) * ENV_S:.2f}s "
                                          f"— cannot hold two words"}
        iv = lo + int(np.argmin(smooth[lo:hi + 1]))
        dip = min(smooth[lo:iv + 1].max(), smooth[iv:hi + 1].max()) - smooth[iv]
        how = "dip"
    if dip < MIN_DIP_DB:
        return {"name": name,
                "skip": f"inter-word dip {dip:.1f} dB ({how}) < {MIN_DIP_DB} dB"}
    onset, end = runs[0][0], runs[-1][1]
    head = x[onset * ENV: iv * ENV]
    tail = x[max(0, iv * ENV - int(VALLEY_BACK_S * SR)): end * ENV]
    if len(head) / SR > MAX_WORD_S or len(tail) / SR > MAX_WORD_S:
        return {"name": name,
                "skip": f"cut spans head {len(head) / SR:.2f}s / tail "
                        f"{len(tail) / SR:.2f}s > {MAX_WORD_S}s — valley wrong"}
    tail_above = np.flatnonzero(envelope_db(tail) > thr)
    on = int(tail_above[0]) if tail_above.size else 0
    return {
        "name": name, "skip": None,
        "span_s": (f0 / 100.0, f1 / 100.0), "thr_db": thr, "how": how,
        "valley_s": iv * ENV_S, "dip_db": float(dip),
        "onset_s": onset * ENV_S, "end_s": end * ENV_S,
        "head": head, "tail": tail,
        "tail_pre_onset_s": on * ENV_S,  # silence before the tail word's own onset
    }


def session_bytes(word: np.ndarray) -> bytes:
    """1 s silence + word + 1 s silence + 2 s closing silence, s16le."""
    sil = np.zeros(int((TRAIL_S + CLOSE_S) * SR), dtype=np.float32)
    lead = np.zeros(int(LEAD_S * SR), dtype=np.float32)
    x = np.concatenate((lead, word, sil))
    return (np.clip(x, -1.0, 0.999) * 32768.0).astype("<i2").tobytes()


def feed_all(sv: StreamVad, data: bytes) -> list[SegmentBounds]:
    """Feed data as 160 ms frames (+ a final flush); all popped segments."""
    n = int(FRAME_S * SR) * 2
    bounds: list[SegmentBounds] = []
    for i in range(0, len(data), n):
        sv.feed(data[i:i + n])
        bounds.extend(sv.bounds_out)
    sv.flush()
    bounds.extend(sv.bounds_out)
    return bounds


def percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    k = (len(s) - 1) * q
    f, c = int(math.floor(k)), int(math.ceil(k))
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def main() -> None:
    model = resolve_offload() / "models/silero_vad.onnx"
    assert model.is_file(), f"missing {model}"
    chunk_files = sorted(p for p in CAPTURE.glob("chunk-*.wav"))
    live_opens = sum(1 for line in open(CAPTURE / "events.jsonl")
                     if '"vad_onset"' in line)

    print(f"# vad_preroll_measure 2026-11-24 — model {model}")
    print(f"config: threshold {THRESHOLD}, end_silence_s {END_SILENCE} (static), "
          f"feed {FRAME_S * 1000:.0f} ms frames, floors {FLOORS}")
    print("trim rule: VAD span (thr 0.3 / min_speech 0.10 / end_silence 0.5) -> "
          "10 ms RMS envelope; thr = p20_floor + 0.45*(p90_span - p20_floor), skip "
          "if spread < 6 dB; runs above thr (40 ms min, trailing/detached >200ms "
          "noise runs dropped); valley = deepest point of the largest 20..250 ms "
          "inter-run gap inside [span-60ms, span+50ms] (fallback: deepest >=2 dB "
          "dip of the longest run, skip if a word > 0.85 s); head = onset..valley; "
          "tail = valley-50ms..end")
    print(f"skipped non-command fixtures: {', '.join(GUARDS_SKIPPED)}")

    # ---- 1. derive bare words -------------------------------------------
    print("\n## trim table (per fixture file)")
    print("file                 vad_span(s)   thr_dBFS valley  dip_db  how       "
          "onset    end      head(s)  tail(s)  tail_lead(s)")
    words: list[dict] = []
    skips: list[dict] = []
    probe = StreamVad(end_silence_s=SPAN_FR[0], threshold=THRESHOLD,
                      min_speech_duration=SPAN_FR[1])
    for tag, files in FIXTURES:
        for path in files:
            w = trim_words(f"{tag}/{path.name}", read_s16(path), probe)
            if w["skip"]:
                print(f"{w['name']:<20} SKIPPED: {w['skip']}")
                skips.append(w)
                continue
            print(f"{w['name']:<20} {w['span_s'][0]:5.2f}-{w['span_s'][1]:4.2f}  "
                  f"{w['thr_db']:>8.1f} {w['valley_s']:>7.2f} {w['dip_db']:>6.1f}  "
                  f"{w['how']:<9} {w['onset_s']:>7.2f} {w['end_s']:>6.2f}  "
                  f"{len(w['head']) / SR:>7.3f}  {len(w['tail']) / SR:>7.3f}  "
                  f"{w['tail_pre_onset_s']:>9.3f}")
            words.append({"label": f"{w['name']} head", "x": w["head"],
                          "rms_on": 0, "dur": len(w["head"]) / SR})
            words.append({"label": f"{w['name']} tail", "x": w["tail"],
                          "rms_on": int(w["tail_pre_onset_s"] * SR),
                          "dur": len(w["tail"]) / SR})
    probe.close()

    # ---- 2+3. detection + lag per floor; noise replay --------------------
    per_floor: dict[float, dict] = {}
    for floor in FLOORS:
        sv = StreamVad(end_silence_s=END_SILENCE, threshold=THRESHOLD,
                       min_speech_duration=floor)
        for w in words:
            sv.reset()
            bounds = feed_all(sv, session_bytes(w["x"]))
            w.setdefault("floors", {})[floor] = bounds
        detected = sum(1 for w in words if w["floors"][floor])
        lags = [1000.0 * ((b[0].raw_start - int(LEAD_S * SR)) - w["rms_on"]) / SR
                for w in words for b in [w["floors"][floor]] if b]

        noise_opens = 0
        for path in chunk_files:
            with wave.open(str(path), "rb") as wav:
                data = wav.readframes(wav.getnframes())
            if path == chunk_files[0]:
                sv.reset()          # one continuous session, like the live daemon
            noise_opens += len(feed_all(sv, data))
        per_floor[floor] = {"det": detected, "false": noise_opens, "lags": lags}
        sv.close()

    print("\n## per-word detection (Y = segment popped; lag ms = raw_start - RMS onset)")
    header = "word                        dur(s) " + "".join(f"| {f:.2f}      " for f in FLOORS)
    print(header)
    for w in words:
        row = f"{w['label']:<27} {w['dur']:>6.3f}  "
        for floor in FLOORS:
            b = w["floors"][floor]
            if b:
                lag = 1000.0 * (b[0].raw_start - int(LEAD_S * SR) - w["rms_on"]) / SR
                row += f"| Y {lag:>7.1f}  "
            else:
                row += "| -          "
        print(row)

    print("\n## noise replay: " + " / ".join(p.name for p in chunk_files))
    total = sum(wave.open(str(p)).getnframes() for p in chunk_files)
    print(f"quiet control, one session, {total / SR:.2f} s fed at threshold {THRESHOLD}")
    print(f"live baseline (events.jsonl vad_onset at today's floor 0.25): {live_opens} opens")

    print(f"\n## summary ({len(words)} bare words from "
          f"{len(words) // 2} files, {len(skips)} files unsplit)")
    print("floor  words-detected  noise-opens(+delta)  onset-lag med(ms)  onset-lag p95(ms)")
    for floor in FLOORS:
        d = per_floor[floor]
        med = percentile(d["lags"], 0.5) if d["lags"] else float("nan")
        p95 = percentile(d["lags"], 0.95) if d["lags"] else float("nan")
        print(f"{floor:.2f}   {d['det']:>3}/{len(words):<3}        "
              f"{d['false']:>4} ({d['false'] - live_opens:+d})     "
              f"{med:>10.1f}        {p95:>10.1f}")

    print("\n## recommendation")
    ok = [f for f in FLOORS
          if per_floor[f]["det"] == len(words)
          and per_floor[f]["false"] == live_opens]
    if not ok:
        clean = [f for f in FLOORS if per_floor[f]["false"] == live_opens]
        best = max(clean, key=lambda f: (per_floor[f]["det"], f)) if clean else None
        print(f"NO floor detects all {len(words)} words AND adds zero opens over the "
              f"{live_opens}-open live baseline — the floor alone is not sufficient; "
              "see per-word table for which words need more (ring / threshold)")
        if best is None:
            return
        det = per_floor[best]["det"]
        print(f"best partial: floor {best:.2f} detects {det}/{len(words)} with "
              f"{per_floor[best]['false']} noise opens (+0 vs baseline); lowering the "
              f"floor 0.25 -> {best:.2f} adds "
              f"{det - per_floor[FLOORS[0]]['det']} word(s) and no noise")
        p95 = percentile(per_floor[best]["lags"], 0.95)
        ring = math.ceil((p95 / 1000.0 + MARGIN_S) * 10) / 10
        print(f"preroll ring >= onset-lag p95 {p95:.1f} ms + margin {MARGIN_S:.2f} s "
              f"= {ring:.1f} s ({int(ring * SR)} samples)")
        return
    best = max(ok)
    p95 = percentile(per_floor[best]["lags"], 0.95)
    ring = math.ceil((p95 / 1000.0 + MARGIN_S) * 10) / 10
    print(f"min_speech_duration = {best:.2f} (highest floor with "
          f"{len(words)}/{len(words)} words detected and {live_opens} noise opens "
          f"= +0 over the live baseline)")
    print(f"preroll ring >= onset-lag p95 {p95:.1f} ms + margin {MARGIN_S:.2f} s "
          f"= {ring:.1f} s ({int(ring * SR)} samples)")


if __name__ == "__main__":
    main()
