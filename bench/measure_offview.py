#!/usr/bin/env python3
"""measure_offview.py — VS-66 step 2: WHAT FRACTION of the interactive pool
of each app/window lies fully outside the window's own box, and what one
live rect read costs.

RUN WITH SYSTEM python3 on the box that has the AT-SPI client (same install
as probe_atspi.py). Input is a probe dump — produce it first, with the apps
open (this tool reads no nodes from the bus, only frame boxes):

    python3 bench/probe_atspi.py --app "firefox|konsole" --dump-nodes /tmp/ov.jsonl
    python3 bench/measure_offview.py --dump /tmp/ov.jsonl --app firefox --app konsole
    python3 bench/measure_offview.py --dump /tmp/ov.jsonl --all --out tests/bench/results/offview.jsonl

WHAT IT ANSWERS — every dumped node line is classified against the rect of
ITS OWN frame (the "title|states" key, schema in bench/ATSPI-PROBE.md §6):
  inside          the node rect lies fully within the frame's box
  partial         it overlaps the box but crosses an edge — kept under ANY
                  culling rule (a cut here would kill a half-visible element)
  outside         it lies fully beyond an edge — the pool fraction VS-66
                  considers culling
  null            its rect was unreadable in the dump — kept, counted
  unjudged_frame  its frame never matched a live frame WITH a readable rect
                  — counted, never dropped
Per app it prints nodes_total, inside, partial, outside, rect_null,
unjudged_frame and outside_pct (= outside / nodes_total), plus one row per
frame. The per-frame rows are where a frame with NO live rect shows up: its
whole window lands in unjudged_frame, which is a loud count, not a zero.

FRAME BOXES COME FROM THE LIVE BUS (the dump records per-node rects only).
Backend resolution and the state reader are the probe's own
(make_backend / _dump_states — import probe_atspi), so this tool cannot
silently degrade the way the queryState phantom did (bench/ATSPI-STATES.md):
if not ONE node could be judged — every frame rect null, no apps on the bus,
a dump older than the rect schema — it prints a loud error and exits 1
instead of ratios of zeros.

RECT COST: every live frame-rect read is timed and summarised (count, total,
median, max). The per-NODE price is NOT re-measured here — the nodes are
replayed from the dump, whose walk already paid a rect read per line; the
dump's line count is printed so a human can divide the probe's walk ms
(tests/bench/results/atspi.md rows) by it and compare against a rect-less run.

--out FILE.jsonl writes one classification line per input line
({app,frame,name,role,rect,box,class}) so every ratio is auditable into
tests/bench/results/. Read-only: like the probe, it never fires an action.
"""
import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe_atspi  # noqa: E402  the backends + state reader, unmodified

CLASSES = ("inside", "partial", "outside", "null", "unjudged_frame")


def load_rows(path):
    """Probe-dump JSONL -> list of dicts (the daemon capture's "kind" header
    line is skipped, like bench_atspi_resolve does). A malformed line, or a
    rect that is present but not [x,y,w,h], dies with file:lineno — a corrupt
    dump must not masquerade as a short one."""
    rows = []
    for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as e:
            raise SystemExit(f"{path}:{lineno}: not a dump line: {e}") from e
        if rec.get("kind") == "atspi-dump":
            continue
        r = rec.get("rect")
        if r is not None and (not isinstance(r, list) or len(r) != 4
                              or not all(isinstance(v, (int, float)) for v in r)):
            raise SystemExit(f"{path}:{lineno}: bad rect {r!r} "
                             "(want [x, y, w, h] or null)")
        rows.append(rec)
    return rows


def frame_key_parts(key):
    """A dump frame is "title|states" (bench/ATSPI-PROBE.md §6). The state
    labels never contain "|", a window title may — split on the LAST one."""
    title, _, states = key.rpartition("|")
    return (title, states) if key else ("", "")


