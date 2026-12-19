#!/usr/bin/env python3
"""menu_matrix.py — IN-GUEST GTK3 menu-bar Action probe

Run with SYSTEM python3 inside the guest (what owns pyatspi), same rule as
tests/bench/probe_atspi.py's header; the a5 scenario invokes it as

    python3 ~/linux_voice_access/tests/e2e/scenarios/s4_helpers/menu_matrix.py \
        --app '(?i)transmission' --out /tmp/e2e-a5-transmission.jsonl

Backends are the already-proven ones: tests/bench/probe_atspi.py's make_backend
(pyatspi preferred, gi Atspi fallback), reached through the synced repo
layout — no duplicated accessibility glue in this file.

WHAT IT DOES — read-only: for every AT-SPI app node whose name matches
--app, walk the tree (same cap/budget discipline as the probe) and, for
every node of role "menu bar", emit one JSONL line per DIRECT item:

    {"app": "<--app label from the caller>", "bus_name": "<app node name>",
     "window": "<frame name>|<frame states>", "name": ..., "role": ...,
     "states": [...], "has_action": bool, "action_count": int,
     "action_names": [...], "path": "<last 3 breadcrumb segments>"}

has_action is the question stated precisely: True only when the node
exposes the Action INTERFACE at all — probe_atspi's backends return None
from actions() when queryAction raises NotImplementedError and [] when the
interface exists but lists nothing. action_count/action_names then carry
what the interface does expose, so the matrix separates "no Action
interface", "Action interface, zero verbs" and "Action with verbs" — the
three states the solution-space memo needs per app.

Menus are NEVER opened: no doAction, no key events, no clicks. Only the
direct children of menu bars are recorded (submenu contents need a menu
open, which would mutate the desktop).

Readiness: a just-launched GTK app registers on the a11y bus LATE, so the
helper polls the desktop for a matching app for up to --settle seconds,
two-second intervals, before the walk.

stdout is machine-parseable and the exit code stays 0 even on the two
degenerate outcomes (a nonzero ssh exit would drop stdout and keep only
stderr — the scenario parses these lines, not rc):
    NO-MATCH app=... seen=[...]     --app matched no bus app (the seen
                                    list lets the scenario widen its regex)
    BACKEND-UNUSABLE: ...           neither pyatspi nor gi importable
    MATCHED app=... items=N walked=M   one per matched app node
    DONE app=... total_items=N out=...
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]  # .../s4_helpers -> repo root
sys.path.insert(0, str(REPO / "tests" / "bench"))
import probe_atspi  # noqa: E402  (backends + make_backend, synced by design)

CAP = 6000
BUDGET = 30.0
SETTLE_INTERVAL = 2.0


def safe_name(be, node) -> str:
    """App/node name that never raises (the tree can die mid-walk)."""
    try:
        return be.name(node) or "<no name>"
    except Exception:
        return "<unreadable node>"


def desktop_apps(be):
    apps, i = [], 0
    desktop = be.desktop()
    while True:
        try:
            a = desktop[i]
        except Exception:
            break
        if a is not None:
            apps.append(a)
        i += 1
    return apps


def wait_for_apps(be, pat, settle):
    """Poll the a11y desktop until a matching app node appears (2 s
    intervals) or the settle budget is spent; returns the matching apps."""
    deadline = time.monotonic() + settle
    while True:
        apps = [a for a in desktop_apps(be) if pat.search(safe_name(be, a))]
        if apps or time.monotonic() >= deadline:
            return apps
        time.sleep(SETTLE_INTERVAL)


def action_info(be, node):
    """(has_action_iface, count, names) — None from be.actions() means the
    Action interface itself is missing (the GTK3 case)."""
    try:
        acts = be.actions(node)
    except Exception:
        return False, 0, []
    if acts is None:
        return False, 0, []
    names = [a for a in acts if a]
    return True, len(acts), names


def states_of(be, node):
    try:
        return sorted(be.states(node))
    except Exception:
        return []


def walk_app(be, app, label, out):
    """One app -> JSONL lines for every direct menu-bar item. Iterative,
    frame-aware breadcrumb, same push order discipline as probe_atspi
    (reverse push keeps child index order); read-only throughout."""
    t0 = time.monotonic()
    bus_name = safe_name(be, app)  # probe_atspi has NO safe_name — the
    # bench copy exposes none (AttributeError crash);
    # this helper defines its own right above
    written = walked = 0
    stack = [(app, "", "")]  # (node, breadcrumb, frame)
    while stack:
        if walked >= CAP or time.monotonic() - t0 > BUDGET:
            break
        node, path, frame = stack.pop()
        try:
            role = be.role(node)
        except Exception:
            continue
        walked += 1
        if role == "frame":
            title = (be.name(node) or "").strip()[:80]
            fs = ",".join(states_of(be, node))
            frame = f"{title}|{fs}" if title or fs else role
        if role == "menu bar":
            try:
                cc = be.child_count(node)
            except Exception:
                cc = 0
            for i in range(cc):
                try:
                    item = be.child(node, i)
                    item_role = be.role(item)
                except Exception:
                    continue
                has, count, names = action_info(be, item)
                out.write(
                    json.dumps(
                        {
                            "app": label,
                            "bus_name": bus_name,
                            "window": frame,
                            "name": (be.name(item) or "").strip(),
                            "role": item_role,
                            "states": states_of(be, item),
                            "has_action": has,
                            "action_count": count,
                            "action_names": names,
                            "path": "/".join((f"{path}/menu bar[{i}]").split("/")[-3:]),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                written += 1
            # submenu contents would need the menu open — not recorded.
            continue
        try:
            cc = be.child_count(node)
        except Exception:
            cc = 0
        for i in reversed(range(cc)):
            try:
                child = be.child(node, i)
            except Exception:
                continue
            here = f"{path}/{role}" if path else role
            stack.append((child, here, frame))
    return written, walked


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1][:400])
    ap.add_argument(
        "--app", required=True, help="regex matching AT-SPI app node names (case-insensitive)"
    )
    ap.add_argument(
        "--label",
        default=None,
        help="scenario label recorded in every row (default: the --app regex)",
    )
    ap.add_argument("--out", required=True, help="JSONL output path")
    ap.add_argument(
        "--settle",
        type=float,
        default=30.0,
        help="max seconds to wait for the app to appear on the a11y bus (2 s intervals)",
    )
    args = ap.parse_args()
    label = args.label or args.app

    try:
        be = probe_atspi.make_backend("auto")
    except SystemExit as e:
        print(f"BACKEND-UNUSABLE: {e}")
        return 0

    pat = re.compile(args.app, re.I)
    apps = wait_for_apps(be, pat, args.settle)
    if not apps:
        seen = [safe_name(be, a) for a in desktop_apps(be)]
        print(f"NO-MATCH app={label} seen={json.dumps(seen, ensure_ascii=False)}")
        Path(args.out).write_text("", encoding="utf-8")
        return 0

    total = 0
    with open(args.out, "w", encoding="utf-8") as out:
        for app in apps:
            written, walked = walk_app(be, app, label, out)
            total += written
            print(
                f"MATCHED app={label} bus_name="
                f"{safe_name(be, app)!r} "
                f"items={written} walked={walked}"
            )
    print(f"DONE app={label} total_items={total} out={args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
