#!/usr/bin/env python
"""Print the role of the accessibility object holding keyboard focus inside
one app — or nothing. Synchronous AT-SPI state walk (pyatspi, the same
accessibility API the daemon's tree walks use), so it answers correctly
even while at-spi's signal broadcast lane is stalling.

Used by inject_main's wait_focus hook as the state fallback: the event
cache is the fast path, this is the truth. --app matches case-insensitively
against the app's accessibility name in either direction ("kate" names
"Kate", "org.kde.kate" names "kate"); --role-regex decides which focused
object counts as a hit."""

from __future__ import annotations

import argparse
import re
import sys

import pyatspi

MAX_DEPTH = 40


def find_focused(node, role_re, depth: int = 0):
    if depth > MAX_DEPTH:
        return None
    try:
        if node.getState().contains(pyatspi.STATE_FOCUSED):
            role = (node.getRoleName() or "").lower()
            if role_re.search(role):
                return role
    except Exception:
        return None  # defunct mid-walk: this subtree has no answer
    for child in node:
        hit = find_focused(child, role_re, depth + 1)
        if hit:
            return hit
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", default=None, help="app-name fragment (case-insensitive)")
    parser.add_argument("--role-regex", default=None, help="focused-role pattern to hunt")
    parser.add_argument(
        "--print-app",
        action="store_true",
        help="print the name of the app owning an ACTIVE frame and exit, "
        "instead of hunting a role",
    )
    parser.add_argument(
        "--active-frame",
        action="store_true",
        help="only consider apps owning an ACTIVE frame (synchronous answer "
        "for 'which app really has window focus', no event lane needed)",
    )
    args = parser.parse_args()
    wanted = (args.app or "").lower()
    for app in pyatspi.Registry.getDesktop(0):
        try:
            name = (app.name or "").lower()
        except Exception:
            continue
        if wanted and wanted not in name and name not in wanted:
            continue
        if (args.active_frame or args.print_app) and not any(
            _has_state(frame, pyatspi.STATE_ACTIVE) for frame in app
        ):
            continue
        if args.print_app:
            print(name)
            return 0
        role = find_focused(app, re.compile(args.role_regex))
        if role:
            print(role)
            return 0
    return 0


def _has_state(node, state) -> bool:
    try:
        return node.getState().contains(state)
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