def live_frames(be):
    """Every frame-role window on the live bus as
    [(app name, title, rect|None, states)] — windows are the app node's
    direct children, the same enumeration walk_app uses (cap 40). Titles are
    truncated [:48] exactly like dump_nodes does it, or no key would match.
    Every rect read is timed; zero area = no box (the dump's own null
    convention). be.rect() never raises (both probe backends catch inside),
    so an AttributeError here means accessor drift — crashing loudly is the
    right outcome."""
    frames, reads = [], []
    desktop = be.desktop()
    i = 0
    while True:
        try:
            a = desktop[i]
        except Exception:
            break
        i += 1
        if a is None:
            continue
        try:
            aname = be.name(a) or ""
            cc = be.child_count(a)
        except Exception:
            continue  # app vanished between listing and read
        for j in range(min(cc, 40)):
            try:
                w = be.child(a, j)
                role = be.role(w)
                title = (be.name(w) or "").strip()[:48]
            except Exception:
                continue  # window vanished mid-walk
            if role != "frame":
                continue
            t0 = time.perf_counter()
            rect = be.rect(w)
            reads.append((time.perf_counter() - t0) * 1000.0)
            if rect is not None and (rect[2] <= 0 or rect[3] <= 0):
                rect = None
            frames.append((aname, title, rect,
                           probe_atspi._dump_states(be, w)))
    return frames, reads


def frame_box(key, live):
    """The live box for one dump frame key among one app's windows. Titles
    match first; with two same-titled windows the one whose live state set
    equals the dump's recorded set wins (both sides read through the probe).
    key "" (lines walked before any frame node) is unjudgeable by
    construction — the dump never recorded which window they were in."""
    if not key:
        return None
    title, states = frame_key_parts(key)
    cands = [f for f in live if f[1] == title]
    if not cands:
        return None
    exact = [f for f in cands if ",".join(f[3]) == states]
    return (exact or cands)[0][2]


def classify(rect, box):
    """One line's verdict against its frame box. AABB rules: full
    containment is inside (a point rect inside the window counts as inside);
    any overlap that crosses an edge is partial; edge-tangent = no overlap
    to see = outside."""
    if rect is None:
        return "null"
    if box is None:
        return "unjudged_frame"
    x, y, w, h = rect
    fx, fy, fw, fh = box
    if x >= fx and y >= fy and x + w <= fx + fw and y + h <= fy + fh:
        return "inside"
    if x < fx + fw and x + w > fx and y < fy + fh and y + h > fy:
        return "partial"
    return "outside"


