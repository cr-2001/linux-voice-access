"""cli.py — owner-facing STT test: `python -m voicectl.stt [opts] FILE.wav ...`.

Loads ONE engine from the profile, keeps it resident, transcribes every file, and
prints one line per wav: NAME <file> <seconds> <text>. This is the B2 test surface
for the stt boundary; it is not part of the daemon.
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

from .engines import ENGINES, Profile, get_engine, load_profile, pin_threads, rss_mib


def parse_pin(spec: str) -> set[int]:
    """'0-3,8-11' -> {0, 1, 2, 3, 8, 9, 10, 11}; bare ids and ranges, comma-separated."""
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            out.update(range(int(lo), int(hi) + 1))
        else:
            out.add(int(part))
    if not out:
        raise ValueError("empty cpu set")
    return out


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m voicectl.stt",
                                 description="Transcribe wav files through the voicectl STT boundary.")
    ap.add_argument("--engine", choices=sorted(ENGINES),
                    help="engine override (default: profile engine)")
    ap.add_argument("--config", type=Path,
                    help="profile TOML (default: $VOICECTL_CONFIG, else repo voicectl.toml, else built-in)")
    ap.add_argument("--pin", metavar="CPUS",
                    help='pin process to these CPU ids, e.g. "0-3,8-11" (keep Strata cores free)')
    ap.add_argument("--threads", type=int, metavar="N", help="intra-op threads (default: profile value)")
    ap.add_argument("--rss", action="store_true", help="append peak RSS (MiB) after each file")
    ap.add_argument("wavs", nargs="+", metavar="FILE.wav")
    args = ap.parse_args(argv)

    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    if args.threads:
        profile.threads = args.threads
    if args.pin:
        try:
            profile.cpus = sorted(parse_pin(args.pin))
        except ValueError:
            ap.error(f"bad --pin {args.pin!r} (want e.g. 0-3,8-11)")

    pin_threads(profile)  # before any engine lib import (OMP_NUM_THREADS ordering)
    try:
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        print(f"voicectl.stt: cannot start engine {profile.engine!r}: {e}", file=sys.stderr)
        print("voicectl.stt: models live under $VOICECTL_OFFLOAD; if missing, run bench/fetch_models.sh",
              file=sys.stderr)
        return 1

    rc = 0
    for wav in args.wavs:
        try:
            secs = wav_seconds(wav)
            text = eng.transcribe(wav)
        except (FileNotFoundError, wave.Error, ValueError) as e:
            print(f"voicectl.stt: {wav}: {e}", file=sys.stderr)
            rc = 1
            continue
        line = f"{eng.name} {wav} {secs:.2f} {text}"
        if args.rss:
            line += f" rss={rss_mib():.1f} MiB"
        print(line)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
