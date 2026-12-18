#!/usr/bin/env python3
"""mpris_watch.py — in-guest MPRIS PlaybackStatus timeline recorder.

RUN IN THE GUEST (system python3 is fine; it only shells out to qdbus):

    python3 ~/linux_voice_access/tests/e2e/scenarios/s3_helpers/mpris_watch.py \
        --out /tmp/e2e-mpris-watch.jsonl --duration 120 --interval 0.4

WHY IT EXISTS: `ctx.inject()` blocks for the whole phrase list, so a scenario
cannot sample an OS state between two delivered phrases. B12 must see the
INTERMEDIATE of "play, play" — Playing after the first press, Paused after the
second — and one inject call carries both presses. This watcher runs beside
the injector and records every status change with a timestamp, so the
scenario reads the ordered transition sequence out of one file afterwards.

Output (JSONL, flushed per line, one line per observed state):
    {"phase":"baseline","name":"org.mpris.MediaPlayer2.mpv",
     "status":"Paused","t":1764...,"seq":0}          # first sight of a name
    {"phase":"change","name":"...","status":"Playing","t":...,"seq":1}
    {"phase":"end","name":null,"status":null,"duration":120.0,"seq":N}

Names are re-discovered from the session bus every cycle (unless --name pins
them), so a player that appears mid-run is picked up and recorded as a new
baseline line. Status reads never abort the loop: a vanished player becomes
"status":"error:<class>" and stays on the timeline as evidence.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time

IFACE = "org.mpris.MediaPlayer2.Player"
PROPS = "org.freedesktop.DBus.Properties.Get"
PREFIX = "org.mpris.MediaPlayer2."
TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")


def qdbus_tool() -> str | None:
    for tool in TOOLS:
        if shutil.which(tool):
            return tool
    return None


def call(tool: str, argv: list[str], timeout: float = 2.0) -> str:
    proc = subprocess.run([tool, *argv], capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(" ".join((proc.stderr or "").split())[:120] or f"exit {proc.returncode}")
    return (proc.stdout or "").strip()


def names(tool: str, pinned: list[str]) -> list[str]:
    if pinned:
        return list(pinned)
    out = call(tool, [])
    return [ln.strip() for ln in out.splitlines() if ln.strip().startswith(PREFIX)]


def status(tool: str, name: str) -> str:
    try:
        return (
            call(tool, [name, "/org/mpris/MediaPlayer2", PROPS, IFACE, "PlaybackStatus"]) or "empty"
        )
    except Exception as e:
        return f"error:{e.__class__.__name__}"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Record MPRIS PlaybackStatus transitions to a JSONL file"
    )
    ap.add_argument("--out", required=True)
    ap.add_argument("--duration", type=float, default=120.0)
    ap.add_argument("--interval", type=float, default=0.4)
    ap.add_argument(
        "--name",
        action="append",
        default=[],
        help="pin these bus names instead of discovering them (repeatable)",
    )
    args = ap.parse_args()

    tool = qdbus_tool()
    with open(args.out, "w", encoding="utf-8") as fh:

        def emit(row: dict) -> None:
            fh.write(json.dumps(row) + "\n")
            fh.flush()

        if tool is None:
            emit({"phase": "error", "error": "no qdbus binary on this guest"})
            return 2

        seen: dict[str, str] = {}
        seq = 0
        start = time.monotonic()
        while time.monotonic() - start < args.duration:
            try:
                found = names(tool, args.name)
            except Exception as e:
                emit(
                    {
                        "phase": "error",
                        "error": f"name discovery: {e}",
                        "t": time.time(),
                        "seq": seq,
                    }
                )
                found = list(seen)
            for name in found:
                st = status(tool, name)
                if seen.get(name) != st:
                    emit(
                        {
                            "phase": "baseline" if name not in seen else "change",
                            "name": name,
                            "status": st,
                            "t": time.time(),
                            "seq": seq,
                        }
                    )
                    seen[name] = st
                    seq += 1
            for name in [n for n in seen if n not in found]:
                emit({"phase": "gone", "name": name, "status": None, "t": time.time(), "seq": seq})
                del seen[name]
                seq += 1
            time.sleep(max(0.05, args.interval))
        emit(
            {
                "phase": "end",
                "name": None,
                "status": None,
                "duration": round(time.monotonic() - start, 2),
                "seq": seq,
            }
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