def measure(dump_path, want, out_path, be):
    """Classify every dumped line of the wanted apps (want None -> all).
    Prints the report, writes --out when given, and returns a dict with
    fatal=True when not ONE node could be judged — main() exits 1 then
    instead of trusting ratios of zeros."""
    rows = load_rows(dump_path)
    if not rows:
        raise SystemExit(f"{dump_path}: dump holds no node lines")
    no_rect_key = sum(1 for r in rows if "rect" not in r)
    if no_rect_key:
        print(f"WARNING: {no_rect_key}/{len(rows)} lines carry no rect KEY — a "
              "dump older than the 2026-11-29 schema; counted as null",
              file=sys.stderr)
    by_app = {}
    for r in rows:
        by_app.setdefault(str(r.get("app") or ""), []).append(r)
    if want is None:
        sel = dict(by_app)
    else:
        pats = [(w, re.compile(w, re.I)) for w in want]
        sel = {n: rs for n, rs in by_app.items()
               if any(p.search(n) for _, p in pats)}
        for w, p in pats:
            if not any(p.search(n) for n in by_app):
                print(f"WARNING: --app {w!r} matches nothing in the dump "
                      f"(have: {', '.join(sorted(by_app))})", file=sys.stderr)
    if not sel:
        raise SystemExit(f"{dump_path}: no dumped app matches --app "
                         f"(have: {', '.join(sorted(by_app)) or 'nothing'})")

    frames, reads = live_frames(be)
    if not frames:
        print("WARNING: the live bus exposes NO frame windows at all — every "
              "row will be unjudged (a11y gate down? ATSPI-PROBE.md §1/§2)",
              file=sys.stderr)
    out = out_path.open("w", encoding="utf-8") if out_path else None
    judged = 0
    apps_report = []
    try:
        for aname, rs in sorted(sel.items()):
            # exact (ci) name match: the dump wrote the bus app name verbatim
            live = [f for f in frames if f[0].lower() == aname.lower()]
            if not live:
                print(f"WARNING: {aname}: no such app on the live bus (dump "
                      "from an older session?) — all rows unjudged_frame",
                      file=sys.stderr)
            boxes = {key: frame_box(key, live)
                     for key in {str(r.get("frame") or "") for r in rs}}
            counts = Counter()
            per_frame = {}
            for r in rs:
                key = str(r.get("frame") or "")
                box = boxes[key]
                cls = classify(r.get("rect"), box)
                counts[cls] += 1
                per_frame.setdefault(key, Counter())[cls] += 1
                if cls in ("inside", "partial", "outside"):
                    judged += 1
                if out is not None:
                    out.write(json.dumps({
                        "app": aname, "frame": key,
                        "name": r.get("name") or "",
                        "role": r.get("role") or "",
                        "rect": r.get("rect"),
                        "box": list(box) if box is not None else None,
                        "class": cls,
                    }, ensure_ascii=False) + "\n")
            apps_report.append((aname, counts, boxes, per_frame))
    finally:
        if out is not None:
            out.close()

    fatal = judged == 0
    print(f"# measure_offview — backend={be.id}  dump={dump_path}  "
          f"data lines={len(rows)}  apps={', '.join(sorted(sel))}  "
          f"time={time.strftime('%F %T')}")
    for aname, counts, boxes, per_frame in apps_report:
        total = sum(counts[c] for c in CLASSES)
        pct = round(100.0 * counts["outside"] / total, 1) if total else None
        print(f"\n=== {aname} === nodes_total={total}"
              f"  inside={counts['inside']}  partial={counts['partial']}"
              f"  outside={counts['outside']} (outside_pct={pct}%)"
              f"  rect_null={counts['null']}"
              f"  unjudged_frame={counts['unjudged_frame']}")
        for key in sorted(per_frame):
            c = per_frame[key]
            box = boxes[key]
            print(f"  frame {key!r}  box={list(box) if box is not None else 'UNJUDGED'}"
                  f"  n={sum(c.values())}"
                  f"  inside={c['inside']} partial={c['partial']}"
                  f" outside={c['outside']} null={c['null']}")
    if reads:
        print(f"\nrect reads: {len(reads)} live frame boxes, "
              f"total {sum(reads):.1f} ms, median "
              f"{statistics.median(reads):.2f} ms, max {max(reads):.2f} ms")
    print(f"per-node rect price: not re-measured (nodes replay from the dump) "
          f"— divide the probe's walk ms (tests/bench/results/atspi.md) by the "
          f"{len(rows)} dumped lines and compare with a rect-less probe run.")
    if fatal:
        print("ERROR: not ONE node could be judged — every frame rect came "
              "back null or unmatched. Ratios here would be zeros nobody "
              "measured. Causes: the a11y gate is down (ATSPI-PROBE.md §1/§2),"
              " the apps closed since the dump, or the rect accessor drifted.",
              file=sys.stderr)
    return {"apps": apps_report, "judged": judged, "fatal": fatal}


def main(argv=None, be=None):
    """be is injectable for the offline verification (no bus, no display)."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1][:600])
    ap.add_argument("--dump", metavar="FILE.jsonl", required=True,
                    help="probe --dump-nodes output (or a daemon capture)")
    ap.add_argument("--app", action="append", default=[], metavar="NAME",
                    help="app to measure, regex like the probe's --app; "
                         "repeatable")
    ap.add_argument("--all", action="store_true",
                    help="measure every app the dump contains")
    ap.add_argument("--out", metavar="FILE.jsonl",
                    help="write one auditable classification line per input "
                         "line ({app,frame,name,role,rect,box,class})")
    ap.add_argument("--backend", choices=["auto", "pyatspi", "gi"],
                    default="auto")
    args = ap.parse_args(argv)
    if not args.app and not args.all:
        ap.error("name the apps with --app NAME (repeatable) or pass --all")
    dump = Path(args.dump)
    if not dump.is_file():
        raise SystemExit(f"no dump at {dump} — produce it first: "
                         "probe_atspi.py --dump-nodes (see ATSPI-PROBE.md §7)")
    if be is None:
        be = probe_atspi.make_backend(args.backend)
    rep = measure(dump, args.app or None,
                  Path(args.out) if args.out else None, be)
    return 1 if rep["fatal"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
