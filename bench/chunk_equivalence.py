#!/usr/bin/env python3
"""chunk_equivalence.py — HS-76.16 owner ruling: dynamic end-silence must not
change WHICH audio is emitted as one chunk, only WHEN short chunks land.

Replays the two long continuous owner captures, frame by frame at the real
160 ms recorder frame size, through two production StreamVad instances:

    static   StreamVad(end_silence_s=1.5)
    dynamic  StreamVad(1.5, dynamic_end_silence=True,
                       end_silence_short_s=0.5, end_silence_long_s=1.5,
                       long_after_s=2.0)

and diffs the emitted [raw_start, raw_end) boundary lists:
  identical            pairs whose start AND end agree within 20 ms (320 samples)
  boundary mismatch    paired by order (|Δstart| <= 0.25 s) but outside 20 ms —
                       the sample deltas are printed
  extra / missing      dynamic-only / static-only chunks
  emit-time delta      dynamic_clock - static_clock per matched pair, grouped
                       by chunk class (speech < 2.0 s = short, else long)

Sources are read-only: debug-captures/ is never written. Exit 0 iff every
session reports zero boundary mismatches AND zero extra/missing chunks.

Run:  VOICECTL_OFFLOAD=/offload/voicectl .venv/bin/python \
          bench/chunk_equivalence.py
"""
from __future__ import annotations

import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl.capture import FRAME_S
from voicectl.stt.engines import SAMPLE_RATE
from voicectl.vad import StreamVad

SR = SAMPLE_RATE
TOL_MATCH = int(0.25 * SR)   # pair-by-order window (loose, alignment only)
TOL_EQUAL = int(0.020 * SR)  # the ruling: chunk bounds within 20 ms
LONG_AFTER = 2.0             # short vs long chunk class, seconds of speech

SESSIONS = ("session-20261124T051724",   # quiet control session
            "session-20261124T035131")   # noisy command session


def session_stream(root: Path, sid: str) -> bytes:
    """Session audio = chunk-*.wav in order, s16le at 16 kHz (asserted)."""
    parts: list[bytes] = []
    for p in sorted(root.glob(f"debug-captures/{sid}/chunk-*.wav")):
        with wave.open(str(p), "rb") as w:
            assert (w.getframerate(), w.getnchannels(),
                    w.getsampwidth()) == (16000, 1, 2), f"{p}: not 16 kHz mono s16le"
            parts.append(w.readframes(w.getnframes()))
    assert parts, f"no chunk wavs for {sid}"
    return b"".join(parts)


def run_mode(stream: bytes, **kw) -> list[tuple[int, int, int]]:
    """One full session through a fresh StreamVad: [(clock_at_emit,
    raw_start, raw_end)], flush included (a pending tail is an emission)."""
    sv = StreamVad(**kw)
    sv.reset()
    out: list[tuple[int, int, int]] = []
    clock = 0
    frame_n = int(FRAME_S * SR) * 2
    for i in range(0, len(stream), frame_n):
        fr = stream[i:i + frame_n]
        clock += len(fr) // 2
        sv.feed(fr)
        out += [(clock, b.raw_start, b.raw_end) for b in sv.bounds_out]
    sv.flush()  # release any tail/pending at end of stream, session-absolute
    out += [(clock, b.raw_start, b.raw_end) for b in sv.bounds_out]
    sv.close()
    return out


def diff(name: str, stat: list, dyna: list) -> bool:
    used = [False] * len(dyna)
    pairs: list[tuple[tuple[int, int, int], int]] = []
    missing = []
    for s in stat:
        best = -1
        for j, d in enumerate(dyna):
            if not used[j] and abs(d[1] - s[1]) <= TOL_MATCH:
                best = j
                break
        if best < 0:
            missing.append(s)
        else:
            used[best] = True
            pairs.append((s, best))
    extra = [d for j, d in enumerate(dyna) if not used[j]]
    identical, mismatch = [], []
    for s, j in pairs:
        d = dyna[j]
        ds, de = d[1] - s[1], d[2] - s[2]
        (identical if abs(ds) <= TOL_EQUAL and abs(de) <= TOL_EQUAL
         else mismatch).append((s, d, ds, de))
    print(f"\n=== {name} ===")
    print(f"static chunks:  {len(stat)}")
    print(f"dynamic chunks: {len(dyna)}")
    print(f"identical (both bounds within {TOL_EQUAL} samples): {len(identical)}")
    print(f"boundary mismatches (paired, outside 20 ms): {len(mismatch)}")
    for s, d, ds, de in mismatch:
        print(f"  start={s[1]} end={s[2]}  vs  start={d[1]} end={d[2]}  "
              f"d_start={ds:+d} d_end={de:+d} samples")
    print(f"extra in dynamic: {len(extra)}")
    for d in extra:
        print(f"  clock={d[0]} start={d[1]} end={d[2]} ({(d[2]-d[1])/SR:.2f}s speech)")
    print(f"missing from dynamic (static-only): {len(missing)}")
    for s in missing:
        print(f"  clock={s[0]} start={s[1]} end={s[2]} ({(s[2]-s[1])/SR:.2f}s speech)")
    for cls, lo, hi in (("short", 0, int(LONG_AFTER * SR)),
                        ("long", int(LONG_AFTER * SR), 1 << 62)):
        deltas = sorted((dyna[j][0] - s[0]) / SR
                        for s, j in pairs if lo <= s[2] - s[1] < hi)
        if deltas:
            print(f"emit-time delta {cls:>5} chunks (n={len(deltas):3d}): "
                  f"min {deltas[0]:+.2f}s  median {deltas[len(deltas)//2]:+.2f}s  "
                  f"max {deltas[-1]:+.2f}s")
        else:
            print(f"emit-time delta {cls:>5} chunks (n=  0): —")
    ok = not mismatch and not extra and not missing
    print(f"session verdict: {'EQUIVALENT' if ok else 'MISMATCHES'}")
    return ok


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    ok_all = True
    for sid in SESSIONS:
        stream = session_stream(root, sid)
        print(f"{sid}: replaying {len(stream)/2/SR:.0f}s of capture "
              f"({len(stream)//(int(FRAME_S*SR)*2)} frames x2 modes)")
        stat = run_mode(stream, end_silence_s=1.5)
        dyna = run_mode(stream, end_silence_s=1.5, dynamic_end_silence=True,
                        end_silence_short_s=0.5, end_silence_long_s=1.5,
                        long_after_s=LONG_AFTER)
        ok_all &= diff(sid, stat, dyna)
    print("\nOVERALL:", "EQUIVALENT" if ok_all else "MISMATCHES")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
