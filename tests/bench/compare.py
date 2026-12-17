#!/usr/bin/env python3
"""Compare mode: candidate scoreboard vs baseline scoreboard.

Both boards must come from the SAME corpus (tests/bench/run.py, one
per configuration). The verdict unit is the per-entry pass/fail table,
never the aggregate count: an
expected entry that passes in the baseline and fails in the candidate
is a REJECT even if the candidate makes other entries pass. Any
regression exits 1; improvements are reported but never offset one.
Timing is the only metric with a declared bound (--timing-bound
seconds added to the baseline's max onset error).

    .venv/bin/python tests/bench/compare.py BASELINE.json CANDIDATE.json \
        [--timing-bound 0.25]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def board(path: Path) -> dict[str, dict]:
    doc = json.loads(path.read_text())
    return {t["take"]: t for t in doc["takes"]}


def entry_verdicts(take: dict) -> list[tuple[str, bool]]:
    return [(e["entry"], bool(e["pass"])) for e in take.get("entries", [])]


def dash_if_missing(table: dict, key: str):
    """A timing field for the latency line, "—" when a board lacks it."""
    return table.get(key, "—")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("baseline", type=Path)
    ap.add_argument("candidate", type=Path)
    ap.add_argument(
        "--timing-bound",
        type=float,
        default=None,
        help="seconds the candidate's max onset error may exceed"
        " the baseline's before it counts as a regression",
    )
    a = ap.parse_args()

    base, cand = board(a.baseline), board(a.candidate)
    regressions: list[str] = []
    improvements: list[str] = []

    for take in sorted(set(base) | set(cand)):
        b, c = base.get(take), cand.get(take)
        if b is None:
            regressions.append(f"{take}: take missing from baseline board")
            continue
        if c is None:
            regressions.append(f"{take}: take missing from candidate board")
            continue
        # Positional entry lists: compare index by index so duplicate
        # phrases ("down" x8) stay distinguishable.
        eb, ec = entry_verdicts(b), entry_verdicts(c)
        for i in range(max(len(eb), len(ec))):
            want = eb[i] if i < len(eb) else ("(entry vanished)", True)
            got = ec[i] if i < len(ec) else ("(entry missing)", False)
            if want[1] and not got[1]:
                detail = ""
                if i < len(c.get("entries", [])):
                    detail = f" (got {c['entries'][i].get('got')!r})"
                regressions.append(f"{take} #{i}: {want[0]!r} now fails{detail}")
            elif not want[1] and got[1]:
                improvements.append(f"{take} #{i}: {want[0]!r} now passes")
        bt, ct = b.get("timing"), c.get("timing")
        if (
            a.timing_bound is not None
            and bt
            and ct
            and ct["max_abs"] > bt["max_abs"] + a.timing_bound
        ):
            regressions.append(
                f"{take}: onset max error grew "
                f"{bt['max_abs']} s -> {ct['max_abs']} s"
                f" (bound +{a.timing_bound} s)"
            )
        if (
            bt
            and ct
            and any(
                bt.get(k) != ct.get(k)
                for k in ("mean", "close_mean", "rescue_bursts", "rescue_fires", "vad_opens")
            )
        ):
            print(
                f"[compare] {take} latency: onset mean {dash_if_missing(bt, 'mean')} -> "
                f"{dash_if_missing(ct, 'mean')} s | close mean {dash_if_missing(bt, 'close_mean')}"
                f" -> {dash_if_missing(ct, 'close_mean')} s | vad opens "
                f"{dash_if_missing(bt, 'vad_opens')} -> {dash_if_missing(ct, 'vad_opens')} | "
                f"rescue bursts {dash_if_missing(bt, 'rescue_bursts')} -> "
                f"{dash_if_missing(ct, 'rescue_bursts')} | rescue fires "
                f"{dash_if_missing(bt, 'rescue_fires')} -> "
                f"{dash_if_missing(ct, 'rescue_fires')}"
            )

    n_b = sum(len(t.get("entries", [])) for t in base.values())
    n_c = sum(len(t.get("entries", [])) for t in cand.values())
    print(f"[compare] baseline {a.baseline.name}: {len(base)} takes, {n_b} entries")
    print(f"[compare] candidate {a.candidate.name}: {len(cand)} takes, {n_c} entries")
    for r in regressions:
        print(f"[compare] REGRESSION {r}")
    for i in improvements:
        print(f"[compare] improvement {i}")
    if regressions:
        print(
            f"[compare] REJECT: {len(regressions)} entry-level regression(s)"
            " - no trades accepted (VS-98 owner ruling)"
        )
        return 1
    print(f"[compare] ACCEPT: 0 regressions, {len(improvements)} improvement(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
