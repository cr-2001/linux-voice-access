#!/usr/bin/env python3
"""VS-8.2 end-to-end spike: AT-SPI walk -> numbered chips -> doAction.

Run in the guest from ~/voicectl (system python3 = pyatspi + PySide6):
  python3 scripts/hint_spike.py [--click N]... [--keep-overlay]

Walks the firefox app through voicectl.atspi_host (the production lane:
destructive blocklist included), numbers the tagged elements, shows them
on the layer-shell overlay (overlay_spike.py), then for each --click N
fires doAction("click") on that element through the SAME host process the
walk ran in. Finally it re-walks and re-activates the first id: the host
must answer "unknown node id" — the stale-handle guard the daemon-side
validation rides on. Prints the element table so a run pairs every number
with role/name/rect for the verdict record.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SP = REPO / "scripts"
CHIPS_JSON = "/tmp/hint_chips.json"


class Host:
    """Line-JSON client for voicectl.atspi_host."""

    def __init__(self) -> None:
        self._next = 0
        self.p = subprocess.Popen(
            [sys.executable, "-m", "voicectl.atspi_host"],
            cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO / "src")},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            bufsize=1)

    def req(self, **d):
        self._next += 1
        sid = self._next
        d["id"] = sid
        self.p.stdin.write(json.dumps(d) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("atspi_host died mid-request")
            r = json.loads(line)
            if r.get("id") == sid:
                return r

    def stop(self) -> None:
        self.p.terminate()


def active_title(app):
    r = subprocess.run(
        ["kdotool", "search", "--class", app, "getactivewindow",
         "getwindowname"], capture_output=True, text=True)
    return r.stdout.strip()


def walk(host, app):
    res = host.req(op="interactive", app=app, cap=400, budget=4.0,
                   with_rect=True, active_title=active_title(app))
    if not res["ok"]:
        raise SystemExit(f"walk failed: {res}")
    tagged, ghosts = [], 0
    for row in res["nodes"]:
        rect = row.get("rect")
        # VS-8 finding: Firefox's hidden GTK menubar reports real-size
        # rects at y=0 behind the tab strip; tags there are lies. On this
        # stack Firefox never shows that menubar at all, so the spike
        # drops the whole role. The daemon gate needs the same rule.
        if row["role"] == "menu":
            ghosts += 1
            continue
        if rect and rect[2] > 0 and rect[3] > 0:
            tagged.append((row["id"], row, rect))
    if ghosts:
        print(f"filtered {ghosts} zero-rect menu ghosts")
    return tagged


def show_overlay(tagged):
    subprocess.run(["pkill", "-f", "overlay_spike.py"], capture_output=True)
    time.sleep(0.5)
    chips = [{"label": str(i + 1), "x": max(0, rect[0]),
              "y": max(0, rect[1] - 26)}
             for i, (_, _, rect) in enumerate(tagged)]
    Path(CHIPS_JSON).write_text(json.dumps(chips))
    ov = subprocess.Popen(
        [sys.executable, str(SP / "overlay_spike.py"), CHIPS_JSON,
         str(SP / "overlay_spike.qml")],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.5)
    return ov


def main() -> int:
    clicks, keep, app = [], False, "firefox"
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--click":
            clicks.append(int(argv[i + 1]))
        elif a == "--keep-overlay":
            keep = True
        elif a == "--app":
            app = argv[i + 1]

    host = Host()
    print("ping:", host.req(op="ping"))
    host.req(op="ensure_enabled")

    tagged = walk(host, app)
    print(f"tagged {len(tagged)} elements (number ceiling for the map)")
    for i, (nid, row, rect) in enumerate(tagged):
        print(f"{i + 1:3d} id={nid:<3} {row['role']:<18} "
              f"{row['name'][:40]:<40} {rect}")

    ov = show_overlay(tagged)
    print("overlay shown")

    for n in clicks:
        nid = tagged[n - 1][0]
        r = host.req(op="activate", node=nid, verb="click")
        print(f"click {n}:", r)
        time.sleep(1.5)

    stale_id = tagged[0][0]
    walk(host, app)  # replaces the host's id map
    r = host.req(op="activate", node=stale_id, verb="click")
    print("stale:", r)

    if not keep:
        ov.terminate()
    host.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
