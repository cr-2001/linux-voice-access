#!/usr/bin/env python
"""One verified focus move on the guest: activate the window whose title
matches, confirm the window manager agrees, then (with --app) confirm the
app owns the active accessibility seat — the level that decides where
keys land. Every wait is the shared poll.wait_for primitive; there are no
inline bash state machines left in the focus lane.

Exit 0 means the seat (or just the window, without --app) is proven and
chords behind `&&` may fire; exit 1 prints the named failure so the run
dies at the cause, not at some downstream wait."""

from __future__ import annotations

import argparse
import asyncio
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from poll import PollTimeoutError, wait_for

ACTIVATE_TIMEOUT_S = 5.0
SEAT_TIMEOUT_S = 3.0


def _sh(cmd: list[str], timeout: float = 10) -> str:
    """Run and return trimmed stdout; empty string on any failure."""
    try:
        finished = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return ""
    return finished.stdout.strip()


def _ladder(stack: str, pat: str):
    """(activate_once, active_name) pair for the stack's WM lane:
    x11 = wmctrl enumerate + xdotool; Wayland = kdotool enumeration with
    title matching (its search --class is broken here, title is not)."""
    title_rx = re.compile(pat, re.IGNORECASE)
    if stack == "x11":

        def activate() -> None:
            wid = _sh(
                ["bash", "-c", f"wmctrl -l | grep -iE {shlex.quote(pat)} | head -1 | awk '{{print $1}}'"]
            )
            if wid:
                _sh(["xdotool", "windowactivate", wid])

        def active_name() -> str:
            return _sh(["xdotool", "getactivewindow", "getwindowname"])

    else:

        def activate() -> None:
            for win in _sh(["kdotool", "search", "--name", ".*"]).split():
                if title_rx.search(_sh(["kdotool", "getwindowname", win])):
                    _sh(["kdotool", "windowactivate", win])
                    return

        def active_name() -> str:
            return _sh(["kdotool", "getactivewindow", "getwindowname"])

    return activate, active_name


async def focus_move(stack: str, pat: str, app: str) -> str:
    """Activate + verify (WM agreement, then AT-SPI seat); returns the
    active window name. PollTimeout names the stage that failed."""
    activate, active_name = _ladder(stack, pat)
    title_rx = re.compile(pat, re.IGNORECASE)

    def wm_agrees() -> str | None:
        # Re-activate every pass: the WM's active claim can be granted while
        # the seat lags behind (kdotool reports the new window while
        # keyboard focus stays in the old app), and the seat
        # check below only passes once a later push actually moves it.
        activate()
        name = active_name()
        return name if title_rx.search(name) else None

    name = await wait_for(
        f"window matching {pat!r} active",
        wm_agrees,
        timeout=ACTIVATE_TIMEOUT_S,
        interval=0.2,
    )
    if app:
        seat_cmd = [
            sys.executable,
            str(Path(__file__).resolve().parent / "focus_state.py"),
            "--print-app",
            "--app",
            app,
        ]
        await wait_for(
            f"accessibility seat of {app!r}",
            lambda: _sh(seat_cmd, timeout=20) or None,
            timeout=SEAT_TIMEOUT_S,
            interval=0.1,
        )
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description="verified guest focus move")
    parser.add_argument("--stack", choices=("wayland", "x11"), required=True)
    parser.add_argument("--title-pat", required=True, help="ERE over the window title")
    parser.add_argument("--app", default="", help="AT-SPI app whose seat must go active")
    args = parser.parse_args()
    try:
        name = asyncio.run(focus_move(args.stack, args.title_pat, args.app))
    except PollTimeoutError as exc:
        print(f"FOCUS-MOVE-FAILED {exc}", file=sys.stderr)
        return 1
    print(f"FOCUS-MOVE ok active={name!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
