"""cli.py — owner-facing STT test: `python -m linux_voice_access.stt [opts] FILE.wav ...`.

Loads ONE engine from the profile, keeps it resident, transcribes every file, and
prints one line per wav: NAME <file> <seconds> <text>. This is the B2 test surface
for the stt boundary; it is not part of the daemon.
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

from .engines import (
    ENGINES,
    get_engine,
    load_profile,
    models_dir,
    pin_threads,
    required_model_keys,
    rss_mib,
    wav_seconds,
)


def parse_pin(spec: str) -> set[int]:
    """'0-3,8-11' -> {0, 1, 2, 3, 8, 9, 10, 11}; bare ids and ranges, comma-separated."""
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            first_cpu, last_cpu = part.split("-", 1)
            out.update(range(int(first_cpu), int(last_cpu) + 1))
        else:
            out.add(int(part))
    if not out:
        raise ValueError("empty cpu set")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m linux_voice_access.stt",
        description="Transcribe wav files through the linux-voice-access STT boundary.",
    )
    parser.add_argument(
        "--engine", choices=sorted(ENGINES), help="engine override (default: profile engine)"
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="profile TOML (default: $LINUX_VOICE_ACCESS_CONFIG, else repo linux-voice-access.toml, else built-in)",
    )
    parser.add_argument(
        "--pin",
        metavar="CPUS",
        help='pin process to these CPU ids, e.g. "0-3,8-11" (keep Strata cores free)',
    )
    parser.add_argument(
        "--threads", type=int, metavar="N", help="intra-op threads (default: profile value)"
    )
    parser.add_argument("--rss", action="store_true", help="append peak RSS (MiB) after each file")
    parser.add_argument(
        "--print-models-dir",
        action="store_true",
        help="print the resolved models root and exit 0 (scripts use this as the single source)",
    )
    parser.add_argument(
        "--print-required-models",
        action="store_true",
        help=(
            "print the default fetch plan of scripts/fetch_models.sh: one 'model:<key>' "
            "line per model the configured profile needs, then exit 0"
        ),
    )
    parser.add_argument("wavs", nargs="*", metavar="FILE.wav")
    args = parser.parse_args(argv)

    if args.print_models_dir:
        print(models_dir())
        return 0
    if args.print_required_models:
        try:
            keys = required_model_keys(load_profile(args.config))
        except (FileNotFoundError, ValueError) as error:
            sys.stderr.write(f"linux_voice_access.stt: {error}\n")
            return 1
        for key in keys:
            print(f"model:{key}")
        return 0
    if not args.wavs:
        parser.error("the following arguments are required: FILE.wav")

    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    if args.threads:
        profile.threads = args.threads
    if args.pin:
        try:
            profile.cpus = sorted(parse_pin(args.pin))
        except ValueError:
            parser.error(f"bad --pin {args.pin!r} (want e.g. 0-3,8-11)")

    pin_threads(profile)  # before any engine lib import (OMP_NUM_THREADS ordering)
    try:
        eng = get_engine(profile.engine, profile)
    except Exception as error:
        sys.stderr.write(f"linux_voice_access.stt: cannot start engine {profile.engine!r}: {error}\n")
        sys.stderr.write(
            (
                "linux_voice_access.stt: models root = models_dir in linux-voice-access.toml"
                " (default <repo>/models); stage weights with scripts/fetch_models.sh"
            )
            + "\n"
        )
        return 1

    exit_code = 0
    for wav in args.wavs:
        try:
            secs = wav_seconds(wav)
            text = eng.transcribe(wav)
        except (FileNotFoundError, wave.Error, ValueError) as error:
            sys.stderr.write(f"linux_voice_access.stt: {wav}: {error}\n")
            exit_code = 1
            continue
        line = f"{eng.name} {wav} {secs:.2f} {text}"
        if args.rss:
            line += f" rss={rss_mib():.1f} MiB"
        print(line)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
