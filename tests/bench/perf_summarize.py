#!/usr/bin/env python3
"""Merge the per-variant perf_probe outputs into the top-level
artifacts (stage_cpu.csv/.md, rss.csv, frame_misses.log) and print the
sanity checks (per-pass RSS trend, CPU/wall ratios, miss counts).

    .venv/bin/python tests/bench/perf_summarize.py \
        tests/bench/results/perf-2026-12-14
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
variants = [d for d in ("off", "on") if (root / d / "stage_cpu.csv").is_file()]

rows: list[dict] = []
for v in variants:
    with (root / v / "stage_cpu.csv").open() as fh:
        rows += list(csv.DictReader(fh))
with (root / "stage_cpu.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)

lines = [
    "# VS-96 stage CPU — paced corpus passes, both denoise variants",
    "(2026-12-15 protocol: real-time paced passes, one process per config)",
    "",
    "`cpu_s_per_pass` = thread CPU accumulated inside each wrapped entry",
    "point per full corpus pass; `cpu_per_wall_s` = the same over session",
    "wall seconds (1.00 = one full core). Rows nest on purpose:",
    "`worker.gate_decode` also appears inside `worker.decide_route` and",
    "`worker.rescue_route`; `router.deliver` covers the stubbed",
    "paste/executor edges. Do not sum the table.",
    "",
]
by = {}
for r in rows:
    by.setdefault(r["variant"], {})[r["stage"]] = r
for v in variants:
    st0 = json.loads((root / v / "stats.json").read_text())
    lines += [
        f"## denoise {v.upper()} — {st0['pacing']['passes']} passes, "
        f"wall {st0['pacing']['wall_s']:.0f} s",
        "",
        "| stage | thread(s) | calls | cpu_s/pass | cpu_per_wall_s | wall_s | max_call_s |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for st in sorted(by[v], key=lambda s: -float(by[v][s]["cpu_s"])):
        r = by[v][st]
        lines.append(
            f"| `{st}` | {r['threads']} | {r['calls']} | "
            f"{r['cpu_s_per_pass']} | {r['cpu_per_wall_s']} | "
            f"{r['wall_s']} | {r['max_wall_s']} |"
        )
    lines.append("")
(root / "stage_cpu.md").write_text("\n".join(lines))

with (root / "rss.csv").open("w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["variant", "elapsed_s", "wall_iso", "rss_kb"])
    for v in variants:
        with (root / v / "rss.csv").open() as src:
            for row in csv.DictReader(src):
                w.writerow([v, row["elapsed_s"], row["wall_iso"], row["rss_kb"]])

merged = [
    "# VS-96 frame-deadline monitor — every capture frame whose",
    "# processing exceeded the 160 ms budget, with the reader thread's",
    "# stacks from 20 ms watchdog samples inside the over-budget window.",
    "# Paced real-time corpus passes, watchdog active for every frame.",
    "",
]
miss_counts = {}
for v in variants:
    txt = (root / v / "frame_misses.log").read_text()
    m = re.search(r"misses=(\d+)", txt)
    miss_counts[v] = m.group(1) if m else "?"
    merged += [f"===== variant {v} =====", txt]
(root / "frame_misses.log").write_text("\n".join(merged) + "\n")

print(f"variants={variants} misses={miss_counts}")
for v in variants:
    stats = json.loads((root / v / "stats.json").read_text())
    pass_ends = stats["pacing"]["pass_ends_s"]
    rows_rss = list(csv.DictReader((root / v / "rss.csv").open()))
    rss = [(float(r["elapsed_s"]), int(r["rss_kb"])) for r in rows_rss]
    n = len(rss)
    xs = [x for x, _ in rss]
    ys = [y for _, y in rss]
    mx, my = sum(xs) / n, sum(ys) / n
    slope = (
        sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
        / max(1.0, sum((x - mx) ** 2 for x in xs))
    ) / 1024  # MiB/s
    print(
        f"\n== {v}: wall={stats['pacing']['wall_s']:.0f}s passes="
        f"{stats['pacing']['passes']} takes={stats['pacing']['takes']} "
        f"asr_calls={stats['totals']['asr_calls']} "
        f"misses={stats['totals']['frame_misses']}"
    )
    print(
        f"   rss MiB first={ys[0] / 1024:.0f} last={ys[-1] / 1024:.0f} "
        f"max={max(ys) / 1024:.0f} slope={slope:.5f} MiB/s"
    )
    prev_t, prev_y = 0.0, ys[0]
    for i, pe in enumerate(pass_ends):
        at = [y for x, y in rss if x <= pe]
        y = at[-1] if at else prev_y
        print(
            f"   pass {i + 1} end t={pe:>7.0f}s rss={y / 1024:6.0f} MiB "
            f"delta={((y - prev_y) / 1024):+6.1f} MiB"
        )
        prev_t, prev_y = pe, y
    core = {st: float(r["cpu_per_wall_s"]) for st, r in by[v].items()}
    print(
        f"   reader-side cores={sum(x for s, x in core.items() if s.startswith('reader.')):.3f} "
        f"asr={core.get('worker.asr_transcribe', 0):.3f} "
        f"gate={core.get('worker.gate_decode', 0):.3f} "
        f"max_stage={max(core.items(), key=lambda kv: kv[1])}"
    )
    print(
        f"   per-pass CPU top: "
        + ", ".join(
            f"{s}={by[v][s]['cpu_s_per_pass']}s"
            for s in sorted(by[v], key=lambda s: -float(by[v][s]["cpu_s_per_pass"]))[:4]
        )
    )
