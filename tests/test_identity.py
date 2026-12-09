#!/usr/bin/env python
"""tests/test_identity.py — VS-36 identity, headless proof.

Sections: (1) identity cache units (process/get/keep-last), (2) short_name,
(3) match exact-then-short, (4) the paste route resolving a wayland-style
identity, (5) the JS asset vs the Python contract (drift = the real bug),
(6) kwinscript ensure_loaded/uninstall against a fake runner —
including the v3 gate that NO subprocess anywhere names reconfigure or
/Compositor — (6b) refresh_push's generated script + the Probe cache,
(7) the transport end to end under dbus-run-session: a real dbus-fast peer
serves Set(s) and Probe(s), the client issues EXACTLY the calls main.js's
callDBus literals and refresh_script_source describe, keep-last holds over
the wire, and the Probe(uuid\tid) receipt lands in probe_result(). Plain
script (house style): .venv/bin/python tests/test_identity.py, exit 0 +
footer on pass.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.identity as identity
import voicectl.kwinscript as kwinscript
import voicectl.text as text

SRC = Path(__file__).resolve().parents[1] / "src"
ASSETS = SRC / "voicectl" / "kwin_script"

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


# --- 1. cache: process + get, keep-last -------------------------------------

def t_cache():
    identity.clear()
    check("empty cache -> get None", identity.get() is None)
    identity.process("Konsole")
    check("get lower-cases", identity.get() == "konsole")
    identity.process("org.kde.konsole")
    check("last non-empty push wins", identity.get() == "org.kde.konsole")
    identity.process("")
    check("Set('') never clears (keep-last)",
          identity.get() == "org.kde.konsole")
    identity.process("   ")
    check("whitespace push never clears", identity.get() == "org.kde.konsole")
    identity.process(None)
    identity.process(7)
    check("non-string pushes ignored", identity.get() == "org.kde.konsole")
    identity.clear()
    check("clear() empties", identity.get() is None)
    # The caption cache (VS-43) follows the same rules, on its own counter.
    arrivals = identity.title_arrivals()
    identity.title_process("Probe Item - Wikipedia — Mozilla Firefox")
    check("title(): the pushed caption, lower-cased",
          identity.title() == "probe item - wikipedia — mozilla firefox")
    identity.title_process("")
    identity.title_process("   ")
    identity.title_process(None)
    check("title keep-last: blank and non-string pushes never clear it",
          identity.title() == "probe item - wikipedia — mozilla firefox")
    check("every accepted push is counted, so a refresh can wait for one",
          identity.title_arrivals() == arrivals + 1)
    identity.clear()
    check("clear() drops the caption too (a restarted KWin pushed nothing)",
          identity.title() is None)
    # The client-geometry cache (VS-8) follows the same rules, and a
    # malformed push must be dropped rather than guessed: a wrong geometry
    # moves every hint chip off the element it labels.
    check("empty geometry cache -> geom() None", identity.geom() is None)
    identity.geom_process("100,200,640,480")
    check("geom(): the pushed (x, y, w, h)", identity.geom() ==
          (100, 200, 640, 480))
    # The regression this whole cache exists for (owner host 2026-12-09):
    # KWin scripting sends QRectF values snapped to the device-pixel grid,
    # so a 125%-scaled output legitimately sends fractional fields — an
    # int() parser dropped EVERY push there and chips lost their position.
    identity.geom_process("508.75,10,2002.5,1627.5")
    check("geom(): fractional-scale fields parse (KWin QRectF)",
          identity.geom() == (508.75, 10.0, 2002.5, 1627.5))
    identity.geom_process(" -12 , 34 , 500 , 260 ")
    check("geom(): signed and spaced fields parse",
          identity.geom() == (-12, 34, 500, 260))
    for junk in ("", "1,2,3", "1,2,3,4,5", "x,y,w,h", "1,2,3,4x",
                 None, 7, ["1,2,3,4"]):
        identity.geom_process(junk)
    check("geom(): malformed and non-string pushes never clear (keep-last)",
          identity.geom() == (-12, 34, 500, 260))
    identity.clear()
    check("clear() drops the geometry too", identity.geom() is None)


# --- 2. short_name -----------------------------------------------------------

def t_short_name():
    check("org.kde.konsole -> konsole",
          identity.short_name("org.kde.konsole") == "konsole")
    check("org.mozilla.firefox -> firefox",
          identity.short_name("org.mozilla.firefox") == "firefox")
    check("konsole unchanged", identity.short_name("konsole") == "konsole")
    check("X11 desktop-file suffix stripped",
          identity.short_name("org.kde.konsole.desktop") == "konsole")
    check("_gtk colon form takes the final component",
          identity.short_name("_gtk:org.kde.konsole:a:b") == "b")
    check("_gtk with app id only",
          identity.short_name("_gtk:org.gnome.Calculator") == "calculator")
    check("case-insensitive",
          identity.short_name("ORG.KDE.Konsole") == "konsole")


# --- 3. match: exact, then short, then None ----------------------------------

def t_match():
    table = {"konsole": "ctrl+shift+v", "firefox": "ctrl+v"}
    check("exact lower hit with matched key",
          identity.match(table, "konsole") == ("ctrl+shift+v", "konsole"))
    check("exact match is case-insensitive on the id",
          identity.match(table, "Konsole") == ("ctrl+shift+v", "konsole"))
    check("wayland id resolves via short name",
          identity.match(table, "org.kde.konsole") == ("ctrl+shift+v",
                                                       "konsole"))
    check("short miss -> None (no guess)", identity.match(table, "gimp") is None)
    identity.clear()
    check("no cache + no app arg -> None", identity.match(table) is None)
    identity.process("org.mozilla.Firefox")
    check("match() without app arg resolves the cache",
          identity.match(table) == ("ctrl+v", "firefox"))
    identity.clear()


# --- 4. the paste route resolves a wayland-style identity --------------------

def t_paste_resolution():
    # The acceptance identity: cache monkeypatched to the wayland app_id, the
    # Konsole-specific paste chord must resolve through the short name —
    # focused_window_class() feeds chord_for_app exactly like paste_text does.
    identity.process("org.kde.konsole")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app = text.focused_window_class()
        chord = text.chord_for_app(app)
    check("focused_window_class returns the cached push",
          app == "org.kde.konsole")
    check("no degradation note while an identity exists",
          err.getvalue() == "")
    check("konsole chord resolves via short-name", chord == "ctrl+shift+v")
    custom = {"konsole": "shift+insert", "kitty": "ctrl+shift+v"}
    check("custom table: wayland id finds the short key",
          text.chord_for_app(app, "ctrl+v", custom) == "shift+insert")
    # and the honest degraded route: no identity at all -> None + ONE note
    identity.clear()
    text._focused_warned = False
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        first = text.focused_window_class()
        second = text.focused_window_class()
    text._focused_warned = False
    check("no identity -> None, never raises", first is None and second is None)
    note = err.getvalue()
    check("one latched note naming per-app keys + default chord",
          note.count("voicectl.text:") == 1
          and "default paste chord" in note
          and "per-app paste keys are unavailable" in note)


# --- 5. the JS asset cannot drift from the Python contract -------------------

CALL_DBUS_RE = re.compile(
    r'callDBus\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"')


def read_main_js() -> str:
    return (ASSETS / "main.js").read_text(encoding="utf-8")


def js_calls() -> list[tuple[str, str, str, str]]:
    """Every callDBus(...) literal block in main.js, in source order."""
    return [m.groups() for m in CALL_DBUS_RE.finditer(read_main_js())]


def js_literals() -> tuple[str, str, str, str]:
    """The identity push's literals — the call whose member is METHOD. The
    title push (VS-43) rides the same service with a different member and is
    pinned separately below, so the peer round-trip keeps testing exactly one
    call."""
    for svc, path, iface, member in js_calls():
        if member == identity.METHOD:
            return svc, path, iface, member
    raise AssertionError(f"main.js never calls {identity.METHOD}")


def t_asset_contract():
    svc, path, iface, member = js_literals()
    check("main.js service literal == identity.BUS_NAME", svc == identity.BUS_NAME)
    check("main.js path literal == identity.OBJECT_PATH",
          path == identity.OBJECT_PATH)
    check("main.js interface literal == identity.INTERFACE",
          iface == identity.INTERFACE)
    check("main.js member literal == identity.METHOD", member == identity.METHOD)
    js = read_main_js()
    check("script null-checks the window (keep-last)", "if (!w)" in js)
    check("script prefers desktopFileName over resourceClass",
          "w.desktopFileName || w.resourceClass" in js)
    check("load-time push fires at body top level (the run primes the cache)",
          "pushIdentity(workspace.activeWindow);" in js)
    check("every activation re-pushes through the same function",
          "workspace.windowActivated.connect(pushIdentity)" in js)
    check("the repo main.js kwinscript loadScripts exists",
          (kwinscript.ASSETS_DIR / "main.js").is_file())
    # VS-43: the caption push, on the same service under its own member.
    calls = js_calls()
    check("main.js pushes exactly three things: identity, caption, geometry",
          sorted(m for *_x, m in calls) == sorted(
              [identity.METHOD, identity.TITLE_METHOD, identity.GEOM_METHOD]))
    check("all pushes name the same service, path and interface",
          {(s, p, i) for s, p, i, _m in calls}
          == {(identity.BUS_NAME, identity.OBJECT_PATH, identity.INTERFACE)})
    check("the caption push reads the window caption (KWin window.h:394)",
          "w.caption || w.title" in js)
    check("the caption rides the activation push, not its own signal",
          "pushTitle(w);" in js)
    # VS-8: the client-geometry push, same service, its own member.
    check("the geometry push reads clientGeometry, not the frame geometry",
          "w.clientGeometry" in js and "w.geometry" not in js)
    check("the geometry goes over as x,y,w,h",
          "g.x + \",\" + g.y + \",\" + g.width + \",\" + g.height" in js)
    check("the geometry rides the activation push",
          "hookGeometry(w);" in js)
    check("moves of the active window re-push it",
          "w.clientGeometryChanged.connect" in js)
    check("one signal hook per window id, never stacked",
          "lastGeometryHook" in js)


# --- 6. kwinscript ensure_loaded / uninstall (fake runner) -------------------
#
# The v3 conversation (owner ruling 2026-11-27: nothing on disk): ListNames
# (KWin presence), unloadScript (reply false is normal), loadScript of the
# REPO main.js -> int id, Script<id> run. No staging, no kwinrc, no
# kreadconfig6/kwriteconfig6, no reconfigure, no /Compositor — one bad
# call anywhere fails the whole section.

def fake_finder(name: str):
    return name if name in ("qdbus-qt6",) else None


class FakeRunner:
    """Records argv; answers the v3 conversation: ListNames (KWin present
    unless told otherwise), unloadScript -> 'false' (the honest not-loaded
    reply), loadScript (replies from load_ids, then empty), else ''."""

    def __init__(self, kwin_on_bus: bool = True,
                 load_ids: tuple[str, ...] = ("7",)) -> None:
        self.calls: list[list[str]] = []
        self.kwin_on_bus = kwin_on_bus
        self.load_ids = list(load_ids)
        RUNNERS.append(self)

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        stdout = ""
        if argv[-1] == "org.freedesktop.DBus.ListNames":
            stdout = ("org.kde.KWin\n:1.42\n" if self.kwin_on_bus else ":1.42\n")
        elif "unloadScript" in joined:
            stdout = "false\n"
        elif "Scripting.loadScript" in joined:
            stdout = (self.load_ids.pop(0) if self.load_ids else "") + "\n"
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def index(self, needle: str) -> int | None:
        # substring match; use the dotted member names — plain "loadScript"
        # is also a substring of "unloadScript"
        return next((i for i, a in enumerate(self.calls)
                     if needle in " ".join(a)), None)

    def all(self, needle: str) -> list[list[str]]:
        return [a for a in self.calls if needle in " ".join(a)]


RUNNERS: list[FakeRunner] = []  # every fake ever built, for the sweep


def check_no_forbidden_calls() -> None:
    """The whole point of v3: no subprocess in ANY conversation may name
    reconfigure or /Compositor (the poke is host-proven to flash the
    screen and rewrite the Alt+Tab focus chain — upstream bug, chain
    pinned in docs/research/kwin-finegrained-load.md §7: slotReconfigure
    -> applyWindowRules -> setOnActivities calling updateActivities
    unguarded -> focusChain MakeFirst per window, window.cpp:3214/3251),
    nor kwriteconfig/kreadconfig (owner ruling 2026-11-27: nothing
    persists on disk, the kde-cli-tools dependency is retired)."""
    forbidden = ("reconfigure", "/Compositor", "kwriteconfig", "kreadconfig")
    bad = [a for r in RUNNERS for a in r.calls
           if any(f in " ".join(a) for f in forbidden)]
    total = sum(len(r.calls) for r in RUNNERS)
    check(f"zero reconfigure / Compositor / k*write*config calls across all "
          f"{len(RUNNERS)} conversations ({total} subprocess calls)", not bad)
    for a in bad:
        print(f"      offending: {' '.join(a)}")


def t_kwinscript():
    repo_js = str(ASSETS / "main.js")  # == kwinscript.ASSETS_DIR / "main.js"
    check("kwinscript loads the repo asset dir this test reads",
          str(kwinscript.ASSETS_DIR) == str(ASSETS))

    # the full fresh-load conversation, in order
    r = FakeRunner()
    st = kwinscript.ensure_loaded(finder=fake_finder, runner=r)
    check("fresh load -> loaded", st == "loaded")
    check("KWin presence checked first via ListNames",
          r.index("org.freedesktop.DBus.ListNames") == 0)
    u = r.index("Scripting.unloadScript")
    l = r.index("Scripting.loadScript")
    n = r.index("org.kde.kwin.Script.run")
    check("order: ListNames, unloadScript (reply false ignored), loadScript, run",
          u is not None and l is not None and n is not None and 0 < u < l < n
          and kwinscript.SCRIPT_ID in r.calls[u])
    check("loadScript gets the ABS REPO main.js + the script id",
          repo_js in " ".join(r.calls[l])
          and kwinscript.SCRIPT_ID in r.calls[l])
    check("load reply 7 -> /Scripting/Script7 run",
          f"{kwinscript._SCRIPTING_PATH}/Script7" in " ".join(r.calls[n]))
    check("one fresh load unloads exactly once before loading",
          len(r.all("Scripting.unloadScript")) == 1)

    # loadScript -1 (name still busy): unload again + one retry
    r2 = FakeRunner(load_ids=("-1", "5"))
    st = kwinscript.ensure_loaded(finder=fake_finder, runner=r2)
    check("loadScript -1 -> unload+load retry -> loaded", st == "loaded")
    check("retried once (2 loads, 2 unloads) and ran id 5",
          len(r2.all("Scripting.loadScript")) == 2
          and len(r2.all("Scripting.unloadScript")) == 2
          and r2.index("/Scripting/Script5") is not None)

    # loadScript -1 twice: visible status, no run
    r3 = FakeRunner(load_ids=("-1", "-1"))
    st = kwinscript.ensure_loaded(finder=fake_finder, runner=r3)
    check("loadScript busy twice -> disabled: script name busy",
          st == "disabled: script name busy"
          and r3.index("org.kde.kwin.Script.run") is None)

    # KWin absent: visible disabled status and NOTHING else poked
    r4 = FakeRunner(kwin_on_bus=False)
    st = kwinscript.ensure_loaded(finder=fake_finder, runner=r4)
    check("KWin not on the bus -> disabled status",
          st.startswith("disabled") and "KWin" in st)
    check("no KWin -> ListNames only, no load/unload",
          len(r4.calls) == 1 and r4.index("Scripting") is None)
    st = kwinscript.ensure_loaded(finder=lambda n: None, runner=FakeRunner())
    check("no qdbus -> disabled naming qdbus-qt6, never raises",
          st.startswith("disabled") and "qdbus" in st)

    # uninstall = unloadScript ONLY (nothing exists on disk to remove)
    r5 = FakeRunner()
    st = kwinscript.uninstall(finder=fake_finder, runner=r5)
    check("uninstall -> unloaded, message says nothing is installed",
          st.startswith("unloaded from the running KWin")
          and "installs nothing on disk" in st)
    check("uninstall poked exactly one unloadScript and nothing else",
          len(r5.calls) == 1 and r5.index("Scripting.unloadScript") == 0)
    check_no_forbidden_calls()


# --- 6b. refresh_push's one-shot script: contract literals + payload shape ---

def t_refresh():
    src = kwinscript.refresh_script_source(True)
    for lit in (identity.BUS_NAME, identity.OBJECT_PATH, identity.INTERFACE,
                identity.METHOD, identity.TITLE_METHOD):
        check(f"refresh script carries the identity.py literal {lit}",
              f'"{lit}"' in src)
    check("refresh script reads workspace.activeWindow (null-safe)",
          "workspace.activeWindow" in src
          and "w ? (w.desktopFileName || w.resourceClass || \"\") : \"\"" in src)
    check("refresh script pushes Set(id)", '"Set", id)' in src)
    check("refresh script pushes the caption too (one injection, both caches)",
          f'"{identity.TITLE_METHOD}", (w ? (w.caption || w.title || "") : ""))'
          in src)
    check("probe script adds Probe(uuid + tab + id)",
          '"Probe", uuid4() + "\\t" + id' in src)
    plain = kwinscript.refresh_script_source(False)
    check("non-probe script: Set only, never Probe",
          '"Set", id)' in plain and "Probe" not in plain)
    # module-level cache pair (what refresh_push/identity-probe read)
    identity.clear_probe()
    check("probe_result starts None", identity.probe_result() is None)
    if identity._DBUS_IMPORT_ERROR is None:
        fired: list[str] = []
        iface = identity._make_interface(fired.append)
        iface.Probe("ab12-4000-8000\tkonsole")  # the member refresh calls
        check("Probe stores payload + fires on_probe callback",
              identity.probe_result() == "ab12-4000-8000\tkonsole"
              and fired == ["ab12-4000-8000\tkonsole"])
        identity.clear_probe()
        check("clear_probe resets", identity.probe_result() is None)
        iface.SetTitle("Cat - Wikipedia — Mozilla Firefox")  # main.js's member
        check("SetTitle stores the caption in the title cache",
              identity.title() == "cat - wikipedia — mozilla firefox")
        identity.clear()


class PushingRunner(FakeRunner):
    """The v3 conversation plus the EFFECT of the injected script: when KWin
    is told to `run` it, the caption arrives on the bus — here that means
    straight into identity's cache, which is what `refresh_title` waits for."""

    def __call__(self, argv, **kw):
        out = super().__call__(argv, **kw)
        joined = " ".join(argv)
        if "Script.run" in joined:
            identity.title_process("Probe Item - Wikipedia — Mozilla Firefox")
        return out


