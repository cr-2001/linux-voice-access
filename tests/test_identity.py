#!/usr/bin/env python
"""tests/test_identity.py — VS-36 identity, headless proof.

Sections: (1) identity cache units (process/get/keep-last), (2) short_name,
(3) match exact-then-short, (4) the paste route resolving a wayland-style
identity, (5) the JS asset vs the Python contract (drift = the real bug),
(6) kwinscript install/reload/uninstall against a fake runner, (7) the
transport end to end under dbus-run-session: a real dbus-fast peer serves
Set(s), the client issues EXACTLY the call main.js's callDBus literals
describe, and keep-last holds over the wire. Plain script (house style):
.venv/bin/python tests/test_identity.py, exit 0 + footer on pass.
"""
from __future__ import annotations

import contextlib
import io
import json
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


def js_literals() -> tuple[str, str, str, str]:
    m = CALL_DBUS_RE.search(read_main_js())
    assert m, "no callDBus(...) call found in main.js"
    return m.group(1), m.group(2), m.group(3), m.group(4)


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
    meta = json.loads((ASSETS / "metadata.json").read_text(encoding="utf-8"))
    check("metadata KPackageStructure is KWin/Script",
          meta.get("KPackageStructure") == "KWin/Script")
    check("metadata X-Plasma-API is javascript",
          meta.get("X-Plasma-API") == "javascript")
    check("metadata main script matches the installed layout",
          "contents/" + meta.get("X-Plasma-MainScript", "")
          == kwinscript._FILES["main.js"])
    check("metadata Id is the script id",
          meta["KPlugin"]["Id"] == kwinscript.SCRIPT_ID)
    check("kwinrc key pinned: <id>Enabled",
          kwinscript.KWINRC_KEY == "voicectl-identityEnabled"
          and kwinscript.KWINRC_KEY == kwinscript.SCRIPT_ID + "Enabled")
    check("kwinrc group pinned: Plugins", kwinscript.KWINRC_GROUP == "Plugins")


# --- 6. kwinscript install / reload / uninstall (fake runner) ----------------

def fake_finder(name: str):
    return name if name in ("qdbus-qt6", "kwriteconfig6") else None


