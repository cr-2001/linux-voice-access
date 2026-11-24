#!/usr/bin/env python3
"""denoise_page_down.py — write a cleaned copy of one debug capture for the
owner's listening check (HS-76.11, AC#2).

    .venv/bin/python bench/denoise_page_down.py \
        debug-captures/session-20261124T035131 --candidate gtcrn

Reads the session's chunk-*.wav (the debuganalyze reader, so missing/truncated
chunks behave exactly like every other debug tool), runs the named candidate
over the continuous stream (same code path as bench/measure_denoise.py, so the
file matches what the measurement scored), writes
<session>/cleaned-<candidate>.wav next to the chunks, and prints the host path
for the listening menu. No VAD, no transcription — audio only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import measure_denoise as md  # noqa: E402

# Repo-internal path -> the same file as the owner sees it on the host.
HOST_ROOT = "~/src/voicectl"


def host_path(p: Path) -> str:
    try:
        return str(Path(HOST_ROOT) / p.resolve().relative_to(md.REPO_ROOT))
    except ValueError:
        return str(p)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench/denoise_page_down.py")
    ap.add_argument("session_dir", help="debug-captures/session-... directory")
    ap.add_argument("--candidate", required=True, choices=sorted(md.BUILDERS))
    args = ap.parse_args(argv)

    sess_dir = Path(args.session_dir)
    if not sess_dir.is_dir():
        sess_dir = md.REPO_ROOT / "debug-captures" / args.session_dir
    if not sess_dir.is_dir():
        ap.error(f"no such session dir: {args.session_dir}")

    samples = md.da.read_session(sess_dir).samples
    cand = md.BUILDERS[args.candidate]()
    ms: list[float] = []
    cleaned = md.clean_stream(cand, samples, ms)
    out = sess_dir / f"cleaned-{args.candidate}.wav"
    md.write_wav(cleaned, out)
    dl = len(cleaned) - len(samples)
    print(f"raw {len(samples)} samples -> cleaned {len(cleaned)} "
          f"({dl:+d} = denoiser hop latency)" if dl else
          f"raw {len(samples)} samples -> cleaned {len(cleaned)} (length exact)")
    print(host_path(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