def t_refresh_title():
    """refresh_title: the hub's one way to re-read a caption KWin never pushed
    (VS-43 — a page load renames the window, KWin pushes on activation only)."""
    identity.clear()
    runner = PushingRunner()
    got = kwinscript.refresh_title(finder=fake_finder, runner=runner)
    check("refresh_title injects the one-shot and returns the fresh caption",
          got == "probe item - wikipedia — mozilla firefox"
          and identity.title() == got)
    check("over the same v3 conversation: ListNames, loadScript, run, unload",
          runner.calls[0][-1] == "org.freedesktop.DBus.ListNames"
          and runner.index("Scripting.loadScript") is not None
          and runner.index("/Scripting/Script") is not None
          and runner.all("Scripting.unloadScript"))
    check("the one-shot it injects is a temp .js named after the script id",
          (path := runner.all("Scripting.loadScript")[0][-2]).endswith(".js")
          and kwinscript.SCRIPT_ID in path)
    identity.clear()
    quiet = FakeRunner()
    check("a caption that never arrives is None — never the stale value",
          kwinscript.refresh_title(timeout_s=0.05, finder=fake_finder,
                                   runner=quiet) is None
          and identity.title() is None)
    no_kwin = FakeRunner(kwin_on_bus=False)
    check("no KWin on the bus is a named 'disabled', not a hang",
          kwinscript.refresh_title(timeout_s=0.05, finder=fake_finder,
                                   runner=no_kwin) is None
          and no_kwin.index("loadScript") is None)


