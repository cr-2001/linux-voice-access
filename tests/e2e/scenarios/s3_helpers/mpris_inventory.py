#!/usr/bin/env python3
"""mpris_inventory.py — in-guest inventory of every MPRIS player on the bus.

RUN IN THE GUEST (system python3; it only shells out to busctl/qdbus and
reads /proc):

    python3 ~/voicectl/tests/e2e/scenarios/s3_helpers/mpris_inventory.py

Prints ONE JSON object to stdout:

    {"kind": "mpris-inventory", "players": [
      {"bus_name": "org.mpris.MediaPlayer2.mpv", "player_name": "mpv",
       "identity": "mpv", "playback_status": "Paused", "can_play": "true",
       "pid": "4112", "cmdline": "mpv --idle --force-window --no-audio"},
      ...], "warnings": ["..."]}

WHY: VS-30 is the open question of WHICH player a consumer key reaches when
several are registered (last-clicked vs focused). The evidence for that
decision is exactly this table — bus name, MPRIS Identity, owning PID and the
full command line, because the command line is what distinguishes two mpv
instances that share one Identity. B12 records it before and after the press
that started the key; it never asserts on it.

Name+PID come from `busctl --user list` (one call, and it carries the PID
column qdbus has no equivalent of); properties from qdbus, one Properties.Get
each. Every failure is collected into "warnings" instead of raising: a partial
inventory is still inventory.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

PREFIX = "org.mpris.MediaPlayer2."
TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")


def run(argv: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout)
    except Exception as e:
        return 124, "", f"{e.__class__.__name__}: {e}"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def qdbus_tool() -> str | None:
    for tool in TOOLS:
        if shutil.which(tool):
            return tool
    return None


def bus_names_and_pids(warn: list[str], prefix: str = PREFIX
                       ) -> dict[str, str]:
    """{bus_name: pid} for every org.mpris.MediaPlayer2.* name.

    `busctl --user list` is asked for the WHOLE bus and filtered here: this
    systemd (259) answers "Too many arguments" to a positional pattern, and
    the header line falls out of the prefix filter by itself. The PID column
    is whichever numeric column follows the name — the layout changes with
    the busctl build, and only one column is ever a number."""
    rc, out, err = run(["busctl", "--user", "list"])
    if rc != 0:
        warn.append(f"busctl list failed: "
                    f"{' '.join((err or out).split())[:160]}")
        return {}
    found: dict[str, str] = {}
    for ln in out.splitlines():
        cols = ln.split()
        if len(cols) < 3 or not cols[0].startswith(prefix):
            continue
        pid = next((c for c in cols[1:] if c.isdigit()), "")
        found[cols[0]] = pid
    return found


def prop(tool: str, bus_name: str, iface: str, member: str,
         warn: list[str]) -> str:
    rc, out, err = run([tool, bus_name, "/org/mpris/MediaPlayer2",
                        "org.freedesktop.DBus.Properties.Get", iface, member])
    if rc != 0:
        warn.append(f"{bus_name} {member}: "
                    f"{' '.join((err or out).split())[:120]}")
        return ""
    return out.strip()


def cmdline(pid: str) -> str:
    if not pid.isdigit():
        return ""
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
    except OSError:
        return ""
    parts = [p.decode("utf-8", "replace") for p in raw.split(b"\0") if p]
    return " ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Inventory the MPRIS players on the session bus")
    ap.add_argument("--match", default=PREFIX,
                    help="bus-name prefix to inventory (default the MPRIS one)")
    args = ap.parse_args()

    warn: list[str] = []
    tool = qdbus_tool()
    if tool is None:
        warn.append("no qdbus binary — properties unreadable")
    owners = bus_names_and_pids(warn, args.match)
    if not owners and tool:
        rc, out, _ = run([tool])          # qdbus still knows the names
        if rc == 0:
            owners = {ln.strip(): "" for ln in out.splitlines()
                      if ln.strip().startswith(args.match)}
            warn.append("pids unavailable (busctl gave nothing); names from "
                        "qdbus only")

    players = []
    for bus_name in sorted(owners):
        row = {"bus_name": bus_name,
               "player_name": bus_name.rsplit(".", 1)[-1],
               "pid": owners.get(bus_name, ""),
               "cmdline": cmdline(owners.get(bus_name, ""))}
        if tool:
            row["identity"] = prop(tool, bus_name, "org.mpris.MediaPlayer2",
                                   "Identity", warn)
            row["playback_status"] = prop(tool, bus_name,
                                          "org.mpris.MediaPlayer2.Player",
                                          "PlaybackStatus", warn)
            row["can_play"] = prop(tool, bus_name,
                                   "org.mpris.MediaPlayer2.Player", "CanPlay",
                                   warn)
        players.append(row)

    print(json.dumps({"kind": "mpris-inventory", "prefix": args.match,
                      "count": len(players), "players": players,
                      "warnings": warn}, ensure_ascii=False))
    return 0 if players else 1


if __name__ == "__main__":
    sys.exit(main())
