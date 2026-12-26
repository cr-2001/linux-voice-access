#!/usr/bin/env python3
"""Nesting-depth report for production code (measure-only, no gate).

WHAT: counts leading indentation (4-space units) over non-comment code lines
in a tree and prints the health numbers the code reports carry: average
depth, the depth histogram, the count of lines at extreme depth, and the
files holding the deepest lines. Depth is where reactive work shows up:
callback pyramids flatten into subscriptions, so the depth tail shrinking
is the migration's fingerprint.

MODES: default reports the tree given (src/). No pass/fail — the numbers
land in code reports next to radon (branching) and vulture (dead code);
compare against the previous run, do not gate on this one yet.

VERIFY: `python3 scripts/indent_stats.py` prints one section per tree.
"""

from __future__ import annotations

import collections
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS_DEFAULT = ["src"]
EXTREME_DEPTH = 8  # lines this deep are the callback-pyramid signature
DEEP_TAIL = 5  # the threshold the before/after tail comparison uses


def depth_line(line: str) -> int | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    return (len(line) - len(line.lstrip(" "))) // 4


def report_tree(root: Path) -> None:
    depths: collections.Counter[int] = collections.Counter()
    file_max: dict[str, int] = {}
    total_lines = 0
    total_depth = 0
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        deepest = 0
        for line in path.read_text().splitlines():
            depth = depth_line(line)
            if depth is None:
                continue
            depths[depth] += 1
            total_lines += 1
            total_depth += depth
            deepest = max(deepest, depth)
        if deepest:
            file_max[str(path.relative_to(root))] = deepest
    if not total_lines:
        print(f"{root}: no python lines found")
        return
    print(f"== {root} ({total_lines} code lines)")
    print(f"   average depth: {total_depth / total_lines:.2f}")
    histogram = {depth: count for depth, count in sorted(depths.items()) if depth >= DEEP_TAIL}
    print(f"   deep tail (depth>=5): {histogram}")
    extreme = sum(count for depth, count in depths.items() if depth >= EXTREME_DEPTH)
    print(f"   extreme lines (>={EXTREME_DEPTH}): {extreme}")
    deepest_files = sorted(file_max.items(), key=lambda pair: -pair[1])[:5]
    print("   deepest files:", ", ".join(f"{name} max {depth}" for name, depth in deepest_files))


def main(argv: list[str]) -> int:
    targets = argv[1:] or TARGETS_DEFAULT
    for target in targets:
        report_tree(Path(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
