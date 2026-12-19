#!/usr/bin/env python3
"""node_rects.py — IN-GUEST absolute-rect emitter (A6 kit).

The numbers-overlay work (//) positions tags on element
rects, so a testbed must be able to assert those rects WITHOUT pixels:
this helper walks one app's AT-SPI tree and writes one JSONL row per
frame/dialog/interactive node with its absolute on-screen rectangle —
the same Component-extents access tests/bench/probe_atspi.py's rect_ok uses,
emitted instead of bool'd.

Read-only walk: no actions, no state writes. Rows are keyed by a
breadcrumb path (same discipline as menu_matrix.py) so two independent
launches of the same layout can be compared row-for-row.

Run inside the guest (needs the a11y bus):
    node_rects.py --app '(?i)konsole' --out /tmp/rects.jsonl
"""

import json
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]  # .../s4_helpers -> repo root
sys.path.insert(0, str(REPO / "tests" / "bench"))
import probe_atspi  # noqa: E402  (backends + make_backend, synced by design)

CAP = 400
BUDGET = 30.0
SETTLE_INTERVAL = 2.0

#: roles a tag could ever sit on, plus the window frames themselves
INTEREST = {
    "frame",
    "dialog",
    "menu bar",
    "menu item",
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "combo box",
    "entry",
    "password text",
    "text",
    "slider",
    "spin button",
    "list item",
    "table cell",
    "tab",
    "page tab",
    "header",
    "column header",
}


def safe_name(be, node) -> str:
    try:
        return be.name(node) or ""
    except Exception:
        return "<unreadable node>"


def rect(be, node):
    """Absolute on-screen [x, y, w, h] or None — backend-split exactly
    like probe_atspi.rect_ok (which bool-ifies the same call)."""
    try:
        if getattr(be, "id", "") == "gi-Atspi":
            ic = node.get_component_iface()
            if ic is None:
                return None
            r = ic.get_extents(be._a.CoordType.SCREEN)
            if isinstance(r, tuple):  # GI out-arg style: (bool, Rect)
                r = r[-1]
            return [r.x, r.y, r.width, r.height]
        ic = node.queryComponent()
        x, y, w, h = ic.getExtents(be._p.DESKTOP_COORDS)
        return [x, y, w, h]
    except NotImplementedError:
        return None
    except Exception:
        return None


def desktop_apps(be):
    apps, i = [], 0
    d = be.desktop()
    while i < d.get_child_count():
        try:
            a = be.child(d, i)
        except Exception:
            break
        if a is not None:
            apps.append(a)
        i += 1
    return apps


def wait_for_apps(be, pat, settle):
    deadline = time.monotonic() + settle
    out = []
    while True:
        out = [a for a in desktop_apps(be) if pat.search(safe_name(be, a))]
        if out or time.monotonic() > deadline:
            return out
        time.sleep(SETTLE_INTERVAL)


def states_of(be, node):
    try:
        return sorted(be.states(node))
    except Exception:
        return []


def walk_app(be, app, label, out):
    """JSONL row per INTEREST-role node: absolute rect when the Component
    interface answers, rect:null (still a row) when it does not — the
    honest rect_seen/rect_ok coverage split of the bench stats."""
    t0 = time.monotonic()
    bus_name = safe_name(be, app)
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
        if role in ("frame", "dialog"):
            title = (be.name(node) or "").strip()[:80]
            fs = ",".join(states_of(be, node))
            frame = f"{title}|{fs}" if title or fs else role
        if role in INTEREST:
            out.write(
                json.dumps(
                    {
                        "app": label,
                        "bus_name": bus_name,
                        "window": frame,
                        "name": (safe_name(be, node) or "").strip()[:80],
                        "role": role,
                        "path": "/".join(f"{path}/{role}"[-120:].split("/")[-4:]),
                        "states": states_of(be, node),
                        "rect": rect(be, node),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            written += 1
        try:
            cc = be.child_count(node)
        except Exception:
            cc = 0
        for i in reversed(range(cc)):
            try:
                child = be.child(node, i)
            except Exception:
                continue
            stack.append((child, f"{path}/{role}", frame))
    return written, walked


def main():
    import argparse

    ap = argparse.ArgumentParser(description="AT-SPI absolute-rect emitter")
    ap.add_argument(
        "--app", required=True, help="regex matching AT-SPI app node names (case-insensitive)"
    )
    ap.add_argument("--label", default=None, help="scenario label recorded in every row")
    ap.add_argument("--out", required=True, help="JSONL output path")
    ap.add_argument(
        "--settle", type=float, default=30.0, help="max seconds to wait for the app on the bus"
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
                f"MATCHED app={label} bus_name={safe_name(be, app)!r} "
                f"rows={written} walked={walked}"
            )
    print(f"DONE app={label} total_rows={total} out={args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
