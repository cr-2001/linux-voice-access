#!/usr/bin/env python
"""Focus one accessibility node by role (optionally name-fragment) inside
the app owning the ACTIVE frame — deterministic setup for cells that need
"a hyperlink focused", without keyboard Tab navigation through whatever
dialog, cookie banner or tab-order change the app happens to show.

Synchronous AT-SPI walk (pyatspi, same API as focus_state), grabFocus on
the first match, then confirmation that the node really holds
STATE_FOCUSED before exiting 0. A move that AT-SPI accepted but the app
ignored exits 1 with the reason — a cell must never dictate into the
wrong focus and pass.

Usage (inside the guest):

    python3 role_focus.py --app firefox --role-regex '^link$' [--name 'Contact']

Exit 0 prints the role of the focused node; exit 1 prints the failure.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import time
from pathlib import Path

import pyatspi

sys.path.insert(0, str(Path(__file__).resolve().parent))
from poll import PollTimeoutError, wait_for

MAX_DEPTH = 40


def _find_match(app, role_re, name_frag, depth=0):
    # Walk every frame: the ACTIVE frame of a browser is the top-level
    # window and page content lives one frame below it, so a frame-level
    # filter would never see document nodes.

    if depth > MAX_DEPTH:
        return None
    try:
        role = (app.getRoleName() or "").lower()
        if role_re.search(role) and (not name_frag or name_frag in (app.name or "").lower()):
            return app
    except Exception:
        return None  # defunct mid-walk: this subtree has no answer
    for child in app:
        hit = _find_match(child, role_re, name_frag, depth + 1)
        if hit is not None:
            return hit
    return None


def _active_app(app_fragment: str):
    for app in pyatspi.Registry.getDesktop(0):
        try:
            name = (app.name or "").lower()
        except Exception:
            continue
        if app_fragment and app_fragment not in name and name not in app_fragment:
            continue
        try:
            if any(
                frame.getState().contains(pyatspi.STATE_ACTIVE) for frame in app
            ):
                return app
        except Exception:
            continue
    return None


def main() -> int:
    return asyncio.run(_main())


async def _main() -> int:
    parser = argparse.ArgumentParser(description="AT-SPI role focus (e2e harness only)")
    parser.add_argument("--app", required=True, help="app-name fragment (case-insensitive)")
    parser.add_argument("--role-regex", required=True, help="role pattern to focus")
    parser.add_argument("--name", default="", help="lowercased name fragment filter")
    args = parser.parse_args()
    role_re = re.compile(args.role_regex)

    def focus_once() -> str | None:
        app = _active_app(args.app.lower())
        if app is None:
            return None
        node = _find_match(app, role_re, args.name.lower())
        if node is None:
            return None
        try:
            node.queryComponent().grabFocus()
        except Exception:
            return None
        for _ in range(20):
            time.sleep(0.1)
            try:
                if node.getState().contains(pyatspi.STATE_FOCUSED):
                    return (node.getRoleName() or "").lower()
            except Exception:
                return None
        return None

    def seen_apps() -> str:
        names = []
        for app in pyatspi.Registry.getDesktop(0):
            try:
                active = any(
                    frame.getState().contains(pyatspi.STATE_ACTIVE) for frame in app
                )
                names.append((app.name or "?") + ("*" if active else ""))
            except Exception:
                continue
        return " ".join(names)

    try:
        role = await wait_for(
            f"focused {args.role_regex!r} in {args.app!r} (desktop: {seen_apps()})",
            focus_once,
            timeout=5.0,
            interval=0.05,
        )
    except PollTimeoutError as exc:
        print(f"ROLE-FOCUS-FAILED {exc}", file=sys.stderr)
        return 1
    print(f"ROLE-FOCUS ok role={role!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
