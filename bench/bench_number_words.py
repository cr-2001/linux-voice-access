#!/usr/bin/env python3
"""bench_number_words.py — VS-8 decode curve: can the STT bring a hint number back?

decision-22 made this the ceiling question: chip count is not the limit, the
model's ability to decode a SPOKEN NUMBER is. This bench synthesizes
`click <number words>` for 1..40 with espeak-ng (a stable synthetic voice —
it measures the MODEL + the restricted map grammar, not the owner's accent;
the owner-corpus re-run stays the confirmation step), decodes each clip
through the PRODUCTION lane (Vosk.decode_restricted with the real map's
phrases + '[unk]', commandgate.py's shape), routes the text through
match_prefixed + hints.spoken_number, and counts how many numbers came back
exactly right. Every wrong one is printed with what the model actually
heard — homophones ("ate eight", "won one", "thirty/thirteen") are the
expected failures and their rate is the number the hint cap and the wording
of the map should respect.

Usage (needs espeak-ng + the vosk model):
    python bench/bench_number_words.py [--rates 130,175] [--max 40] [--out FILE]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl import hints  # noqa: E402
from voicectl.grammar import load_map  # noqa: E402
from voicectl.stt import engines  # noqa: E402


def synthesize(text: str, wav: Path, rate: int) -> None:
    """espeak-ng writes s16 mono at a fixed 22050 Hz; ffmpeg resamples to
    the 16 kHz the production Engine._check_wav demands. `-s` is words per
    minute — that is the rate knob."""
    raw = wav.with_suffix(".raw.wav")
    subprocess.run(["espeak-ng", "-v", "en-us", "-s", str(rate),
                    "-w", str(raw), text], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw),
                    "-ar", "16000", "-ac", "1", "-sample_fmt", "s16",
                    str(wav)], check=True, capture_output=True)
    raw.unlink()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rates", default="130,175")
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    if shutil.which("espeak-ng") is None:
        print("espeak-ng missing — dnf install espeak-ng (guest: sudo dnf -y install espeak-ng)")
        return 2
    eng = engines.get_engine("vosk")
    reason = eng.missing_reason()
    if reason:
        print(f"vosk not ready: {reason}")
        return 2
    eng.load()

    cmap = load_map(ROOT / "grammar" / "commands.toml")
    phrases = cmap.phrases()

    lines: list[str] = []
    lines.append("# VS-8 number-word decode curve (espeak-ng → vosk restricted → router)\n")
    lines.append(f"model: vosk-small-en-us-0.15 · map: {len(phrases)} phrases · "
                 "synthetic voice (espeak en-us) — measures model+grammar, not an accent\n")
    grand_bad = 0
    with tempfile.TemporaryDirectory() as td:
        for rate in [int(r) for r in args.rates.split(",")]:
            ok = 0
            bad: list[str] = []
            for n in range(1, args.max + 1):
                words = f"click {hints.number_words(n)}"
                wav = Path(td) / f"n{n}_{rate}.wav"
                synthesize(words, wav, rate)
                heard = eng.decode_restricted(str(wav), phrases)
                got = None
                prefixed = cmap.match_prefixed(heard)
                if prefixed is not None:
                    _cmd, arg = prefixed  # noqa: F841 (click route proven by match)
                    got = hints.spoken_number(arg) if arg else None
                if got == n:
                    ok += 1
                else:
                    bad.append(f"  - {n} (\"{words}\") → decoded \"{heard}\" → "
                               f"{'no click route' if prefixed is None else f'arg {prefixed[1]!r} → {got}'}")
            total = args.max
            grand_bad += len(bad)
            lines.append(f"\n## rate {rate} wpm: {ok}/{total} exact\n")
            lines.extend(bad if bad else ["  (none)\n"])
            print(f"rate {rate}: {ok}/{total}")
    lines.append(f"\nTotal misses: {grand_bad} — each is a spoken number the "
                 "router could not act on; the wording fixes are rephrase "
                 "candidates, and the owner-corpus re-run confirms on a real "
                 "voice.\n")

    report = "\n".join(lines)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
