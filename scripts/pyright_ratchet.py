#!/usr/bin/env python3
"""Type-check gate with a shrinking baseline (VS-110 W4).

WHAT: runs basedpyright (strict, config in pyproject [tool.basedpyright])
over src/ and scripts/, counts errors per (file, rule) and compares against
tests/typecheck-baseline.json. Any NEW rule firing in a file, or a count
increase, fails the gate. Shrinks are reported and allowed.
MODES: default checks; --update rewrites the baseline from the current run
(caps allowed to shrink: run it only as part of paying type debt down).
VERIFY: exit 0 = at or below baseline; the printed deltas are the ledger.
"""

from __future__ import annotations

import argparse
import collections
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "typecheck-baseline.json"
TARGETS = ["src", "scripts"]


def run_typecheck() -> dict[tuple[str, str], int]:
    proc = subprocess.run(
        [sys.executable, "-m", "basedpyright", "--outputjson", *TARGETS],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,  # exit 1 = type errors exist; the ledger parse decides
    )
    # exit 1 = type errors exist (normal); anything above is a crash.
    if proc.returncode > 1:
        sys.exit(f"basedpyright crashed (exit {proc.returncode}):\n{proc.stderr[-2000:]}")
    data = json.loads(proc.stdout)
    counts: collections.Counter[tuple[str, str]] = collections.Counter()
    for diag in data["generalDiagnostics"]:
        if diag["severity"] != "error":
            continue
        rel = str(Path(diag["file"]).relative_to(ROOT))
        counts[(rel, diag.get("rule", "syntax"))] += 1
    return dict(counts)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Type-check gate with a shrinking baseline (VS-110 W4)"
    )
    parser.add_argument("--update", action="store_true", help="rewrite the baseline")
    args = parser.parse_args()

    current = run_typecheck()
    if args.update:
        payload = {
            "note": "basedpyright strict error counts per (file, rule); gate fails on"
            " growth. Regrow only by lowering debt elsewhere: scripts/pyright_ratchet.py --update",
            "entries": {f"{file}::{rule}": n for (file, rule), n in sorted(current.items())},
            "total": sum(current.values()),
        }
        BASELINE.write_text(json.dumps(payload, indent=1) + "\n")
        print(f"typecheck baseline written: {payload['total']} errors")
        return 0

    if not BASELINE.exists():
        sys.exit(f"missing {BASELINE}; run with --update after a deliberate type pass")
    base_entries = json.loads(BASELINE.read_text())["entries"]
    baseline = {
        (key.split("::", 1)[0], key.split("::", 1)[1]): n for key, n in base_entries.items()
    }

    grew: list[str] = []
    shrunk = 0
    for key, now in sorted(current.items()):
        was = baseline.get(key, 0)
        if now > was:
            grew.append(f"  {key[0]}::{key[1]}: {was} -> {now}")
        elif now < was:
            shrunk += was - now
    removed = [
        f"  {key[0]}::{key[1]}: {was} -> 0"
        for key, was in sorted(baseline.items())
        if current.get(key, 0) == 0
    ]

    total_now, total_base = sum(current.values()), sum(baseline.values())
    if grew or removed:
        print(f"typecheck RATCHET: {total_now} errors (baseline {total_base})")
        if grew:
            print("GROWTH (gate fail):")
            print("\n".join(grew))
        if removed:
            print("rules fully cleared - run --update to bank the win:")
            print("\n".join(removed))
        return 1
    if shrunk:
        print(
            f"typecheck: below baseline by {shrunk} ({total_now} < {total_base}) - "
            "run scripts/pyright_ratchet.py --update to bank the win"
        )
    print(f"typecheck ACCEPT: {total_now} errors, baseline {total_base}, no growth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