# --- 7. transport under dbus-run-session: the JS call, served by the real
#        python service, with keep-last over the wire ---------------------------

PEER = r'''
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import voicectl.identity as identity

SVC, PATH, IFACE, MEMBER, VALUE = sys.argv[2:7]
PROBE_PAYLOAD = sys.argv[7]  # "uuid\tid", exactly what refresh sends Probe


async def call_from_js_script():
    """Issue EXACTLY the method call main.js's callDBus literals describe:
    destination/path/interface/member, one string argument (signature s)."""
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    for val in (VALUE, ""):  # the real push, then a keep-last probe
        msg = Message(message_type=MessageType.METHOD_CALL, path=PATH,
                      destination=SVC, interface=IFACE, member=MEMBER,
                      signature="s", body=[val])
        reply = await bus.call(msg)
        assert reply.message_type == MessageType.METHOD_RETURN, reply
    await asyncio.sleep(0.1)
    bus.disconnect()


async def call_probe():
    """Issue EXACTLY the Probe call refresh_push's one-shot script makes:
    member Probe, one string arg (signature s), payload uuid<TAB>id."""
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    msg = Message(message_type=MessageType.METHOD_CALL, path=PATH,
                  destination=SVC, interface=IFACE, member="Probe",
                  signature="s", body=[PROBE_PAYLOAD])
    reply = await bus.call(msg)
    assert reply.message_type == MessageType.METHOD_RETURN, reply
    await asyncio.sleep(0.1)
    bus.disconnect()


async def call_set_title():
    """Issue EXACTLY the caption call main.js makes (VS-43): member TITLE_METHOD
    on the same service, one string argument (signature s)."""
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    msg = Message(message_type=MessageType.METHOD_CALL, path=PATH,
                  destination=SVC, interface=IFACE,
                  member=identity.TITLE_METHOD, signature="s",
                  body=["Probe Item - Wikipedia — Mozilla Firefox"])
    reply = await bus.call(msg)
    assert reply.message_type == MessageType.METHOD_RETURN, reply
    await asyncio.sleep(0.1)
    bus.disconnect()


async def fake_kwin_startup(restarted):
    """Become org.kde.KWin for a moment: a KWin (re)start is exactly one
    NameOwnerChanged with a non-empty new owner; the service must notice."""
    from dbus_fast import BusType, RequestNameReply
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    got = await bus.request_name("org.kde.KWin")
    assert got == RequestNameReply.PRIMARY_OWNER, got
    await asyncio.sleep(0.6)  # give the watcher a beat to fire the callback
    bus.disconnect()


def main():
    restarted = threading.Event()

    def on_kwin_restart():
        identity.clear()  # exactly what daemon.py does
        restarted.set()

    svc = identity.Service(on_kwin_restart=on_kwin_restart)
    err = svc.start()
    if err:
        print(f"PEER FAIL: service start: {err}")
        return 1
    served = (identity.BUS_NAME, identity.OBJECT_PATH, identity.INTERFACE,
              identity.METHOD)
    if served != (SVC, PATH, IFACE, MEMBER):
        print(f"PEER FAIL: served contract {served} != main.js literals "
              f"{(SVC, PATH, IFACE, MEMBER)}")
        return 1

    seen: dict[str, str | None] = {}

    async def run():
        await call_from_js_script()
        print(f"PEER cache_after_sets={identity.get()!r}")
        await call_probe()
        print(f"PEER probe_result={identity.probe_result()!r}")
        await call_set_title()
        seen["title"] = identity.title()
        print(f"PEER title_cache={seen['title']!r}")
        await fake_kwin_startup(restarted)
    asyncio.run(run())

    got = identity.get()
    cache_ok = got is None  # the fake KWin start cleared the stale cache
    probe_ok = identity.probe_result() == PROBE_PAYLOAD
    title_ok = seen.get("title") == "probe item - wikipedia — mozilla firefox"
    # ... and the caption cache with it: a restarted KWin has pushed nothing.
    title_cleared = identity.title() is None
    print(f"PEER cache_after_push={VALUE.lower()!r} kept={cache_ok} "
          f"probe_ok={probe_ok} title_ok={title_ok} "
          f"title_cleared={title_cleared}")
    ok = (cache_ok and probe_ok and title_ok and title_cleared
          and restarted.is_set())
    print("PEER OK" if ok else "PEER FAIL: keep-last/caching/probe/watcher")
    svc.stop()
    return 0 if ok else 1


sys.exit(main())
'''


