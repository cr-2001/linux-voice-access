#!/usr/bin/env python3
"""verify_capture.py — HOST capture-boundary selftest (owner ruling 2026-11-23).

The container can never own the audio boundary: only a real host with
PipeWire can prove pw-record spawns, the growing session wav is tailed fast
enough, and stop() cleans up. This runs the REAL Recorder.stream() for ~3 s
against the live default source — no engine, no X, no tray, capture layer
only — and prints frames/bytes/drop-rate with a PASS/FAIL verdict (exit code
= verdict). Run from the repo root on the host:

    PYTHONPATH=src .venv/bin/python bench/verify_capture.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicectl.capture import FRAME_S, Recorder, SAMPLE_RATE  # noqa: E402

PRE_S, RUN_S = 0.5, 3.0

def main() -> int:
    fails = []
    print(f"voicectl capture selftest — real stream spawn for {RUN_S:.0f} s")
    rec = Recorder.stream()
    wav = None
    frames = total = 0
    first = b""
    elapsed = 0.0
    alive = False
    try:
        try:
            rec.start()
            wav = rec._wav
        except Exception as e:
            print(f"  FAIL: stream spawn raised: {e!r}")
            print("FAIL: live capture boundary (pw-record -> temp wav -> frame())")
            return 1
        time.sleep(PRE_S)  # pw-record must survive its first moments
        alive = rec._proc is not None and rec._proc.poll() is None
        if not alive:
            fails.append("pw-record died within 0.5 s of spawn")
        t0 = time.monotonic()
        while time.monotonic() - t0 < RUN_S:  # frame() paces itself (~FRAME_S)
            f = rec.frame()
            if f is None:
                break
            frames += 1
            total += len(f)
            if not first:
                first = f
        elapsed = time.monotonic() - t0
    finally:  # a raising measurement must still SIGINT pw-record + unlink
        if rec._proc is not None:
            rec.stop()
    if wav is not None and wav.exists():
        fails.append(f"session wav left behind: {wav}")
    if frames < 15:
        fails.append(f"only {frames} frames in {elapsed:.2f} s (need >= 15)")
    # pw-record captured from spawn, including the PRE_S before frame() began
    # reading — that audio arrives in a burst, so it belongs in the expectation.
    expected = int((elapsed + PRE_S) * SAMPLE_RATE * 2)
    if not expected * 0.6 <= total <= expected * 1.4:
        fails.append(f"{total} B != expected {expected} B +/-40%")
    if first[:4] in (b"RIFF", b".snd", b"WAVE"):
        fails.append("first frame starts with a container header: drain failed")
    print(f"  pw-record alive after 0.5 s : {'yes' if alive else 'NO'}")
    print(f"  frames / {elapsed:.2f} s        : {frames} (expected ~"
          f"{(elapsed + PRE_S) / FRAME_S:.1f})")
    print(f"  bytes                       : {total} (expected {expected} +/-40%)")
    print(f"  drop rate                   : {(1 - total / expected) * 100:+.1f}%")
    print(f"  first frame                 : {len(first)} B, container magic: "
          f"{'none (ok)' if first[:4] not in (b'RIFF', b'.snd', b'WAVE') else 'PRESENT (bad)'}")
    print(f"  session wav cleaned up      : {'yes' if wav is None or not wav.exists() else 'NO'}")
    for f in fails:
        print(f"  FAIL: {f}")
    print(f"{'PASS' if not fails else 'FAIL'}: live capture boundary "
          f"(pw-record -> temp wav -> frame())"
          + ("" if not fails else f", {len(fails)} problem(s)"))
    return 0 if not fails else 1

if __name__ == "__main__":
    raise SystemExit(main())
