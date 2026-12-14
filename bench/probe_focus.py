#!/usr/bin/env python3
"""probe_focus.py — VS-7 AC #1 probe: the paste gate's focus facts, app by app.

RUN INSIDE A DESKTOP SESSION (the guest, or the owner host) WITH THE VENV —
it speaks raw AT-SPI over dbus-fast (system python3 has no dbus_fast):

    ~/voicectl/.venv/bin/python bench/probe_focus.py [--jsonl out.jsonl]
        [--apps konsole,kate,firefox,...]

WHAT IT MEASURES, per app cell (decision-18's open questions, measured,
never assumed):
  event     does `object:state-changed:focused` arrive at all when ONLY this
            probe has registered (one Registry RegisterEvent, no libatspi)
  role      GetRoleName of the focused object (the Konsole `terminal` truth)
  states    the GetState au bitset decoded to AtspiStateType names
  ifaces    GetInterfaces (org.a11y.atspi.EditableText presence)
  verdict   the gate's ladder (voicectl.focusgate.verdict_from) on those three
  latency   per-read ms (GetRoleName / GetState / GetInterfaces) and total

THE HANDSHAKE IS THE GATE'S: the constants, the signal parser and the
verdict path are imported from src/voicectl/focusgate.py — what passes here
is literally the daemon's decision code, and what fails here is a gate bug.

THE CELLS (drive, then read the cache): a window activation per app plus
per-app focus moves — Firefox: Ctrl+L (URL bar), then Tab until an
entry/text verdict (the page textarea), then Escape back to page content
(the non-editable refusal cell); Dolphin: window (file view) plus Ctrl+F
(search field); Transmission-GTK: window then Tabs; Chromium (the measured
adjacent of the Electron row — VSCodium is not on the guests): Ctrl+L with
--force-renderer-accessibility. Keys go out through voicectl's own uinput
VirtualKeyboard first (works both stacks, the daemon's own injection lane),
then xdotool/kdotool as fallbacks; the tool that answered is recorded.

Rows land as JSONL on stdout (and with --jsonl in a file): handshake, one
row per cell, and a summary. tests/bench/results/focus-gate-2026-12-08.md(+jsonl)
is this script's artifact on the VM bench.

SAFETY: READ-ONLY on the bus (three property reads + one RegisterEvent);
injection is key events into apps the probe launched itself. It never
touches the clipboard.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

# Wayland guest fact (probe run 1, 2026-12-08): a non-login ssh env carries
# no WAYLAND_DISPLAY, and apps launched without a display still "run" while
# showing nothing — every event-less cell was that. Default it for the
# children, exactly like lib/guest.py's ENV_PRE does for the harness.
if os.environ.get("XDG_SESSION_TYPE") == "wayland":
    os.environ.setdefault("WAYLAND_DISPLAY", "wayland-0")

from voicectl import focusgate as fg  # noqa: E402  (the gate's own code)

from dbus_fast import Message, MessageType, BusType  # noqa: E402
from dbus_fast.aio import MessageBus  # noqa: E402

STATE_NAMES = {  # the bits the ladder reads, named for the artifact
    "EDITABLE": fg.STATE_EDITABLE, "FOCUSED": fg.STATE_FOCUSED,
    "DEFUNCT": fg.STATE_DEFUNCT, "STALE": fg.STATE_STALE,
    "READ_ONLY": fg.STATE_READ_ONLY,
}

PROFILES = {  # the guest's fixture pages (lib/fixture.py URLs, probe copy)
    "firefox_profile": "/tmp/probe-ff",
    "chrome_profile": "/tmp/probe-chrome",
}
PAGES = REPO / "tests" / "e2e" / "pages"


def sh(cmd: str, timeout: int = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout)
        return p.returncode, (p.stdout or "").strip()
    except Exception as e:  # noqa: BLE001 - a bench probe reports, never dies
        return 255, f"{e.__class__.__name__}: {e}"


class Keys:
    """Focus-move injection with a recorded answer: uinput first (the
    daemon's own lane, both stacks), then xdotool, then kdotool."""

    def __init__(self, log) -> None:
        self._kb = None
        self.log = log

    def _uinput(self):
        if self._kb is None:
            try:
                from voicectl.uinput import VirtualKeyboard
                self._kb = VirtualKeyboard()
            except Exception as e:  # noqa: BLE001
                self.log(f"uinput unavailable ({e}) — key fallbacks only")
                self._kb = False
        return self._kb or None

    def send(self, spec: str) -> str:
        kb = self._uinput()
        if kb is not None:
            try:
                kb.send_chord(spec)
                return "uinput"
            except Exception as e:  # noqa: BLE001
                self.log(f"uinput send {spec!r} failed ({e})")
        for tool, argv in (("xdotool", f"xdotool key {spec}"),
                           ("kdotool", f"kdotool key {spec}")):
            rc, out = sh(argv, timeout=10)
            if rc == 0:
                return tool
        return "none"


class FocusProbe:
    """The gate's handshake, standalone: GetAddress -> a11y bus ->
    AddMatch + RegisterEvent -> parse focused=true -> verdict_for."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.latest: tuple[str, str] | None = None
        self.event = asyncio.Event()
        self.events_seen = 0
        self._bus = None

    def log(self, msg: str) -> None:
        print(f"[probe {time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def _call(self, dest, path, iface, member, signature=None, body=None):
        kw = {}
        if signature is not None:
            kw["signature"], kw["body"] = signature, body or []
        return Message(message_type=MessageType.METHOD_CALL, destination=dest,
                       path=path, interface=iface, member=member, **kw)

    async def start(self) -> dict:
        sess = await MessageBus(bus_type=BusType.SESSION).connect()
        reply = await sess.call(self._call(fg.A11Y_BUS_SERVICE,
                                           fg.A11Y_BUS_PATH,
                                           fg.A11Y_BUS_INTERFACE,
                                           "GetAddress"))
        address = reply.body[0]
        sess.disconnect()
        bus = await MessageBus(bus_address=address).connect()
        self._bus = bus
        await bus.call(self._call("org.freedesktop.DBus",
                                  "/org/freedesktop/DBus",
                                  "org.freedesktop.DBus", "AddMatch", "s",
                                  ["type='signal',"
                                   f"interface='{fg.EVENT_INTERFACE}',"
                                   "member='StateChanged'"]))
        bus.add_message_handler(self._on_signal)
        reg = await bus.call(self._call(fg.REGISTRY_SERVICE, fg.REGISTRY_PATH,
                                        fg.REGISTRY_INTERFACE, "RegisterEvent",
                                        "sas", [fg.FOCUS_EVENT, [], ""]))
        reg_ok = reg is not None and reg.message_type != MessageType.ERROR
        info = {"kind": "handshake", "address": address,
                "register_event": fg.FOCUS_EVENT, "register_ok": reg_ok}
        self.rows.append(info)
        return info

    def _on_signal(self, msg: Message) -> None:
        """The gate's parse rules, applied with the probe's own capture:
        keep the last (bus, path) with focused=true and wake the cell."""
        if (msg.message_type != MessageType.SIGNAL
                or msg.member != "StateChanged"
                or msg.interface != fg.EVENT_INTERFACE
                or not msg.body or len(msg.body) < 4):
            return
        state, enabled = None, False
        if isinstance(msg.body[1], str) and msg.body[2] is not None:
            state, enabled = msg.body[1], bool(msg.body[2])
        elif msg.body[0] == "focused":
            state, enabled = "focused", bool(msg.body[1])
        if state != "focused" or not enabled:
            return
        source = fg._context_source(msg.body[3])
        if source is None and (str(msg.sender).startswith(":")
                               and str(msg.path).startswith("/")):
            source = (msg.sender, msg.path)  # atk bridge: object on the header
        if source is None:
            return
        self.latest = source
        self.events_seen += 1
        self.event.set()

    async def cell(self, app: str, cell: str, wait_s: float = 2.5) -> dict:
        """Read the latest focused verdict after the cell's action."""
        source = self.latest
        row = {"kind": "cell", "app": app, "cell": cell,
               "event": source is not None, "source": None, "role": None,
               "states": None, "ifaces": None, "editable": None,
               "reason": None, "latencies_ms": None, "total_ms": None}
        if source is None:
            self.rows.append(row)
            print(f"  {app}/{cell}: event=False (no focused=true event within "
                  "the wait)", flush=True)
            return row
        bus_name, path = source
        row["source"] = f"{bus_name} {path}"
        t0 = time.monotonic()
        v = await fg.FocusGate.verdict_for(self._bus, bus_name, path, 0)
        row["total_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
        row["role"] = v.role or None
        row["states"] = [n for n, bit in sorted(STATE_NAMES.items(),
                                                key=lambda kv: kv[1])
                         if fg._state(v.states, bit)]
        row["ifaces"] = v.interfaces
        row["editable"] = v.editable
        row["reason"] = v.reason or None
        row["latencies_ms"] = {k: round(x, 2)
                               for k, x in v.latencies.items()}
        self.rows.append(row)
        print(f"  {app}/{cell}: event={row['event']} role={row['role']!r} "
              f"states={row['states']} EditableText={'org.a11y.atspi.EditableText' in (row['ifaces'] or [])} "
              f"editable={row['editable']} reason={row['reason']!r} "
              f"lat={row['latencies_ms']}", flush=True)
        return row


def launch(app: str, *argv: str) -> None:
    cmd = " ".join([app, *argv])
    sh(f"setsid {cmd} </dev/null >/dev/null 2>&1 &")


CANDIDATES = ("konsole", "kate", "dolphin", "transmission-gtk", "firefox",
              "chromium-browser")


async def kill_others(keep: str, log) -> None:
    """One app at a time: the probe reads the LAST focused event, so a live
    Konsole steals Firefox's cells (measured 2026-12-08 — every early
    "firefox" row was really Konsole's widget). Kill the other candidates
    before each app section."""
    def _kill(p: str) -> bool:
        cmd = (f"pkill -x {p}" if len(p) <= 15
               else f"pkill -f '{p[:10]}[{p[10:]}]'")
        return sh(cmd)[0] == 0

    killed = [p for p in CANDIDATES if p != keep and _kill(p)]
    if killed:
        log(f"killed for isolation: {', '.join(killed)}")
        await asyncio.sleep(1.5)


def click_xy(x: int, y: int) -> bool:
    """X11-only focus click (the x11 stack's textarea cell); Wayland has no
    XTEST door and the probe does not fake one."""
    if not os.environ.get("DISPLAY"):
        return False
    return sh(f"xdotool mousemove --sync {x} {y} click 1")[0] == 0


def notes_rect() -> tuple[int, int] | None:
    """Center of the fixture page's "Notes field" entry via the a-suite's
    in-guest rect emitter (s4_helpers/node_rects.py, system python3 =
    pyatspi); None when no rect answers."""
    out = "/tmp/probe-rects.jsonl"
    rc, _ = sh(f"python3 {REPO}/tests/e2e/scenarios/s4_helpers/"
               f"node_rects.py --app firefox --label probe --out {out} "
               "--settle 20", timeout=240)
    try:
        for ln in Path(out).read_text(encoding="utf-8").splitlines():
            row = json.loads(ln)
            if (row.get("name") == "Notes field" and row.get("role") == "entry"
                    and row.get("rect")):
                x, y, w, h = row["rect"]
                return x + w // 2, y + h // 2
    except Exception:
        return None
    return None


def _wid_arg(tool: str, wid: str) -> str:
    # kdotool ids are {uuid} strings and the braces are SYNTAX (fixture
    # _wid_arg, live on kwin_wayland); xdotool takes numeric ids verbatim.
    if tool == "kdotool" and not wid.startswith("{"):
        return "{" + wid + "}"
    return wid


def activate(app_class: str) -> str:
    """Raise+focus app_class's window, mirroring Fixture.focus_window:
    search -> windowactivate with the id (kdotool takes NO --sync on this
    build and needs braced ids; xdotool keeps --sync for the X11 stack);
    verified by getactivewindow. Returns the tool that answered."""
    wid = ""
    for tool in ("kdotool", "xdotool"):
        out = sh(f"{tool} search {re.escape(app_class)}", timeout=15)[1]
        ids = [ln.strip() for ln in out.splitlines()
               if ln.strip().isdigit() or ln.strip().startswith("{")]
        if ids:
            wid = ids[0]
            break
    if not wid:
        return "none"
    for tool in ("kdotool", "xdotool"):
        verb = (f"windowactivate {_wid_arg(tool, wid)}" if tool == "kdotool"
                else f"windowactivate --sync {wid}")
        rc, _ = sh(f"{tool} {verb}", timeout=15)
        if rc != 0:
            continue
        want = _wid_arg(tool, wid)
        for _ in range(8):
            got = sh(f"{tool} getactivewindow", timeout=10)[1]
            if got == want or got.strip("{}") == wid.strip("{}"):
                return tool
            time.sleep(0.5)
    return "none"


async def wait_event(probe: FocusProbe, settle: float = 0.6,
                     timeout: float = 3.0) -> None:
    """Let the focused event for the last action arrive (or the timeout
    pass), then a settle pause so the queries hit a stable object."""
    try:
        await asyncio.wait_for(probe.event.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    probe.event.clear()
    await asyncio.sleep(settle)


async def probe_apps(probe: FocusProbe, keys: Keys, apps: list[str]) -> None:
    pages_url = str(PAGES / "long-article.html")
    # seed the deterministic firefox profile exactly like lib/fixture.py
    ff_profile = PROFILES["firefox_profile"]
    alive = sh("pgrep firefox")[0] == 0
    if not alive:
        sh(f"rm -rf {ff_profile} && mkdir -p {ff_profile} && printf "
           "'user_pref(\"browser.startup.page\", 0);\\n' "
           f"> {ff_profile}/user.js")

    if "konsole" in apps:
        await kill_others("konsole", probe.log)
        launch("konsole")
        sh("pgrep -x konsole", timeout=30)  # cheap presence check
        for _ in range(30):
            if sh("pgrep -x konsole")[0] == 0:
                break
            await asyncio.sleep(1.0)
        probe.latest = None
        activate("konsole")
        await wait_event(probe)
        await probe.cell("konsole", "window:terminal")

    if "kate" in apps:
        await kill_others("kate", probe.log)
        sh("touch /tmp/probe-kate.txt")
        if sh("pgrep -x kate")[0] != 0:
            launch("kate", "/tmp/probe-kate.txt")
            for _ in range(30):
                if sh("pgrep -x kate")[0] == 0:
                    break
                await asyncio.sleep(1.0)
        probe.latest = None
        activate("kate")
        await wait_event(probe)
        await probe.cell("kate", "window:editor")

    if "dolphin" in apps:
        await kill_others("dolphin", probe.log)
        if sh("pgrep -x dolphin")[0] != 0:
            launch("dolphin", "/home/tester")
            for _ in range(30):
                if sh("pgrep -x dolphin")[0] == 0:
                    break
                await asyncio.sleep(1.0)
            await asyncio.sleep(2.0)
        probe.latest = None
        activate("dolphin")
        await wait_event(probe)
        await probe.cell("dolphin", "window:fileview")
        probe.latest = None
        activate("dolphin")
        tool = keys.send("ctrl+f")
        await wait_event(probe)
        row = await probe.cell("dolphin", "ctrl+f:searchfield")
        row["key_tool"] = tool

    if "transmission" in apps:
        await kill_others("transmission-gtk", probe.log)
        if sh("pgrep -x transmission-gtk")[0] != 0:
            launch("transmission-gtk")
            for _ in range(30):
                if sh("pgrep -x transmission-gtk")[0] == 0:
                    break
                await asyncio.sleep(1.0)
            await asyncio.sleep(3.0)
        probe.latest = None
        activate("transmission")
        await wait_event(probe)
        await probe.cell("transmission-gtk", "window:default")
        for i in (1, 2, 3):
            probe.latest = None
            tool = keys.send("Tab")
            await wait_event(probe)
            row = await probe.cell("transmission-gtk", f"tab:{i}")
            row["key_tool"] = tool

    if "firefox" in apps:
        await kill_others("firefox", probe.log)
        launch("firefox", "--no-remote", "--profile", ff_profile, pages_url)
        for _ in range(60):
            if sh("pgrep -x firefox")[0] == 0:
                break
            await asyncio.sleep(1.0)
        await asyncio.sleep(6.0)  # page + a11y tree settle
        probe.latest = None
        activate("firefox")
        await wait_event(probe)
        await probe.cell("firefox", "window:focusable")
        probe.latest = None
        tool = keys.send("ctrl+l")
        await wait_event(probe)
        row = await probe.cell("firefox", "ctrl+l:urlbar")
        row["key_tool"] = tool
        # Tab through the chrome until an entry/text verdict — the page's
        # #notes text input is the textarea cell; every hop is recorded.
        for i in range(1, 13):
            probe.latest = None
            tool = keys.send("Tab")
            await wait_event(probe, settle=0.4)
            row = await probe.cell("firefox", f"tab:{i}")
            row["key_tool"] = tool
            if row["editable"]:
                break
        # X11-only textarea cell: click the fixture's Notes field entry
        # dead-center (rect from the a-suite's node_rects emitter) so focus
        # lands on the page input without a Tab lottery.
        rect = notes_rect()
        if rect and click_xy(*rect):
            probe.latest = None
            await asyncio.sleep(1.0)
            await probe.cell("firefox", "click:notes-entry")
        probe.latest = None
        tool = keys.send("Escape")
        await wait_event(probe)
        row = await probe.cell("firefox", "escape:page-content")
        row["key_tool"] = tool

    if "chromium" in apps:
        await kill_others("chromium-browser", probe.log)
        launch("chromium-browser", f"--user-data-dir={PROFILES['chrome_profile']}",
               "--no-first-run", "--no-default-browser-check",
               "--force-renderer-accessibility", pages_url)
        for _ in range(60):
            if sh("pgrep -f chromium-browser")[0] == 0:
                break
            await asyncio.sleep(1.0)
        await asyncio.sleep(6.0)
        probe.latest = None
        activate("chromium-browser")
        await wait_event(probe)
        await probe.cell("chromium", "window:focusable")
        probe.latest = None
        tool = keys.send("ctrl+l")
        await wait_event(probe)
        row = await probe.cell("chromium", "ctrl+l:urlbar")
        row["key_tool"] = tool


async def run(apps: list[str]) -> list[dict]:
    probe = FocusProbe()
    info = await probe.start()
    print(f"handshake: {json.dumps(info)}", flush=True)
    if not info["register_ok"]:
        return probe.rows
    keys = Keys(probe.log)
    await probe_apps(probe, keys, apps)
    lat = [c["total_ms"] for c in probe.rows
           if c.get("kind") == "cell" and c.get("total_ms")]
    summary = {"kind": "summary",
               "cells": sum(1 for c in probe.rows if c.get("kind") == "cell"),
               "focused_events_seen": probe.events_seen,
               "query_total_ms": {"min": min(lat) if lat else None,
                                  "max": max(lat) if lat else None}}
    probe.rows.append(summary)
    print(f"summary: {json.dumps(summary)}", flush=True)
    return probe.rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apps", default="konsole,kate,dolphin,transmission,firefox")
    ap.add_argument("--jsonl", metavar="F", help="write the rows as JSONL")
    args = ap.parse_args()
    apps = [a.strip() for a in args.apps.split(",") if a.strip()]
    rows = asyncio.run(run(apps))
    if args.jsonl:
        Path(args.jsonl).write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        print(f"jsonl written: {args.jsonl}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
