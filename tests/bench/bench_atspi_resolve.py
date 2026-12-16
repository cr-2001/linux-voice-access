#!/usr/bin/env python3
"""tests/bench/bench_atspi_resolve.py — how well VS-24's name resolver answers the
element names a real desktop actually exposes, replayed offline.

RUN IT IN THE VENV (no gi, no bus, no display). The dump comes from the
host, where the AT-SPI client lives:

    # on the host, with the apps open:
    python3 tests/bench/probe_atspi.py --dump-nodes /tmp/atspi-nodes.jsonl
    # copy/see that file in the repo, then here:
    .venv/bin/python tests/bench/bench_atspi_resolve.py /tmp/atspi-nodes.jsonl

WHAT IT MEASURES, for each (app, spoken name): how many interactive elements
the resolver answers, and which one wins. The daemon fires a click only when
the answer is exactly one element, so ONE is what the owner can actually
click by name; AMBIG(n) is the "name it more precisely" report; NONE is a
phrase that needs an alias or a different word. The table shows the winner
and the runner-up, so both the misses and the confusions are actionable.
A dump from a current probe carries the window in each line's `path`
(`frame:Title/…`, plus a `frame` field with that window's state set), so an
AMBIG row can be read for what it is: two windows of one program holding the
same name, or one window genuinely offering two elements with it.

There is no expectation column on purpose: the dump is the ground truth, and
a guessed expectation would be a number nobody measured. It prints what the
shipped resolver does today, nothing tuned.

The query set is what someone says AT these four apps: the menu-bar names and
action verbs recorded in tests/bench/results/atspi-2026-11-27.json (konsole, kate,
dolphin menu bars; the Firefox row's vocab) plus a handful of app-independent
phrases. Extend it from the field log whenever a name gets missed — that is
what this bench is for. Read-only: it never fires an action, and a missing
dump is an error, never a synthetic stand-in.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicectl.atspi import (BUILTIN_ALIASES, UINode, atspi_config,  # noqa: E402
                            resolve)

REPO = Path(__file__).resolve().parents[1]

#: Phrases that mean the same thing in every app, so cross-app drift shows up.
SHARED = ["file menu", "settings", "help", "new tab", "reload", "address bar"]

#: App-specific names, from the menu bars and vocab this box actually
#: exposed (tests/bench/results/atspi-2026-11-27.json, 2026-11-27).
QUERIES = {
    "konsole": ["edit current profile", "split view", "bookmark current session",
                "environment profiles", "searchable text", "clear contents"],
    "kate": ["open file", "save all", "find in files", "show preferences",
             "lsp client menu", "split view left"],
    "dolphin": ["home", "new folder", "split view", "terminal",
                "list view", "detailed details view"],
    "firefox": ["url bar", "reload", "bookmarks menu", "library",
                "private window", "page zoom"],
}


def load_dump(path: Path) -> dict[str, list[UINode]]:
    """JSONL (probe_atspi.py --dump-nodes, or a debug session's
    atspi-<sid>-<g>.jsonl) -> {app name: [UINode, ...]}.
    `node` stays None: a replayed tree cannot be activated, only resolved.
    A daemon capture opens with one `"kind": "atspi-dump"` header line — that
    is the decision the capture recorded, not an element, so it is skipped."""
    apps: dict[str, list[UINode]] = {}
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(),
                                  1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            if rec.get("kind") == "atspi-dump":
                continue
            apps.setdefault(str(rec.get("app") or "").strip().lower(),
                            []).append(UINode(
                                name=str(rec.get("name") or ""),
                                role=str(rec.get("role") or ""),
                                actions=tuple(rec.get("actions") or ()),
                                path=str(rec.get("path") or ""), node=None))
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            raise SystemExit(f"{path}:{lineno}: not a dump line: {e}") from e
    return apps


def nodes_for(apps: dict[str, list[UINode]], pattern: str) -> tuple[str, list]:
    """Merge every dump app whose name matches `pattern` — the same thing the
    hub does with the several bus applications one program shows up as."""
    pat = re.compile(pattern, re.I)
    names = sorted(n for n in apps if pat.search(n))
    nodes = [n for name in names for n in apps[name]]
    return ", ".join(names), nodes


def verdict(matches: list[UINode]) -> tuple[str, str]:
    """(ONE|AMBIG(n)|NONE, what to print for it)."""
    if not matches:
        return "NONE", "-"
    best = matches[0]
    label = best.name or "<unnamed>"
    what = f"{label} [{best.role}] {best.path}"
    if len(matches) == 1:
        return "ONE", what
    runner = matches[1].name or "<unnamed>"
    return f"AMBIG({len(matches)})", f"{what}  (+{len(matches) - 1} more, next: {runner})"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Replay VS-24's name resolver over a host AT-SPI node "
                    "dump and report how many spoken names answer exactly "
                    "one element.")
    ap.add_argument("dump", nargs="?",
                    help="JSONL from bench/probe_atspi.py --dump-nodes")
    ap.add_argument("--out", type=Path,
                    help="result file (default tests/bench/results/"
                         "atspi-resolve-<date>.txt)")
    ap.add_argument("--config", type=Path, default=None,
                    help="voicectl.toml whose [atspi].aliases to use "
                         "(default: the usual search order)")
    args = ap.parse_args()

    if not args.dump:
        print("no dump given — VS-24 resolve is measured against a real tree, "
              "never a synthetic one.\n"
              "capture it on the host:\n"
              "  python3 bench/probe_atspi.py --dump-nodes /tmp/"
              "atspi-nodes.jsonl\n"
              "then re-run: bench/bench_atspi_resolve.py /tmp/atspi-nodes.jsonl")
        return 2
    path = Path(args.dump)
    if not path.is_file():
        print(f"no such dump: {path}")
        return 2
    apps = load_dump(path)
    if not apps:
        print(f"{path} holds no apps")
        return 2

    try:
        cfg = atspi_config(args.config)
    except ValueError as e:
        print(f"config refused: {e}")
        return 2
    aliases = cfg.aliases

    lines: list[str] = [
        f"# bench_atspi_resolve — dump={path} apps_in_dump={len(apps)} "
        f"time={time.strftime('%F %T')}",
        f"aliases: {len(aliases) - len(BUILTIN_ALIASES)} from config over "
        f"{len(BUILTIN_ALIASES)} built-in",
        "",
        "| app | query | verdict | winner |",
        "|---|---|---|---|",
    ]
    counts: dict[str, dict[str, int]] = {}
    for pattern, queries in QUERIES.items():
        matched, nodes = nodes_for(apps, pattern)
        if not nodes:
            lines.append(f"| {pattern} | (no app in the dump) | - | dump has: "
                         f"{', '.join(sorted(apps))} |")
            continue
        tally = counts.setdefault(pattern, {"ONE": 0, "AMBIG": 0, "NONE": 0})
        for query in SHARED + queries:
            got = resolve(nodes, query, aliases)
            kind, what = verdict(got)
            tally["ONE" if kind == "ONE" else kind.split("(")[0]] += 1
            lines.append(f"| {pattern} | {query} | {kind} | {what} |")
        total = sum(tally.values())
        lines.append(f"| **{pattern}** | {total} phrases | "
                     f"ONE {tally['ONE']} / AMBIG {tally['AMBIG']} / NONE "
                     f"{tally['NONE']} | one answer = a clickable name |")

    out = args.out or (REPO / "tests" / "bench" / "results"
                       / f"atspi-resolve-{time.strftime('%F')}.txt")
    text = "\n".join(lines) + "\n"
    print(text)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    if not counts:
        print("none of the four apps were in the dump — nothing measured")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