class FakeRunner:
    """Records argv; org.kde.KWin answers ListNames unless told otherwise."""

    def __init__(self, kwin_on_bus: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.kwin_on_bus = kwin_on_bus

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        stdout = ""
        if argv[-1] == "org.freedesktop.DBus.ListNames":
            stdout = ("org.kde.KWin\n:1.42\n" if self.kwin_on_bus else ":1.42\n")
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def index(self, needle: str) -> int | None:
        # substring match: the member arrives as "…Scripting.unloadScript"
        return next((i for i, a in enumerate(self.calls)
                     if needle in " ".join(a)), None)


def t_kwinscript():
    home = Path(tempfile.mkdtemp())
    pkg = kwinscript.package_dir(home)
    r = FakeRunner()

    st = kwinscript.ensure_installed(ASSETS, home, finder=fake_finder, runner=r)
    check("fresh install -> loaded", st == "loaded")
    check("metadata.json installed byte-identical",
          (pkg / "metadata.json").read_bytes()
          == (ASSETS / "metadata.json").read_bytes())
    check("main.js installed at contents/code/main.js byte-identical",
          (pkg / kwinscript._FILES["main.js"]).read_bytes()
          == (ASSETS / "main.js").read_bytes())
    check("kwinrc key written: kwriteconfig6 Plugins <id>Enabled true",
          r.index("kwriteconfig6") is not None
          and fake_finder("kwriteconfig6")
          and ["--file", "kwinrc", "--group", "Plugins", "--key",
               "voicectl-identityEnabled", "true"]
          == r.calls[r.index("kwriteconfig6")][1:])
    check("KWin presence checked via ListNames",
          r.index("org.freedesktop.DBus.ListNames") is not None)
    check("fresh install pokes reconfigure, no unloadScript",
          r.index("reconfigure") is not None and r.index("unloadScript") is None)

    calls = len(r.calls)
    st = kwinscript.ensure_installed(ASSETS, home, finder=fake_finder, runner=r)
    check("second run -> unchanged", st == "unchanged")
    unload_idx = r.index("unloadScript")
    rereconf = [i for i, a in enumerate(r.calls)
                if "reconfigure" in a and i >= calls]
    check("unchanged run does not unload",
          unload_idx is None and rereconf)  # reconfigure still keeps it live

    (pkg / kwinscript._FILES["main.js"]).write_bytes(b"// stale\n")
    st = kwinscript.ensure_installed(ASSETS, home, finder=fake_finder, runner=r)
    check("content change -> reloaded", st == "reloaded")
    check("restored byte-identical asset",
          (pkg / kwinscript._FILES["main.js"]).read_bytes()
          == (ASSETS / "main.js").read_bytes())
    u = r.index("unloadScript")
    c = [i for i, a in enumerate(r.calls) if "reconfigure" in a and i > u][-1]
    check("reload order: unloadScript before reconfigure",
          u is not None and c > u
          and f"{kwinscript._SCRIPTING_IFACE}.unloadScript" in r.calls[u]
          and kwinscript.SCRIPT_ID in r.calls[u])

    # KWin absent: visible disabled status, files still in place, never raises
    home2 = Path(tempfile.mkdtemp())
    r2 = FakeRunner(kwin_on_bus=False)
    st = kwinscript.ensure_installed(ASSETS, home2, finder=fake_finder, runner=r2)
    check("KWin not on the bus -> disabled status",
          st.startswith("disabled") and "KWin" in st)
    check("files still staged for the next KWin start",
          (kwinscript.package_dir(home2) / "metadata.json").is_file())
    st = kwinscript.ensure_installed(ASSETS, home2,
                                     finder=lambda n: None, runner=FakeRunner())
    check("no qdbus and no kwriteconfig6 -> disabled, never raises",
          st.startswith("disabled"))
    st = kwinscript.ensure_installed(home2 / "no-such-assets", home2,
                                     finder=fake_finder, runner=FakeRunner())
    check("unreadable assets -> disabled status, never raises (contract)",
          st.startswith("disabled") and "asset" in st)

    # uninstall: unload, delete key, reconfigure, dir gone
    r3 = FakeRunner()
    st = kwinscript.uninstall(home, finder=fake_finder, runner=r3)
    check("uninstall -> removed", st.startswith("removed"))
    check("uninstall deleted the kwinrc key",
          "--delete" in r3.calls[r3.index("kwriteconfig6")])
    check("uninstall unloaded from KWin and reconfigured",
          r3.index("unloadScript") is not None and r3.index("reconfigure") is not None)
    check("package directory removed", not pkg.exists())
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(home2, ignore_errors=True)


# --- 7. transport under dbus-run-session: the JS call, served by the real
#        python service, with keep-last over the wire ---------------------------

PEER = r'''
import asyncio
import sys
import threading

sys.path.insert(0, sys.argv[1])
import voicectl.identity as identity

SVC, PATH, IFACE, MEMBER, VALUE = sys.argv[2:7]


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

    async def run():
        await call_from_js_script()
        print(f"PEER cache_after_sets={identity.get()!r}")
        await fake_kwin_startup(restarted)
    asyncio.run(run())

    got = identity.get()
    cache_ok = got is None  # the fake KWin start cleared the stale cache
    print(f"PEER cache_after_push={VALUE.lower()!r} kept={cache_ok}")
    ok = cache_ok and restarted.is_set()
    print("PEER OK" if ok else "PEER FAIL: keep-last/caching/watcher")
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
    peer = Path(tempfile.mkdtemp()) / "identity_peer.py"
    peer.write_text(PEER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k != "DBUS_SESSION_BUS_ADDRESS"}
    proc = subprocess.run(
        [dbus_run_session, "--", sys.executable, str(peer), str(SRC),
         svc, path, iface, member, "org.kde.konsole"],
        capture_output=True, text=True, timeout=60, env=env)
    out = proc.stdout + proc.stderr
    print(out, end="" if out.endswith("\n") else "\n")
    check(f"peer served the main.js call over dbus-run-session (rc {proc.returncode})",
          proc.returncode == 0 and "PEER OK" in out)
    check("wire keep-last: Set + Set('') cache the lower-cased id",
          "PEER cache_after_sets='org.kde.konsole'" in out)
    check("KWin (re)start NameOwnerChanged clears the cache",
          "PEER cache_after_push='org.kde.konsole' kept=True" in out)
    peer.unlink(missing_ok=True)


for test in (t_cache, t_short_name, t_match, t_paste_resolution,
             t_asset_contract, t_kwinscript, t_transport):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