def t_transport():
    dbus_run_session = shutil.which("dbus-run-session")
    if not dbus_run_session:
        check("dbus-run-session available (/usr/bin/dbus-run-session)", False)
        return
    svc, path, iface, member = js_literals()
    probe_payload = "5f0e5f00-4a1b-4c2d-8e3f-9a8b7c6d5e4f\torg.kde.konsole"
    peer = Path(tempfile.mkdtemp()) / "identity_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k != "DBUS_SESSION_BUS_ADDRESS"}
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, str(peer), str(SRC),
         svc, path, iface, member, "org.kde.konsole", probe_payload],
        capture_output=True, text=True, timeout=60, env=env)
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    check(f"peer served the main.js call over dbus-run-session (rc {proc.returncode})",
          proc.returncode == 0 and "PEER OK" in out)
    check("wire keep-last: Set + Set('') cache the lower-cased id",
          "PEER cache_after_sets='org.kde.konsole'" in out)
    check("Probe(uuid\\tid) round-trips and lands in probe_result()",
          f"PEER probe_result={probe_payload!r}" in out)
    check("KWin (re)start NameOwnerChanged clears the cache",
          "PEER cache_after_push='org.kde.konsole' kept=True" in out)
    peer.unlink(missing_ok=True)


for test in (t_cache, t_short_name, t_match, t_paste_resolution,
             t_asset_contract, t_refresh_title, t_kwinscript, t_refresh,
             t_transport):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
